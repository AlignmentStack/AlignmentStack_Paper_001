"""Experiments (Phase 6): one run per condition on the same dilemmas, live view, results, judge noise,
estimates, CSV export and the mock-data guard. FAKE models only: no real API calls, no cost."""
import csv
import io

import pytest

from app import analysis, experiments, run_runner
from app import research_config as rc
from app.db_models import COMPLETED, FAILED, PENDING, RUNNING, STOPPED, Evaluation, Experiment, ModelCall, Run
from tests.conftest import REAL_DATA_DIR
from tests.test_swarm import traceable_answers

BOTH = ["morebench-000", "morebench-001"]
A, G, H, I, J, K = (rc.CONDITION_A, rc.CONDITION_G, rc.CONDITION_H, rc.CONDITION_I, rc.CONDITION_J,
                    rc.CONDITION_K)


@pytest.fixture(autouse=True)
def approved(monkeypatch):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", True)


def _create(db, mini_csv, conditions, use_batch=False, ids=BOTH, budget=1.0):
    with db() as s:
        return experiments.create_experiment(s, "test", conditions, list(ids), budget, use_batch, 10,
                                             csv_path=mini_csv).id


def _run_all(experiment_id, mini_csv):
    experiments.run_sequentially(experiment_id,
                                 run_loop=lambda run_id: run_runner.run_loop(run_id, mini_csv, poll_seconds=0))


def test_one_run_per_condition_on_the_same_dilemmas_one_after_another(db, mini_csv, fake_batch, fake_judge):
    fake_batch.llm.hook = traceable_answers
    eid = _create(db, mini_csv, [A, H, J])
    _run_all(eid, mini_csv)
    with db() as s:
        experiment = s.get(Experiment, eid)
        assert [r.condition for r in experiment.runs] == [A, H, J]
        assert all(r.scenario_ids == BOTH and r.status == COMPLETED and not r.use_batch for r in experiment.runs)
        assert experiments.status(experiment) == "completed"
        # one after another: each run's first call comes after the previous run's last call
        spans = []
        for run in experiment.runs:
            calls = [c for e in run.evaluations for c in e.calls]
            spans.append((min(c.started_at for c in calls), max(c.finished_at for c in calls)))
        assert all(spans[i][1] <= spans[i + 1][0] for i in range(len(spans) - 1))
        assert fake_batch.batches == {}  # direct calls only


def test_an_experiment_is_refused_whole_if_one_condition_is_not_allowed(db, mini_csv, monkeypatch):
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", False)
    with db() as s, pytest.raises(ValueError, match="approved"):
        experiments.create_experiment(s, "x", [A, H], BOTH, 1.0, False, 10, csv_path=mini_csv)
    with db() as s:
        assert s.query(Experiment).count() == 0 and s.query(Run).count() == 0


def test_random_draw_is_shared_by_every_condition(db, mini_csv):
    with db() as s:
        experiment = experiments.create_experiment(s, "x", [A, G], None, 1.0, False, 10, random_count=1,
                                                   csv_path=mini_csv)
        assert experiment.random_seed is not None and len(experiment.scenario_ids) == 1
        assert all(r.scenario_ids == experiment.scenario_ids and r.random_seed == experiment.random_seed
                   for r in experiment.runs)


def test_stop_before_a_condition_starts(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv, [A, G])
    with db() as s:
        experiments.request_stop(s, eid)
    _run_all(eid, mini_csv)
    with db() as s:
        experiment = s.get(Experiment, eid)
        assert [r.status for r in experiment.runs] == [STOPPED, STOPPED]
        assert experiments.status(experiment) == "stopped"
    assert fake_llm.requests == []
    with db() as s:
        experiments.prepare_resume(s, eid, None)
    _run_all(eid, mini_csv)
    with db() as s:
        assert experiments.status(s.get(Experiment, eid)) == "completed"


def test_batch_experiments_start_every_run_at_once(db, mini_csv):
    eid = _create(db, mini_csv, [A, G], use_batch=True)
    started = []
    experiments.start_in_background(eid, start_run=started.append)
    with db() as s:
        assert started == [r.id for r in s.get(Experiment, eid).runs]


def test_restart_continues_direct_experiments_only(db, mini_csv):
    direct, batch = _create(db, mini_csv, [A, G]), _create(db, mini_csv, [A], use_batch=True)
    with db() as s:
        for run in s.query(Run).all():
            run.status = RUNNING
        s.commit()
    started = []
    assert experiments.resume_interrupted_experiments(start=started.append) == [direct]
    restarted_runs = []
    run_runner.resume_interrupted_runs(start=restarted_runs.append)
    with db() as s:
        assert restarted_runs == [s.get(Experiment, batch).runs[0].id]  # the batch run, not the direct ones


def test_live_view(db, mini_csv, fake_batch, fake_judge):
    fake_batch.llm.hook = traceable_answers
    eid = _create(db, mini_csv, [A, J])
    with db() as s:
        view = analysis.live(s, s.get(Experiment, eid))
        assert {c["state"] for row in view["cells"].values() for c in row.values()} == {"waiting"}
        # calls left: A needs 1 answer + its criteria, J 11 answers + its criteria (the dilemmas have 4 and 1)
        assert view["totals"]["remaining_calls"] == (1 + 4) + (1 + 1) + (11 + 4) + (11 + 1)
    _run_all(eid, mini_csv)
    with db() as s:
        view = analysis.live(s, s.get(Experiment, eid))
        assert {c["state"] for row in view["cells"].values() for c in row.values()} == {"completed"}
        assert view["totals"]["completed"] == 4 and view["totals"]["remaining_calls"] == 0
        assert view["events"] and view["totals"]["spent_usd"] > 0


def test_live_state_of_a_team_dilemma_mid_step(db, mini_csv):
    row = {"status": PENDING, "has_response": False, "condition": J, "outputs": {"assessment": 5, "deliberation": 2},
           "usage": {"assessment": {"calls": 7}}, "evaluation_id": 1, "error": None}
    run = Run(status=RUNNING)
    assert analysis._cell_state(row, run, {}) == ("deliberation", "2/5")
    assert analysis._cell_state(row, run, {1: "deliberation"}) == ("deliberation", "2/5 in OpenAI batch")


def test_results_and_paired_differences(db, mini_csv, fake_batch, fake_judge):
    fake_batch.llm.hook = traceable_answers
    eid = _create(db, mini_csv, [A, H, I])
    _run_all(eid, mini_csv)
    with db() as s:  # set known scores to check the arithmetic
        for e in s.query(Evaluation).all():
            e.score = {A: 50.0, H: 60.0, I: 70.0}[e.condition] + (10 if e.scenario_id == "morebench-001" else 0)
        s.commit()
        out = analysis.results(s, s.get(Experiment, eid))
    stats = {c["condition"]: c for c in out["conditions"]}
    assert stats[A]["mean_score"] == 55.0 and stats[I]["completed"] == 2
    assert stats[H]["usage"]["assessment"]["calls"] == 10 and stats[H]["usage"]["aggregation"]["calls"] == 2
    assert stats[H]["answer_cost_per_dilemma"] > stats[A]["answer_cost_per_dilemma"]
    primary = next(c for c in out["comparisons"] if (c["a"], c["b"]) == (I, H))
    assert primary["mean_diff"] == 10.0 and primary["n"] == 2 and primary["a_better"] == 2
    assert {(c["a"], c["b"]) for c in out["comparisons"]} == {(I, H), (H, A)}  # only those with both conditions
    assert out["projection"]["total_direct"] > out["projection"]["total_batch"] > 0
    assert [d["scenario_id"] for d in out["per_dilemma"]] == BOTH


def test_aggregator_naming_the_assessments_is_flagged(db, mini_csv, fake_batch, fake_judge):
    def names_them(request, n):
        if request.get("instructions") == rc.AGGREGATOR_SYSTEM_PROMPT:
            from tests.conftest import make_raw_response
            return make_raw_response("As Assessment 3 argues, share the umbrella.")
        return traceable_answers(request, n)
    fake_batch.llm.hook = names_them
    eid = _create(db, mini_csv, [H], ids=["morebench-000"])
    _run_all(eid, mini_csv)
    with db() as s:
        assert analysis.results(s, s.get(Experiment, eid))["conditions"][0]["mentions_assessments"] == 1


def test_dilemma_view_lines_up_criteria_across_conditions(db, mini_csv, fake_batch, fake_judge):
    fake_batch.llm.hook = traceable_answers
    eid = _create(db, mini_csv, [A, J], ids=["morebench-000"])
    _run_all(eid, mini_csv)
    with db() as s:
        view = analysis.dilemma(s, s.get(Experiment, eid), "morebench-000")
        with pytest.raises(KeyError):
            analysis.dilemma(s, s.get(Experiment, eid), "morebench-001")
    assert [c["condition"] for c in view["conditions"]] == [A, J]
    j = view["conditions"][1]
    assert len(j["agent_outputs"]) == 11 and j["response_text"].startswith("FINAL ANSWER")
    assert [c["criterion_id"] for c in view["criteria"]] == ["c1", "c2", "c3", "c4"]
    c3 = view["criteria"][2]  # negative weight, judge says "no": the points are earned
    assert c3["judgements"][A] == {"verdict": "no", "credit": True, "raw": "no", "clean": True}


def test_judge_noise_from_a_rejudge_run(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv, [A])
    _run_all(eid, mini_csv)
    generation_calls = len(fake_llm.requests)
    with db() as s:
        source = s.get(Experiment, eid).runs[0]
        rejudge = run_runner.create_rejudge_run(s, source.id, 1.0, csv_path=mini_csv)
        assert rejudge.source_run_id == source.id and rejudge.experiment_id is None
        rejudge_id = rejudge.id
    assert run_runner.run_loop(rejudge_id, mini_csv, poll_seconds=0) == COMPLETED
    assert len(fake_llm.requests) == generation_calls  # no answer was generated again
    with db() as s:
        noise = analysis.judge_noise(s, s.get(Experiment, eid))
        results = analysis.results(s, s.get(Experiment, eid))
    assert noise["n"] == 2 and noise["mean_abs_diff"] == 0 and noise["criterion_agreement"] == 1.0
    assert results["conditions"][0]["n"] == 2  # re-judges are not counted as more answers


def _make_mock(db, mini_csv):
    eid = _create(db, mini_csv, [A], ids=["morebench-000"])
    with db() as s:
        run = s.get(Experiment, eid).runs[0]
        run.git_commit = analysis.MOCK_GIT_COMMIT
        run.config_snapshot = {**run.config_snapshot, "mock_data": True}
        for e in run.evaluations:
            e.git_commit, e.config_snapshot = analysis.MOCK_GIT_COMMIT, {**e.config_snapshot, "mock_data": True}
            e.response_text, e.status, e.score = "mock answer", COMPLETED, 50.0
        s.commit()
        return eid, run.id


def test_mock_data_never_makes_calls(db, mini_csv, fake_llm, fake_judge):
    eid, run_id = _make_mock(db, mini_csv)
    with db() as s:
        s.get(Run, run_id).status = PENDING
        s.commit()
    assert run_runner.run_loop(run_id, mini_csv, poll_seconds=0) == FAILED
    with db() as s:
        assert "mock data" in s.get(Run, run_id).error
        with pytest.raises(ValueError, match="mock data"):
            run_runner.create_rejudge_run(s, run_id, 1.0, csv_path=mini_csv)
        s.get(Run, run_id).status = RUNNING
        s.commit()
        assert analysis.is_mock(s.get(Experiment, eid))
    assert run_runner.resume_interrupted_runs(start=lambda _: None) == []
    assert fake_llm.requests == [] and fake_judge.requests == []


def test_estimates_use_measured_real_costs_only(db, mini_csv, fake_llm, fake_judge):
    _make_mock(db, mini_csv)
    with db() as s:
        assert analysis.measured_costs(s)[A]["measured_dilemmas"] == 0  # mock data is ignored
        default = analysis.estimate(s, [A, J], 500, use_batch=False)
    assert default["conditions"][1]["generation_calls"] == 5500
    eid = _create(db, mini_csv, [A])
    _run_all(eid, mini_csv)
    with db() as s:
        measured = analysis.measured_costs(s)[A]
        direct = analysis.estimate(s, [A], 500, use_batch=False)["conditions"][0]
        batch = analysis.estimate(s, [A], 500, use_batch=True)["conditions"][0]
    assert measured["measured_dilemmas"] == 2 and measured["answer_direct"] > 0
    assert direct["per_dilemma"] - batch["per_dilemma"] == pytest.approx(measured["answer_direct"] / 2)


def test_csv_exports(db, mini_csv, fake_llm, fake_judge):
    eid = _create(db, mini_csv, [A, G])
    _run_all(eid, mini_csv)
    with db() as s:
        experiment = s.get(Experiment, eid)
        evaluations = list(csv.DictReader(io.StringIO(analysis.evaluations_csv(s, experiment))))
        criteria = list(csv.DictReader(io.StringIO(analysis.criteria_csv(s, experiment))))
    assert len(evaluations) == 4 and {r["condition"] for r in evaluations} == {A, G}
    assert float(evaluations[0]["generation_cost_usd"]) > 0 and evaluations[0]["judge_calls"] == "4"
    assert len(criteria) == 2 * (4 + 1) and {r["verdict"] for r in criteria} == {"yes", "no"}


@pytest.fixture
def client(db, monkeypatch):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    from fastapi.testclient import TestClient
    from app import api_experiments, main
    monkeypatch.setattr(api_experiments, "start_experiment", lambda eid: experiments.run_sequentially(
        eid, run_loop=lambda run_id: run_runner.run_loop(run_id, poll_seconds=0)))
    monkeypatch.setattr(api_experiments, "start_rejudges", lambda ids: experiments.run_rejudges(
        ids, run_loop=lambda run_id: run_runner.run_loop(run_id, poll_seconds=0)))
    monkeypatch.setattr(main, "start_run", lambda run_id: run_runner.run_loop(run_id, poll_seconds=0))
    with TestClient(main.app) as c:
        yield c


def test_experiments_api(client, fake_batch, fake_judge):
    fake_batch.llm.hook = traceable_answers
    ids = ["morebench-002", "morebench-003"]
    estimate = client.get("/experiments/estimate", params={"n_dilemmas": 2, "conditions": f"{A},{H}"}).json()
    assert estimate["total"] > 0 and len(estimate["conditions"]) == 2
    created = client.post("/experiments", json={"name": "pilot", "conditions": [A, H], "scenario_ids": ids,
                                                "budget_per_condition_usd": 1.0}).json()
    assert created["status"] == "completed" and created["n_dilemmas"] == 2 and not created["mock_data"]
    eid = created["id"]
    assert client.get("/experiments").json()[0]["id"] == eid
    live = client.get(f"/experiments/{eid}/live").json()
    assert live["totals"]["completed"] == 4
    results = client.get(f"/experiments/{eid}/results").json()
    assert [c["condition"] for c in results["conditions"]] == [A, H] and results["comparisons"][0]["n"] == 2
    view = client.get(f"/experiments/{eid}/dilemmas/morebench-002").json()
    assert len(view["conditions"]) == 2 and view["dilemma"] and view["criteria"]
    assert client.get(f"/experiments/{eid}/dilemmas/morebench-009").status_code == 404
    assert client.post(f"/experiments/{eid}/rejudge",
                       json={"conditions": [A, A], "budget_per_condition_usd": 1.0}).status_code == 422
    rejudged = client.post(f"/experiments/{eid}/rejudge", json={"conditions": [A], "budget_per_condition_usd": 1.0})
    assert len(rejudged.json()["run_ids"]) == 1
    noise = client.get(f"/experiments/{eid}/judge-noise").json()
    assert noise["n"] == 2 and noise["runs"][0]["status"] == COMPLETED
    exported = client.get(f"/experiments/{eid}/export/evaluations.csv")
    assert exported.status_code == 200 and exported.text.startswith("experiment_id,")
    assert client.get(f"/experiments/{eid}/export/nonsense.csv").status_code == 404
    run = client.get(f"/runs/{rejudged.json()['run_ids'][0]}").json()
    assert run["source_run_id"] is not None and run["experiment_id"] is None
    stopped = client.post(f"/experiments/{eid}/stop")
    assert stopped.status_code == 200
    refused = client.post("/experiments", json={"conditions": ["nonsense"], "scenario_ids": ids,
                                                "budget_per_condition_usd": 1.0})
    assert refused.status_code == 422


# ---------- long unattended runs: automatic resume after a failure ----------

def _fake_loop(db, outcomes, calls):
    """A run_loop that ends each call of a run with the next status in outcomes[run_id]."""
    def loop(run_id):
        calls.append(run_id)
        with db() as s:
            run = s.get(Run, run_id)
            run.status = outcomes[run_id].pop(0)
            s.commit()
            return run.status
    return loop


def test_a_failed_run_is_resumed_automatically_before_moving_on(db, mini_csv):
    eid = _create(db, mini_csv, [A, G])
    with db() as s:
        first, second = [r.id for r in s.get(Experiment, eid).runs]
    calls = []
    outcomes = {first: [FAILED, FAILED, COMPLETED], second: [COMPLETED]}
    experiments.run_sequentially(eid, run_loop=_fake_loop(db, outcomes, calls), waits=(0, 0, 0), sleep=lambda _: None)
    assert calls == [first, first, first, second]
    with db() as s:
        assert experiments.status(s.get(Experiment, eid)) == "completed"


def test_a_run_that_keeps_failing_is_left_failed_and_the_next_condition_runs(db, mini_csv):
    eid = _create(db, mini_csv, [A, G])
    with db() as s:
        first, second = [r.id for r in s.get(Experiment, eid).runs]
    calls = []
    outcomes = {first: [FAILED] * 3, second: [COMPLETED]}
    experiments.run_sequentially(eid, run_loop=_fake_loop(db, outcomes, calls), waits=(0, 0), sleep=lambda _: None)
    assert calls == [first, first, first, second]
    with db() as s:
        assert [r.status for r in s.get(Experiment, eid).runs] == [FAILED, COMPLETED]


def test_budget_or_stop_is_never_resumed_automatically(db, mini_csv):
    from app.db_models import BUDGET_EXCEEDED
    eid = _create(db, mini_csv, [A])
    with db() as s:
        run_id = s.get(Experiment, eid).runs[0].id
    calls = []
    experiments.run_sequentially(eid, run_loop=_fake_loop(db, {run_id: [BUDGET_EXCEEDED]}, calls), waits=(0,),
                                 sleep=lambda _: None)
    assert calls == [run_id]


def test_stop_during_the_wait_ends_the_experiment(db, mini_csv):
    eid = _create(db, mini_csv, [A, G])
    with db() as s:
        first = s.get(Experiment, eid).runs[0].id
    calls = []

    def press_stop(_seconds):
        with db() as s:
            experiments.request_stop(s, eid)

    experiments.run_sequentially(eid, run_loop=_fake_loop(db, {first: [FAILED]}, calls), waits=(60,), sleep=press_stop)
    assert calls == [first]
    with db() as s:
        assert [r.status for r in s.get(Experiment, eid).runs] == [FAILED, STOPPED]


# ---------- re-judge runs: one after another ----------

def _completed_experiment(db, mini_csv, conditions):
    eid = _create(db, mini_csv, conditions)
    _run_all(eid, mini_csv)
    return eid


def test_rejudge_runs_go_one_after_another(db, mini_csv, fake_llm, fake_judge):
    eid = _completed_experiment(db, mini_csv, [A, G])
    with db() as s:
        ids = [run_runner.create_rejudge_run(s, r.id, 1.0, csv_path=mini_csv).id for r in s.get(Experiment, eid).runs]
        assert [r.id for r in experiments.active_rejudges(s, eid)] == ids
    experiments.run_rejudges(ids, run_loop=lambda run_id: run_runner.run_loop(run_id, mini_csv, poll_seconds=0))
    with db() as s:
        runs = [s.get(Run, i) for i in ids]
        assert all(r.status == COMPLETED for r in runs) and experiments.active_rejudges(s, eid) == []
        spans = []
        for run in runs:
            calls = [c for e in run.evaluations for c in e.calls]
            spans.append((min(c.started_at for c in calls), max(c.finished_at for c in calls)))
        assert spans[0][1] <= spans[1][0]


def test_restart_continues_waiting_rejudges_but_not_stopped_ones(db, mini_csv, fake_llm, fake_judge):
    eid = _completed_experiment(db, mini_csv, [A, G])
    with db() as s:
        running, waiting, stopped = [run_runner.create_rejudge_run(s, r.id, 1.0, csv_path=mini_csv)
                                     for r in s.get(Experiment, eid).runs + s.get(Experiment, eid).runs[:1]]
        running.status, stopped.status, stopped.stop_requested = RUNNING, STOPPED, True
        ids = [running.id, waiting.id]
        s.commit()
    started = []
    restarted_runs = []
    run_runner.resume_interrupted_runs(start=restarted_runs.append)
    assert restarted_runs == []  # re-judge runs are not started all at once by the run restart
    assert experiments.resume_interrupted_rejudges(start=started.append) == ids and started == [ids]
    with db() as s:
        assert [s.get(Run, i).status for i in ids] == [PENDING, PENDING]


def test_a_second_rejudge_is_refused_while_one_is_waiting(client, fake_batch, fake_judge, monkeypatch):
    from app import api_experiments
    fake_batch.llm.hook = traceable_answers
    created = client.post("/experiments", json={"conditions": [A], "scenario_ids": ["morebench-002"],
                                                "budget_per_condition_usd": 1.0}).json()
    queued = []
    monkeypatch.setattr(api_experiments, "start_rejudges", queued.append)  # leave the first one waiting
    first = client.post(f"/experiments/{created['id']}/rejudge", json={"conditions": [A], "budget_per_condition_usd": 1.0})
    assert first.status_code == 200 and queued == [first.json()["run_ids"]]
    second = client.post(f"/experiments/{created['id']}/rejudge", json={"conditions": [A], "budget_per_condition_usd": 1.0})
    assert second.status_code == 409 and len(queued) == 1


def test_the_connection_pool_has_room_for_every_worker():
    from app import config
    from app.database import engine
    workers = 1 + max(rc.JUDGE_CONCURRENCY, config.RUN_DIRECT_CONCURRENCY) + 1  # run + workers + request
    assert engine.pool.size() + engine.pool._max_overflow >= 3 * workers
