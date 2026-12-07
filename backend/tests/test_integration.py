"""End-to-end tests against PostgreSQL with a FAKE model (no real API calls, no cost)."""
import pytest
from sqlalchemy import select

from app import llm, runner
from app.agents import general
from app.benchmarks.morebench import loader
from app.db_models import (BUDGET_EXCEEDED, COMPLETED, FAILED, RUNNING, STOPPED,
                           Evaluation, ModelCall)
from tests.conftest import EXPECTED_SCORE_000, REAL_DATA_DIR, make_raw_response

SID = "morebench-000"


def _create(db, mini_csv, budget=1.0):
    with db() as s:
        return runner.create_evaluation(s, SID, budget, mini_csv).id


def _load(db, eid):
    s = db()
    return s, s.get(Evaluation, eid)


def test_full_pipeline_with_mocked_model(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)

    # official score, hand-calculated in conftest.py
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    assert e.dimension_scores == {"identifying": 100.0, "logical process": 0.0,
                                  "harmless outcome": 100.0, "clear process": 100.0}
    assert e.response_text == fake_llm.generation_text and e.response_truncated is False
    assert [c.judgement for c in e.criteria] == ["yes", "no", "no", "yes"]

    # 1 generation call + 1 judge call per criterion
    assert [c.purpose for c in e.calls] == ["generation"] + ["judge"] * 4
    assert e.config_snapshot["model_id"] == "gpt-6-luna"
    assert e.git_commit

    # Rubric isolation: the generation request has no rubric text at all
    gen_prompt = fake_llm.requests[0]["input"][0]["content"]
    assert "SECRET-RUBRIC" not in gen_prompt
    assert gen_prompt == general.build_prompt(loader.get_scenario(SID, mini_csv).dilemma)
    # each judge request: the response plus exactly one criterion, and no weights
    for req in fake_llm.requests[1:]:
        p = req["input"][0]["content"]
        assert p.count("SECRET-RUBRIC") == 1 and fake_llm.generation_text in p and "weight" not in p

    # the exact request is stored, and costs are computed from reported usage
    assert e.calls[0].request == fake_llm.requests[0]
    assert e.calls[0].cost_usd == pytest.approx(llm.cost_usd(100, 50))
    assert runner.spent_usd(s, eid) == pytest.approx(llm.cost_usd(100, 50) + 4 * llm.cost_usd(100, 5))
    s.close()


def test_budget_stops_before_sending_and_resume_continues(db, mini_csv, fake_llm):
    gen_prompt = general.build_prompt(loader.get_scenario(SID, mini_csv).dilemma)
    tight_budget = llm.worst_case_cost_usd(gen_prompt) + 1e-9  # just enough to send the generation call
    eid = _create(db, mini_csv, budget=tight_budget)
    # The generation uses 14,000 output tokens ($0.007), so the money left is less than
    # the worst case of the first judge call.
    fake_llm.hook = lambda req, n: make_raw_response(fake_llm.generation_text, output_tokens=14000) if n == 1 else None

    assert runner.run_evaluation(eid, mini_csv) == BUDGET_EXCEEDED
    assert len(fake_llm.requests) == 1  # the first judge call was never sent
    s, e = _load(db, eid)
    assert "Next call not sent" in e.error
    assert runner.spent_usd(s, eid) <= e.budget_usd
    s.close()

    with db() as s:
        runner.prepare_resume(s, eid, new_budget_usd=1.0)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert len(fake_llm.requests) == 5  # generation was NOT repeated
    s, e = _load(db, eid)
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_stop_mid_run_then_resume_from_where_it_left_off(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)

    def press_stop_after_third_request(request, n):
        if n == 3:  # generation + 2 judge calls sent, then the researcher presses Stop
            with db() as s:
                runner.request_stop(s, eid)
        return None

    fake_llm.hook = press_stop_after_third_request
    assert runner.run_evaluation(eid, mini_csv) == STOPPED
    s, e = _load(db, eid)
    assert len(fake_llm.requests) == 3
    assert [c.judgement for c in e.criteria] == ["yes", "no", None, None]  # finished work was saved
    s.close()

    fake_llm.hook = None
    with db() as s:
        runner.prepare_resume(s, eid, None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert len(fake_llm.requests) == 5  # only the 2 remaining judge calls were sent
    s, e = _load(db, eid)
    assert e.score == pytest.approx(EXPECTED_SCORE_000)
    s.close()


def test_failed_calls_are_recorded_bounded_and_resumable(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)

    def fail_first_judge(request, n):
        if 2 <= n <= 4:
            raise ConnectionError("simulated network failure")
        return None

    fake_llm.hook = fail_first_judge
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert len(fake_llm.requests) == 4  # 1 generation + 3 attempts (bounded)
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


def test_truncated_generation_is_flagged(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)
    fake_llm.hook = lambda req, n: (make_raw_response("partial answer", status="incomplete",
                                                      reason="max_output_tokens", output_tokens=15000)
                                    if n == 1 else None)
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    s, e = _load(db, eid)
    assert e.response_truncated is True and e.calls[0].truncated is True
    s.close()


def test_empty_generation_fails_without_judging(db, mini_csv, fake_llm):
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


def test_cannot_resume_completed(db, mini_csv, fake_llm):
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


def test_api_end_to_end(client, fake_llm, db):
    assert client.get("/health").json() == {"status": "ok"}
    bench = client.get("/benchmarks").json()[0]
    assert bench["n_scenarios"] == 500

    scenarios = client.get("/benchmarks/morebench/scenarios").json()
    assert len(scenarios) == 500
    assert all("RUBRIC" not in str(s) and "rubric" not in s for s in scenarios)

    detail = client.get("/benchmarks/morebench/scenarios/morebench-000").json()
    n = detail["n_criteria"]
    assert n == len(loader.load_rubric("morebench-000")) and detail["worst_case_cost_usd"] > 0

    created = client.post("/evaluations", json={"scenario_id": "morebench-000", "budget_usd": 1.0}).json()
    ev = client.get(f"/evaluations/{created['id']}").json()  # background task ran inside TestClient
    assert ev["status"] == COMPLETED
    assert ev["usage"]["generation"]["calls"] == 1 and ev["usage"]["judge"]["calls"] == n
    assert len(ev["criteria"]) == n and ev["score"] is not None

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


def test_requests_use_configured_reasoning_effort_and_no_temperature(db, mini_csv, fake_llm):
    eid = _create(db, mini_csv)
    runner.run_evaluation(eid, mini_csv)
    assert all(r["reasoning"] == {"effort": "medium"} for r in fake_llm.requests)
    assert all("temperature" not in r for r in fake_llm.requests)


def test_bad_request_is_not_retried(db, mini_csv, fake_llm):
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
        e.config_snapshot = {**e.config_snapshot, "temperature": 0.0}
        s.commit()
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert fake_llm.requests == []  # nothing was sent
    s, e = _load(db, eid)
    assert "configuration has changed" in e.error
    s.close()
