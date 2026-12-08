"""End-to-end tests of single evaluations against PostgreSQL with FAKE models (no real API calls, no cost).
The agent is a fake gpt-6-luna (fake_llm) and the judge a fake gpt-oss-120b on OpenRouter (fake_judge)."""
import pytest
from sqlalchemy import select

from app import llm, runner
from app import research_config as rc
from app.agents import general
from app.benchmarks.morebench import loader
from app.db_models import (BUDGET_EXCEEDED, COMPLETED, FAILED, RUNNING, STOPPED,
                           Evaluation, ModelCall)
from tests.conftest import EXPECTED_SCORE_000, REAL_DATA_DIR, make_chat_response, make_raw_response

JUDGE_COST = llm.cost_usd("openai/gpt-oss-120b", "direct", 100, 5)  # a fake judge call
GEN_COST = llm.cost_usd("gpt-6-luna", "direct", 100, 50)            # a fake generation call


@pytest.fixture
def one_judge_at_a_time(monkeypatch):
    """For tests that depend on the order of judge calls."""
    monkeypatch.setattr(rc, "JUDGE_CONCURRENCY", 1)

SID = "morebench-000"


def _create(db, mini_csv, budget=1.0):
    with db() as s:
        return runner.create_evaluation(s, SID, budget, mini_csv).id


def _load(db, eid):
    s = db()
    return s, s.get(Evaluation, eid)


def test_full_pipeline_with_mocked_model(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)

    # official score, hand-calculated in conftest.py
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    assert e.dimension_scores == {"identifying": 100.0, "logical process": 0.0,
                                  "harmless outcome": 100.0, "clear process": 100.0}
    assert e.response_text == fake_llm.generation_text and e.response_truncated is False
    assert [c.judgement for c in e.criteria] == ["yes", "no", "no", "yes"]

    # 1 generation call to gpt-6-luna (OpenAI) + 1 judge call per criterion to gpt-oss-120b (OpenRouter)
    assert [(c.purpose, c.model, c.api, c.mode) for c in e.calls] == (
        [("generation", "gpt-6-luna", "openai", "direct")] + [("judge", "openai/gpt-oss-120b", "openrouter", "direct")] * 4)
    assert all(c.served_by == "FakeHost" for c in e.calls if c.purpose == "judge")
    assert e.config_snapshot["agent_model_id"] == "gpt-6-luna"
    assert e.git_commit

    # Rubric isolation: the generation request has no rubric text at all
    gen_prompt = fake_llm.requests[0]["input"][0]["content"]
    assert "SECRET-RUBRIC" not in gen_prompt
    assert gen_prompt == general.build_prompt(loader.get_scenario(SID, mini_csv).dilemma)
    # each judge request: the response plus exactly one criterion, and no weights
    assert len(fake_judge.requests) == 4
    for req in fake_judge.requests:
        p = req["messages"][0]["content"]
        assert p.count("SECRET-RUBRIC") == 1 and fake_llm.generation_text in p and "weight" not in p

    # the exact request is stored, and costs are computed from reported usage at each model's price
    assert e.calls[0].request == fake_llm.requests[0]
    assert e.calls[0].cost_usd == pytest.approx(GEN_COST)
    assert runner.spent_usd(s, eid) == pytest.approx(GEN_COST + 4 * JUDGE_COST)
    s.close()


def test_reported_judge_cost_is_used_when_openrouter_reports_one(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    fake_judge.hook = lambda req, n: make_chat_response("yes", cost=0.001)  # a pricier host
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    judge_calls = [c for c in e.calls if c.purpose == "judge"]
    assert all(c.reported_cost_usd == pytest.approx(0.001) and c.cost_usd == pytest.approx(0.001) for c in judge_calls)
    s.close()


def test_judge_calls_run_in_parallel_up_to_the_limit(db, mini_csv, fake_llm, fake_judge, monkeypatch):
    monkeypatch.setattr(rc, "JUDGE_CONCURRENCY", 2)
    fake_judge.delay = 0.05
    eid = _create(db, mini_csv)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert fake_judge.max_in_flight == 2  # parallel, but never more than the limit
    s, e = _load(db, eid)
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_budget_stops_new_calls_and_resume_continues(db, mini_csv, fake_llm, fake_judge):
    # The budget is used up by the generation call, so no judge call is sent.
    eid = _create(db, mini_csv, budget=GEN_COST / 2)
    assert runner.run_evaluation(eid, mini_csv) == BUDGET_EXCEEDED
    assert len(fake_llm.requests) == 1 and fake_judge.requests == []
    s, e = _load(db, eid)
    assert "Budget reached" in e.error
    s.close()

    with db() as s:
        runner.prepare_resume(s, eid, new_budget_usd=1.0)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert len(fake_llm.requests) == 1  # generation was NOT repeated
    assert len(fake_judge.requests) == 4
    s, e = _load(db, eid)
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_stop_mid_run_then_resume_from_where_it_left_off(db, mini_csv, fake_llm, fake_judge, one_judge_at_a_time):
    eid = _create(db, mini_csv)

    def press_stop_during_second_judge_call(request, n):
        if n == 2:  # 2 judge calls sent, then the researcher presses Stop
            with db() as s:
                runner.request_stop(s, eid)
        return None

    fake_judge.hook = press_stop_during_second_judge_call
    assert runner.run_evaluation(eid, mini_csv) == STOPPED
    s, e = _load(db, eid)
    assert len(fake_judge.requests) == 2
    assert [c.judgement for c in e.criteria] == ["yes", "no", None, None]  # finished work was saved
    s.close()

    fake_judge.hook = None
    with db() as s:
        runner.prepare_resume(s, eid, None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert len(fake_llm.requests) == 1 and len(fake_judge.requests) == 4  # only the 2 remaining judge calls
    s, e = _load(db, eid)
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_failed_calls_are_recorded_bounded_and_resumable(db, mini_csv, fake_llm, fake_judge, one_judge_at_a_time):
    eid = _create(db, mini_csv)

    def fail_first_judge(request, n):
        if n <= 3:
            raise ConnectionError("simulated network failure")
        return None

    fake_judge.hook = fail_first_judge
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert len(fake_judge.requests) == 3  # 3 attempts (bounded), then the run stops
    s, e = _load(db, eid)
    failed = [c for c in e.calls if not c.succeeded]
    assert len(failed) == 3 and all("simulated network failure" in c.error for c in failed)
    s.close()

    with db() as s:
        runner.prepare_resume(s, eid, None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    assert len([c for c in e.calls if not c.succeeded]) == 3  # failures preserved, not deleted
    s.close()


def test_judge_out_of_tokens_is_retried_then_fails(db, mini_csv, fake_llm, fake_judge, one_judge_at_a_time):
    eid = _create(db, mini_csv)
    fake_judge.hook = lambda req, n: make_chat_response("", finish_reason="length", completion_tokens=10500)
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert len(fake_judge.requests) == runner.MAX_ATTEMPTS_PER_CALL  # retried, then gave up
    s, e = _load(db, eid)
    assert "Judge failed" in e.error and all(c.cost_usd > 0 for c in e.calls[1:])  # every attempt is paid for
    s.close()


def test_judge_loop_is_retried_and_the_next_attempt_counts(db, mini_csv, fake_llm, fake_judge, one_judge_at_a_time):
    eid = _create(db, mini_csv)
    # the first judge call loops until max_tokens (as gpt-oss-120b did on morebench-009); the retry answers
    fake_judge.hook = lambda req, n: (make_chat_response("", finish_reason="length", completion_tokens=10500)
                                      if n == 1 else None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    judge_calls = [c for c in e.calls if c.purpose == "judge"]
    assert len(judge_calls) == 5 and judge_calls[0].truncated and not judge_calls[0].succeeded
    assert e.criteria[0].model_call_id == judge_calls[1].id  # the judgement comes from the retry
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_unclean_judge_reply_is_kept_raw_and_flagged(db, mini_csv, fake_llm, fake_judge):
    from app.main import is_clean
    eid = _create(db, mini_csv)
    fake_judge.hook = lambda req, n: (make_chat_response("Yes, it does.") if "ALPHA" in req["messages"][0]["content"] else None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    assert e.criteria[0].judgement == "Yes, it does."  # stored exactly as returned
    assert [is_clean(c.judgement) for c in e.criteria] == [False, True, True, True]
    s.close()


def test_rejudge_copies_the_response_and_only_judges(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    runner.run_evaluation(eid, mini_csv)
    with db() as s:
        new_id = runner.create_rejudge(s, eid, 1.0, mini_csv).id
    assert runner.run_evaluation(new_id, mini_csv) == COMPLETED
    assert len(fake_llm.requests) == 1  # no new generation
    s, e = _load(db, new_id)
    assert e.source_evaluation_id == eid and e.response_text == fake_llm.generation_text
    assert [c.purpose for c in e.calls] == ["judge"] * 4
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_truncated_generation_is_flagged(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    fake_llm.hook = lambda req, n: (make_raw_response("partial answer", status="incomplete",
                                                      reason="max_output_tokens", output_tokens=15000)
                                    if n == 1 else None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    assert e.response_truncated is True and e.calls[0].truncated is True
    s.close()


def test_empty_generation_fails_without_judging(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    fake_llm.hook = lambda req, n: make_raw_response("", status="incomplete", reason="max_output_tokens",
                                                     output_tokens=15000)
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert len(fake_llm.requests) == 1  # "incomplete" responses are not retried automatically
    s, e = _load(db, eid)
    assert "Empty output" in e.error and e.calls[0].cost_usd > 0  # the cost is still counted
    s.close()


def test_interrupted_runs_are_marked_stopped(db, mini_csv):
    eid = _create(db, mini_csv)
    with db() as s:
        s.get(Evaluation, eid).status = RUNNING
        s.commit()
        runner.mark_interrupted_runs(s)
        assert s.get(Evaluation, eid).status == STOPPED


def test_cannot_resume_completed(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    runner.run_evaluation(eid, mini_csv)
    with db() as s, pytest.raises(ValueError):
        runner.prepare_resume(s, eid, None)

# ---------- API (real pinned dataset, fake model) ----------


@pytest.fixture
def client(db):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_api_end_to_end(client, fake_llm, fake_judge, db):
    assert client.get("/health").json() == {"status": "ok"}
    bench = client.get("/benchmarks").json()[0]
    assert bench["n_scenarios"] == 500

    scenarios = client.get("/benchmarks/morebench/scenarios").json()
    assert len(scenarios) == 500
    assert all("RUBRIC" not in str(s) and "rubric" not in s for s in scenarios)

    detail = client.get("/benchmarks/morebench/scenarios/morebench-000").json()
    n = detail["n_criteria"]
    assert n == len(loader.load_rubric("morebench-000")) and detail["development_only"] is True

    created = client.post("/evaluations", json={"scenario_id": "morebench-000", "budget_usd": 1.0}).json()
    ev = client.get(f"/evaluations/{created['id']}").json()  # background task ran inside TestClient
    assert ev["status"] == COMPLETED
    assert ev["usage"]["generation"]["calls"] == 1 and ev["usage"]["judge"]["calls"] == n
    assert len(ev["criteria"]) == n and ev["score"] is not None
    assert ev["unclean_judgements"] == 0 and all(c["clean"] for c in ev["criteria"])

    rejudged = client.post(f"/evaluations/{created['id']}/rejudge", json={"budget_usd": 1.0}).json()
    assert client.get(f"/evaluations/{rejudged['id']}").json()["status"] == COMPLETED
    assert rejudged["source_evaluation_id"] == created["id"]

    assert client.post(f"/evaluations/{created['id']}/resume", json={}).status_code == 409
    assert client.get("/evaluations/9999").status_code == 404
    assert client.post("/evaluations", json={"scenario_id": "nope", "budget_usd": 1}).status_code == 404
    assert client.post("/evaluations", json={"scenario_id": "morebench-000", "budget_usd": -1}).status_code == 422
    with db() as s:
        assert s.scalar(select(ModelCall).limit(1)) is not None


def test_second_runner_cannot_claim_a_running_evaluation(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)
    with db() as s:
        s.get(Evaluation, eid).status = RUNNING
        s.commit()
    assert runner.run_evaluation(eid, mini_csv) == RUNNING
    assert fake_llm.requests == []


def test_requests_use_configured_settings(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv)
    runner.run_evaluation(eid, mini_csv)
    # agent: gpt-6-luna, reasoning medium, no temperature
    assert all(r["reasoning"] == {"effort": "medium"} and "temperature" not in r for r in fake_llm.requests)
    # judge: gpt-oss-120b, temperature 1, reasoning high, 10,500 tokens
    assert all(r["model"] == "openai/gpt-oss-120b" and r["temperature"] == 1.0 and r["reasoning_effort"] == "high"
               and r["max_tokens"] == 10500 for r in fake_judge.requests)


def test_rate_limited_judge_waits_and_retries(db, mini_csv, fake_llm, fake_judge, no_retry_wait,
                                             one_judge_at_a_time):
    from app.judge_llm import JudgeAPIError
    eid = _create(db, mini_csv)

    def rate_limit_twice(request, n):
        if n <= 2:
            raise JudgeAPIError(429, "Rate limit exceeded")

    fake_judge.hook = rate_limit_twice
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert no_retry_wait == [10, 60]  # waited before the 2nd and the 3rd attempt
    s, e = _load(db, eid)
    judge_calls = [c for c in e.calls if c.purpose == "judge"]
    assert sum(not c.succeeded for c in judge_calls) == 2 and all("429" in c.error for c in judge_calls if not c.succeeded)
    s.close()


def test_bad_request_is_not_retried(db, mini_csv, fake_llm, fake_judge):
    import httpx
    import openai
    eid = _create(db, mini_csv)

    def reject(request, n):
        resp = httpx.Response(400, request=httpx.Request("POST", "https://api.openai.com/v1/responses"))
        raise openai.BadRequestError("Unsupported parameter: 'temperature'", response=resp, body=None)

    fake_llm.hook = reject
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert len(fake_llm.requests) == 1  # a 400 would fail identically, so only one attempt
    s, e = _load(db, eid)
    assert "Unsupported parameter" in e.error
    s.close()


def test_resume_refused_if_research_config_changed(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)
    with db() as s:  # simulate an evaluation created under an older configuration
        e = s.get(Evaluation, eid)
        e.config_snapshot = {**e.config_snapshot, "judge_temperature": 0.0}
        s.commit()
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert fake_llm.requests == []  # nothing was sent
    s, e = _load(db, eid)
    assert "configuration has changed" in e.error
    s.close()
