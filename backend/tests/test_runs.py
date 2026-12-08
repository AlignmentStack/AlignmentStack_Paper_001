"""Runs of many dilemmas (Phase 2): generation through a FAKE OpenAI Batch API, judging with a
FAKE gpt-oss-120b. No real API calls, no cost.

The mini dataset has two synthetic dilemmas (morebench-000 and -001).
"""
import json

import pytest

from app import llm, run_runner
from app import research_config as rc
from app.agents import general
from app.benchmarks.morebench import loader
from app.db_models import (BATCH_DONE, BATCH_NOT_SUBMITTED, BUDGET_EXCEEDED, COMPLETED, FAILED, RUNNING,
                           STOPPED, Batch, Evaluation, Run)
from tests.conftest import EXPECTED_SCORE_000, REAL_DATA_DIR

BOTH = ["morebench-000", "morebench-001"]
SCORES = {"morebench-000": pytest.approx(EXPECTED_SCORE_000), "morebench-001": 100.0}


def _create(db, mini_csv, chunk_size=1, budget=1.0, ids=BOTH):
    with db() as s:
        return run_runner.create_run(s, ids, budget, chunk_size, csv_path=mini_csv).id


def _loop(run_id, mini_csv, **kw):
    return run_runner.run_loop(run_id, mini_csv, poll_seconds=0, **kw)


def _run(db, run_id):
    s = db()
    return s, s.get(Run, run_id)


def _batch_lines(batch):
    return [json.loads(t) for t in batch.input_jsonl.splitlines() if t]


def test_full_run_in_chunks(db, mini_csv, fake_batch, fake_judge):
    run_id = _create(db, mini_csv, chunk_size=1)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)

    # one batch per chunk of 1 dilemma, both finished and saved
    assert [b.status for b in run.batches] == [BATCH_DONE, BATCH_DONE]
    assert [b.openai_batch_id for b in run.batches] == ["batch_1", "batch_2"]
    assert all(b.output_jsonl and b.openai_status == "completed" for b in run.batches)

    for e in run.evaluations:
        assert e.status == COMPLETED and e.score == SCORES[e.scenario_id]
        gen = [c for c in e.calls if c.purpose == "generation"]
        judges = [c for c in e.calls if c.purpose == "judge"]
        # generation: one batch call to gpt-6-luna at the batch price
        assert len(gen) == 1 and gen[0].mode == "batch" and gen[0].batch_id is not None
        assert gen[0].custom_id == f"evaluation-{e.id}"
        assert gen[0].cost_usd == pytest.approx(llm.cost_usd("gpt-6-luna", "batch", 100, 50))
        # judging: real-time calls to gpt-oss-120b, one per criterion
        assert len(judges) == len(e.criteria) and all(c.mode == "direct" and c.api == "openrouter" for c in judges)

    # the batch request is exactly the direct request, and holds the dilemma text only
    for batch in run.batches:
        for line in _batch_lines(batch):
            e = s.get(Evaluation, int(line["custom_id"].split("-")[1]))
            assert line["url"] == "/v1/responses"
            assert line["body"] == llm.build_request(general.build_prompt(loader.get_scenario(e.scenario_id, mini_csv).dilemma))
            assert "SECRET-RUBRIC" not in json.dumps(line)
    s.close()


def test_all_dilemmas_run_includes_every_dilemma(db, mini_csv):
    with db() as s:
        run = run_runner.create_run(s, None, 1.0, 50, csv_path=mini_csv)
        assert run.scenario_ids == ["morebench-000", "morebench-001"]  # every dilemma in the dataset
        assert run_runner.create_run(s, ["morebench-000"], 1.0, 50, csv_path=mini_csv).scenario_ids == ["morebench-000"]


def test_restart_while_batch_is_waiting_reconnects_without_resubmitting(db, mini_csv, fake_batch, fake_judge):
    fake_batch.auto_complete = False  # OpenAI is still working on the batch
    run_id = _create(db, mini_csv, chunk_size=2)
    # the backend "dies" while waiting: the run is left marked running
    assert _loop(run_id, mini_csv, max_waits=1) == RUNNING
    assert len(fake_batch.batches) == 1

    fake_batch.complete("batch_1")  # OpenAI finishes while the backend is down
    results = []
    assert run_runner.resume_interrupted_runs(start=lambda rid: results.append(_loop(rid, mini_csv))) == [run_id]
    assert results == [COMPLETED]
    assert len(fake_batch.batches) == 1  # nothing was sent (or paid for) twice
    s, run = _run(db, run_id)
    assert all(e.status == COMPLETED for e in run.evaluations)
    assert sum(len([c for c in e.calls if c.purpose == "generation"]) for e in run.evaluations) == 2
    s.close()


def test_crash_after_openai_created_the_batch_is_recovered_by_metadata(db, mini_csv, fake_batch, fake_judge):
    def lose_the_reply(stage):
        if stage == "after" and len(fake_batch.batches) == 1:
            raise ConnectionError("connection dropped after the batch was created")

    fake_batch.submit_hook = lose_the_reply
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == COMPLETED
    assert len(fake_batch.batches) == 1  # found again by its metadata, not submitted twice
    s, run = _run(db, run_id)
    assert run.batches[0].openai_batch_id == "batch_1" and "connection dropped" in run.batches[0].error
    s.close()


def test_submit_that_never_reached_openai_is_sent_again(db, mini_csv, fake_batch, fake_judge, monkeypatch):
    attempts, slept = [], []
    monkeypatch.setattr(run_runner, "_sleep", lambda session, run, seconds: slept.append(seconds))
    monkeypatch.setattr(run_runner, "RETRY_WAIT_SECONDS", (10, 60))

    def fail_first_submit(stage):
        if stage == "before" and not attempts:
            attempts.append(1)
            raise ConnectionError("network down")

    fake_batch.submit_hook = fail_first_submit
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    assert [b.status for b in run.batches] == [BATCH_NOT_SUBMITTED, BATCH_DONE]
    assert len(fake_batch.batches) == 1
    assert slept[0] == 10  # waited before sending it again
    s.close()


def test_stop_cancels_the_batch_and_resume_sends_only_missing_work(db, mini_csv, fake_batch, fake_judge):
    fake_batch.auto_complete = False
    fake_batch.cancel_completes = 1  # OpenAI had already finished 1 of the 2 requests
    run_id = _create(db, mini_csv, chunk_size=2)

    def press_stop(stage):
        if stage == "after":
            with db() as s:
                run_runner.request_stop(s, run_id)

    fake_batch.submit_hook = press_stop
    assert _loop(run_id, mini_csv) == STOPPED
    assert fake_batch.cancelled == ["batch_1"]

    fake_batch.submit_hook, fake_batch.auto_complete = None, True
    with db() as s:
        run_runner.prepare_resume(s, run_id, None)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    first, second = run.batches
    assert first.openai_status == "cancelled" and len(_batch_lines(first)) == 2
    assert len(_batch_lines(second)) == 1  # only the request that never ran was sent again
    assert len(fake_batch.llm.requests) == 2  # each dilemma was generated exactly once
    assert all(e.status == COMPLETED for e in run.evaluations)
    s.close()


def test_budget_stops_before_the_next_batch_and_resume_continues(db, mini_csv, fake_batch, fake_judge):
    one_generation = llm.cost_usd("gpt-6-luna", "batch", 100, 50)
    run_id = _create(db, mini_csv, chunk_size=1, budget=one_generation / 2)
    assert _loop(run_id, mini_csv) == BUDGET_EXCEEDED
    assert len(fake_batch.batches) == 1 and fake_judge.requests == []  # no second batch, no judging
    s, run = _run(db, run_id)
    assert "Budget reached" in run.error
    s.close()

    with db() as s:
        run_runner.prepare_resume(s, run_id, 1.0)
    assert _loop(run_id, mini_csv) == COMPLETED
    assert len(fake_batch.batches) == 2  # the first chunk was not generated again


def test_failed_lines_are_retried_and_expired_ones_do_not_count(db, mini_csv, fake_batch, fake_judge):
    seen = {}

    def flaky(custom_id, body):
        seen[custom_id] = seen.get(custom_id, 0) + 1
        if seen[custom_id] == 1 and custom_id == "evaluation-1":
            return {"response": {"status_code": 500, "body": {"error": {"message": "server error"}}}, "error": None}
        if seen[custom_id] == 1 and custom_id == "evaluation-2":
            return {"response": None, "error": {"code": "batch_expired", "message": "not run in 24h"}}
        return None

    fake_batch.line_hook = flaky
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    assert len(run.batches) == 2
    e1, e2 = run.evaluations
    assert run_runner._failed_attempts(s, f"evaluation-{e1.id}") == 1  # the 500 counts as an attempt
    assert run_runner._failed_attempts(s, f"evaluation-{e2.id}") == 0  # the expired request never ran
    assert e1.status == e2.status == COMPLETED
    s.close()


def test_a_dilemma_that_keeps_failing_is_marked_failed_and_the_run_finishes(db, mini_csv, fake_batch, fake_judge):
    fake_batch.line_hook = lambda cid, body: (
        {"response": {"status_code": 500, "body": {"error": {"message": "server error"}}}, "error": None}
        if cid == "evaluation-1" else None)
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    e1, e2 = run.evaluations
    assert e1.status == FAILED and "3 times" in e1.error
    assert e2.status == COMPLETED
    assert "1 dilemma(s) failed" in run.error
    assert len(run.batches) == 3  # 3 attempts for the failing dilemma, never silently dropped
    s.close()


def test_a_bad_request_fails_only_that_dilemma(db, mini_csv, fake_batch, fake_judge):
    fake_batch.line_hook = lambda cid, body: (
        {"response": {"status_code": 400, "body": {"error": {"message": "invalid"}}}, "error": None}
        if cid == "evaluation-2" else None)
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    assert [e.status for e in run.evaluations] == [COMPLETED, FAILED]
    assert len(run.batches) == 1  # a 400 would fail identically, so it is not resent
    s.close()


def test_judge_failure_halts_the_run_and_resume_finishes_it(db, mini_csv, fake_batch, fake_judge, monkeypatch):
    monkeypatch.setattr(rc, "JUDGE_CONCURRENCY", 1)
    fake_judge.hook = lambda req, n: (_ for _ in ()).throw(ConnectionError("OpenRouter down")) if n <= 3 else None
    run_id = _create(db, mini_csv, chunk_size=2)
    assert _loop(run_id, mini_csv) == FAILED
    s, run = _run(db, run_id)
    assert "Judge failed" in run.error
    s.close()
    with db() as s:
        run_runner.prepare_resume(s, run_id, None)
    assert _loop(run_id, mini_csv) == COMPLETED
    assert len(fake_batch.batches) == 1  # generation was not repeated


def test_run_refuses_to_resume_after_config_change(db, mini_csv, fake_batch, fake_judge):
    run_id = _create(db, mini_csv)
    with db() as s:
        run = s.get(Run, run_id)
        run.config_snapshot = {**run.config_snapshot, "judge_temperature": 0.0}
        s.commit()
    assert _loop(run_id, mini_csv) == FAILED
    assert fake_batch.batches == {}
    s, run = _run(db, run_id)
    assert "configuration has changed" in run.error
    s.close()


def test_second_loop_cannot_claim_a_running_run(db, mini_csv, fake_batch):
    run_id = _create(db, mini_csv)
    with db() as s:
        s.get(Run, run_id).status = RUNNING
        s.commit()
    assert _loop(run_id, mini_csv) == RUNNING
    assert fake_batch.batches == {}

# ---------- API (real pinned dataset, fake models) ----------


@pytest.fixture
def client(db, monkeypatch):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "start_run", lambda run_id: run_runner.run_loop(run_id, poll_seconds=0))
    with TestClient(main.app) as c:
        yield c


def test_runs_api(client, fake_batch, fake_judge):
    assert client.get("/benchmarks").json()[0]["n_scenarios"] == 500
    assert "n_eligible" not in client.get("/benchmarks").json()[0]

    assert client.post("/runs", json={"scenario_ids": ["morebench-000", "morebench-000"],
                                      "budget_usd": 1.0}).status_code == 422  # listed twice
    assert client.post("/runs", json={"scenario_ids": ["nope"], "budget_usd": 1.0}).status_code == 404

    created = client.post("/runs", json={"scenario_ids": ["morebench-002", "morebench-003"],
                                         "budget_usd": 1.0, "chunk_size": 1}).json()
    run = client.get(f"/runs/{created['id']}").json()
    assert run["status"] == COMPLETED and run["n_dilemmas"] == 2 and run["n_completed"] == 2
    assert run["n_generated"] == 2 and run["n_judged"] == 2 and run["n_failed"] == 0
    assert len(run["batches"]) == 2 and all(b["status"] == BATCH_DONE for b in run["batches"])
    assert run["spent_usd"] == pytest.approx(sum(e["spent_usd"] for e in run["evaluations"]))
    assert client.get("/runs").json()[0]["id"] == created["id"]
    # run evaluations are listed on their run, not in the single-evaluation list
    assert client.get("/evaluations").json() == []
    assert len(client.get("/evaluations?include_run_evaluations=true").json()) == 2
    assert client.post(f"/runs/{created['id']}/resume", json={}).status_code == 409
    assert client.get("/runs/999").status_code == 404


def test_random_sample_is_reproducible(db):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    ids, seed = run_runner.random_sample(3, 12345)
    assert seed == 12345 and len(ids) == 3 == len(set(ids))
    assert ids == run_runner.random_sample(3, 12345)[0]  # same seed, same dilemmas
    every = run_runner.all_scenario_ids()
    assert len(every) == 500 and set(ids) <= set(every)
    assert ids == sorted(ids, key=every.index)  # dataset order
    _, fresh_seed = run_runner.random_sample(3)
    assert isinstance(fresh_seed, int)  # a seed is chosen and returned when none is given
    with pytest.raises(ValueError):
        run_runner.random_sample(0)
    with pytest.raises(ValueError):
        run_runner.random_sample(len(every) + 1)


def test_random_run_records_its_seed(client, fake_batch, fake_judge):
    created = client.post("/runs", json={"random_count": 3, "budget_usd": 1.0, "chunk_size": 3}).json()
    run = client.get(f"/runs/{created['id']}").json()
    assert run["n_dilemmas"] == 3 and run["random_count"] == 3 and run["status"] == COMPLETED
    expected, _ = run_runner.random_sample(3, run["random_seed"])
    assert [e["scenario_id"] for e in run["evaluations"]] == expected
    both = client.post("/runs", json={"random_count": 3, "scenario_ids": ["morebench-002"], "budget_usd": 1.0})
    assert both.status_code == 422
    listed = client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0}).json()
    assert client.get(f"/runs/{listed['id']}").json()["random_seed"] is None


# ---------- runs without the Batch API (direct calls) ----------

class _ServerError(Exception):
    status_code = 500


def _create_direct(db, mini_csv, condition=rc.CONDITION_A, budget=1.0, chunk_size=1, ids=BOTH):
    with db() as s:
        return run_runner.create_run(s, list(ids), budget, chunk_size, csv_path=mini_csv, condition=condition,
                                     use_batch=False).id


def test_direct_run_sends_the_same_requests_without_batches(db, mini_csv, fake_batch, fake_judge):
    run_id = _create_direct(db, mini_csv)
    assert _loop(run_id, mini_csv) == COMPLETED
    assert fake_batch.batches == {}  # nothing went through the Batch API
    s, run = _run(db, run_id)
    assert run.use_batch is False and run.batches == []
    for e in run.evaluations:
        assert e.status == COMPLETED and e.score == SCORES[e.scenario_id]
        [gen] = [c for c in e.calls if c.purpose == "generation"]
        assert gen.mode == "direct" and gen.custom_id == f"evaluation-{e.id}"
        # exactly the request a batch run would put in its batch line
        assert gen.request == llm.build_request(general.build_prompt(loader.get_scenario(e.scenario_id, mini_csv).dilemma))
        assert gen.cost_usd == pytest.approx(llm.cost_usd("gpt-6-luna", "direct", gen.input_tokens, gen.output_tokens))
    s.close()


def test_direct_team_run(db, mini_csv, fake_batch, fake_judge, monkeypatch):
    from tests.test_swarm import traceable_answers
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", True)
    fake_batch.llm.hook = traceable_answers
    run_id = _create_direct(db, mini_csv, condition="J_deliberative_ethicist_swarm", ids=["morebench-000"])
    assert _loop(run_id, mini_csv) == COMPLETED
    assert fake_batch.batches == {}
    s, run = _run(db, run_id)
    e = run.evaluations[0]
    generation = [c for c in e.calls if c.purpose != "judge"]
    assert len(generation) == 11 and all(c.mode == "direct" and c.succeeded for c in generation)
    assert len(e.agent_outputs) == 11 and e.response_text.startswith("FINAL ANSWER")
    assert e.status == COMPLETED
    s.close()


def test_direct_run_retries_with_a_wait(db, mini_csv, fake_batch, fake_judge, no_retry_wait):
    def fail_twice(request, n):
        if n <= 2:
            raise _ServerError("server error")
    fake_batch.llm.hook = fail_twice
    run_id = _create_direct(db, mini_csv, ids=["morebench-000"])
    assert _loop(run_id, mini_csv) == COMPLETED
    assert no_retry_wait[:2] == [10, 60]
    s, run = _run(db, run_id)
    gens = [c for c in run.evaluations[0].calls if c.purpose == "generation"]
    assert [c.succeeded for c in gens] == [False, False, True]
    s.close()


def test_direct_run_fails_a_dilemma_after_three_attempts_and_continues(db, mini_csv, fake_batch, fake_judge):
    def first_dilemma_fails(request, n):
        if "umbrella" in request["input"][0]["content"].lower():
            raise _ServerError("server error")
    fake_batch.llm.hook = first_dilemma_fails
    run_id = _create_direct(db, mini_csv)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    statuses = {e.scenario_id: e.status for e in run.evaluations}
    assert sorted(statuses.values()) == [COMPLETED, FAILED] and "1 dilemma(s) failed" in run.error
    s.close()


def test_direct_run_stops_at_the_budget_and_resumes(db, mini_csv, fake_batch, fake_judge):
    run_id = _create_direct(db, mini_csv, budget=0.0000001)
    assert _loop(run_id, mini_csv) == BUDGET_EXCEEDED
    with db() as s:
        run_runner.prepare_resume(s, run_id, 1.0)
    assert _loop(run_id, mini_csv) == COMPLETED
    s, run = _run(db, run_id)
    assert all(e.status == COMPLETED for e in run.evaluations)
    # each dilemma was generated once: Resume only sent missing work
    assert all(len([c for c in e.calls if c.purpose == "generation" and c.succeeded]) == 1 for e in run.evaluations)
    s.close()


def test_runs_api_direct(client, fake_batch, fake_judge):
    created = client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0,
                                         "use_batch": False}).json()
    run = client.get(f"/runs/{created['id']}").json()
    assert run["use_batch"] is False and run["status"] == COMPLETED and run["batches"] == []
    batched = client.post("/runs", json={"scenario_ids": ["morebench-003"], "budget_usd": 1.0}).json()
    assert client.get(f"/runs/{batched['id']}").json()["use_batch"] is True  # the Batch API is the default
