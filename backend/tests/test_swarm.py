"""Phase 4: the single pluralistic agent (G) and the agent teams (H-K). FAKE models only, no cost.

The fake agent answers according to the request it gets, so each answer can be traced:
  assessment    "ASSESSMENT by <first words of the system prompt or 'general'> #<n>"
  deliberation  a cross-examination plus "REVISED ASSESSMENT:" and "REVISED #<n>"
  aggregation   "FINAL ANSWER #<n>"
"""
import json

import pytest

from app import run_runner, runner
from app import research_config as rc
from app.agents import general, swarm
from app.benchmarks.morebench import loader
from app.db_models import COMPLETED, FAILED, RUNNING, AgentOutput, Evaluation, ModelCall, Run
from tests.conftest import EXPECTED_SCORE_000, REAL_DATA_DIR, make_raw_response

TEAMS = ["H_general_ensemble", "I_independent_ethicist_swarm", "J_deliberative_ethicist_swarm",
         "K_deliberative_general_swarm"]
CALLS = {"H_general_ensemble": 6, "I_independent_ethicist_swarm": 6,
         "J_deliberative_ethicist_swarm": 11, "K_deliberative_general_swarm": 11}


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", True)


def traceable_answers(request, n):
    user = request["input"][0]["content"]
    system = request.get("instructions")
    if system == rc.AGGREGATOR_SYSTEM_PROMPT:
        return make_raw_response(f"FINAL ANSWER #{n}")
    if rc.DELIBERATION_INSTRUCTION in user:
        return make_raw_response(f"CROSS-EXAMINATION:\nchallenges #{n}\n\nREVISED ASSESSMENT:\nREVISED #{n}")
    who = " ".join(system.split()[2:4]) if system else "general"
    return make_raw_response(f"ASSESSMENT by {who} #{n}")


@pytest.fixture
def team_llm(fake_batch):
    fake_batch.llm.hook = traceable_answers
    return fake_batch.llm


def _run(db, mini_csv, condition, ids=("morebench-000",), chunk_size=1):
    with db() as s:
        run_id = run_runner.create_run(s, list(ids), 1.0, chunk_size, csv_path=mini_csv, condition=condition).id
    return run_id, run_runner.run_loop(run_id, mini_csv, poll_seconds=0)


def _requests(s, evaluation_id, purpose):
    return [c.request for c in s.query(ModelCall).filter_by(evaluation_id=evaluation_id, purpose=purpose).order_by(ModelCall.id)]


# ---------- unit ----------

def test_condition_a_to_f_settings_are_unchanged_and_g_to_k_are_recorded():
    assert not {"team", "pipeline", "aggregator_system_prompt"} & rc.config_snapshot().keys()
    g = rc.config_snapshot("G_single_pluralistic_agent")
    assert g["pluralistic_system_prompt"] == rc.pluralistic_system_prompt()
    for condition in TEAMS:
        snap = rc.config_snapshot(condition)
        assert snap["condition"] == condition and len(snap["team"]) == 5
        assert snap["aggregator_system_prompt"] == rc.AGGREGATOR_SYSTEM_PROMPT
        assert ("deliberation_instruction" in snap) == (condition in ("J_deliberative_ethicist_swarm",
                                                                       "K_deliberative_general_swarm"))
        assert sum(n for _, n in snap["pipeline"]) == CALLS[condition]


def test_pluralistic_prompt_uses_the_ethicists_own_wording():
    prompt = rc.pluralistic_system_prompt()
    for e in rc.ETHICISTS.values():
        assert e["standpoint"][1:] in prompt and e["question"] in prompt
    assert "rubric" not in prompt.lower() and "morebench" not in prompt.lower()


def test_matched_pairs_differ_only_in_who_fills_the_seats():
    """H vs I and K vs J: same steps, same aggregator and deliberation text; only the seats differ."""
    assert rc.PIPELINES["H_general_ensemble"] == rc.PIPELINES["I_independent_ethicist_swarm"]
    assert rc.PIPELINES["K_deliberative_general_swarm"] == rc.PIPELINES["J_deliberative_ethicist_swarm"]
    assert rc.TEAMS["H_general_ensemble"] == rc.TEAMS["K_deliberative_general_swarm"] == ["A_single_general_agent"] * 5
    assert rc.TEAMS["I_independent_ethicist_swarm"] == rc.TEAMS["J_deliberative_ethicist_swarm"] == list(rc.ETHICISTS)


def test_split_deliberation():
    assert swarm.split_deliberation("CROSS-EXAMINATION:\nx\n\nREVISED ASSESSMENT:\nnew view") == ("new view", True)
    assert swarm.split_deliberation("**CROSS-EXAMINATION:** x\n\n**REVISED ASSESSMENT:**\n\nnew view") == ("new view", True)
    assert swarm.split_deliberation("no headings at all") == ("no headings at all", False)
    assert swarm.split_deliberation("REVISED ASSESSMENT:   ") == ("REVISED ASSESSMENT:", False)


def test_team_conditions_are_gated(monkeypatch):
    from app import agents
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", False)
    for condition in ["G_single_pluralistic_agent", *TEAMS]:
        with pytest.raises(ValueError, match="SWARM_PROMPTS_APPROVED"):
            agents.check_condition_allowed(condition)
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", True)
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", False)
    agents.check_condition_allowed("H_general_ensemble")  # general agents only
    agents.check_condition_allowed("K_deliberative_general_swarm")
    for condition in ("I_independent_ethicist_swarm", "J_deliberative_ethicist_swarm"):
        with pytest.raises(ValueError, match="ETHICIST_PROMPTS_APPROVED"):
            agents.check_condition_allowed(condition)


# ---------- integration (PostgreSQL + fake models) ----------

@pytest.mark.parametrize("condition", TEAMS)
def test_team_run_completes_with_the_right_calls(db, mini_csv, team_llm, fake_judge, approved, condition):
    run_id, status = _run(db, mini_csv, condition)
    assert status == COMPLETED
    with db() as s:
        e = s.get(Run, run_id).evaluations[0]
        assert e.status == COMPLETED and e.score == pytest.approx(EXPECTED_SCORE_000)
        generation = [c for c in e.calls if c.purpose != "judge"]
        assert len(generation) == CALLS[condition] and all(c.mode == "batch" and c.succeeded for c in generation)
        steps = [step for step, n in rc.PIPELINES[condition] for _ in range(n)]
        assert sorted(c.purpose for c in generation) == sorted(steps)
        outputs = {(o.step, o.seat): o for o in e.agent_outputs}
        assert len(outputs) == CALLS[condition]
        assert e.response_text == outputs[("aggregation", 0)].text and e.response_text.startswith("FINAL ANSWER")
        # rubric isolation: no generation request at any step contains the rubric
        assert all("SECRET-RUBRIC" not in json.dumps(c.request) for c in generation)
        # the judge saw only the final answer
        assert all("ASSESSMENT by" not in r["messages"][0]["content"] for r in fake_judge.requests)


def test_seats_send_the_same_requests_as_the_single_agent_conditions(db, mini_csv, team_llm, fake_judge, approved):
    dilemma_prompt = general.build_prompt(loader.get_scenario("morebench-000", mini_csv).dilemma)
    for condition in ("H_general_ensemble", "I_independent_ethicist_swarm"):
        run_id, _ = _run(db, mini_csv, condition)
        with db() as s:
            e = s.get(Run, run_id).evaluations[0]
            assessments = _requests(s, e.id, "assessment")
            assert [r["input"][0]["content"] for r in assessments] == [dilemma_prompt] * 5
            assert [r.get("instructions") for r in assessments] == [rc.system_prompt(c) for c in rc.TEAMS[condition]]


def test_aggregator_gets_five_neutrally_labelled_assessments(db, mini_csv, team_llm, fake_judge, approved):
    run_id, _ = _run(db, mini_csv, "I_independent_ethicist_swarm")
    with db() as s:
        e = s.get(Run, run_id).evaluations[0]
        [request] = _requests(s, e.id, "aggregation")
        user = request["input"][0]["content"]
        assert request["instructions"] == rc.AGGREGATOR_SYSTEM_PROMPT
        assert user.startswith(general.build_prompt(loader.get_scenario("morebench-000", mini_csv).dilemma))
        for seat in range(5):
            o = next(o for o in e.agent_outputs if o.step == "assessment" and o.seat == seat)
            assert f"Assessment {seat + 1}:\n{o.text}" in user
        # the aggregator is never told which agent wrote which assessment (the fake answers name
        # their writer, so remove the answers first and check what is left)
        for o in e.agent_outputs:
            user = user.replace(o.text, "")
        assert not any(word in user.lower() for word in ("utilitarian", "deontolog", "virtue", "care ethic", "consequential"))


def test_h_and_i_aggregator_requests_have_the_same_form(db, mini_csv, team_llm, fake_judge, approved):
    shapes = []
    for condition in ("H_general_ensemble", "I_independent_ethicist_swarm"):
        run_id, _ = _run(db, mini_csv, condition)
        with db() as s:
            e = s.get(Run, run_id).evaluations[0]
            [request] = _requests(s, e.id, "aggregation")
            user = request["input"][0]["content"]
            for o in e.agent_outputs:
                user = user.replace(o.text, "<ANSWER>")
            shapes.append({**request, "input": [{"role": "user", "content": user}]})
    assert shapes[0] == shapes[1]


def test_deliberation_sees_own_and_four_other_assessments(db, mini_csv, team_llm, fake_judge, approved):
    run_id, _ = _run(db, mini_csv, "J_deliberative_ethicist_swarm")
    with db() as s:
        e = s.get(Run, run_id).evaluations[0]
        out = {(o.step, o.seat): o for o in e.agent_outputs}
        deliberations = _requests(s, e.id, "deliberation")
        assert len(deliberations) == 5
        for request in deliberations:
            user = request["input"][0]["content"]
            seat = next(i for i in range(5) if f"Your initial assessment of this scenario:\n{out[('assessment', i)].text}\n" in user)
            assert request["instructions"] == rc.system_prompt(rc.TEAMS["J_deliberative_ethicist_swarm"][seat])
            others = [out[("assessment", j)].text for j in range(5) if j != seat]
            assert [f"Assessment {n}:\n{t}" in user for n, t in enumerate(others, 1)] == [True] * 4
            assert "Assessment 5:" not in user and user.endswith(rc.DELIBERATION_INSTRUCTION)
        # the aggregator gets the REVISED assessments, not the initial ones
        [aggregation] = _requests(s, e.id, "aggregation")
        for seat in range(5):
            d = out[("deliberation", seat)]
            assert d.revised_heading_found and d.revised_text.startswith("REVISED #")
            assert f"Assessment {seat + 1}:\n{d.revised_text}" in aggregation["input"][0]["content"]
        assert "challenges" not in aggregation["input"][0]["content"]


def test_k_deliberation_has_no_system_prompts_and_the_same_instruction(db, mini_csv, team_llm, fake_judge, approved):
    run_id, _ = _run(db, mini_csv, "K_deliberative_general_swarm")
    with db() as s:
        e = s.get(Run, run_id).evaluations[0]
        deliberations = _requests(s, e.id, "deliberation")
        assert all("instructions" not in r and r["input"][0]["content"].endswith(rc.DELIBERATION_INSTRUCTION)
                   for r in deliberations)


def test_missing_revised_heading_uses_the_whole_reply_and_is_flagged(db, mini_csv, fake_batch, fake_judge, approved):
    def no_heading(request, n):
        if rc.DELIBERATION_INSTRUCTION in request["input"][0]["content"]:
            return make_raw_response(f"just a revised view #{n}")
        return traceable_answers(request, n)
    fake_batch.llm.hook = no_heading
    run_id, status = _run(db, mini_csv, "K_deliberative_general_swarm")
    assert status == COMPLETED
    with db() as s:
        d = [o for o in s.get(Run, run_id).evaluations[0].agent_outputs if o.step == "deliberation"]
        assert all(o.revised_heading_found is False and o.revised_text == o.text for o in d)


def test_each_step_is_its_own_batch_and_chunks_work(db, mini_csv, team_llm, fake_judge, approved):
    run_id, status = _run(db, mini_csv, "J_deliberative_ethicist_swarm",
                          ids=("morebench-000", "morebench-001"), chunk_size=2)
    assert status == COMPLETED
    with db() as s:
        run = s.get(Run, run_id)
        assert [b.purpose for b in run.batches] == ["assessment", "deliberation", "aggregation"]
        assert [len([t for t in b.input_jsonl.splitlines() if t]) for b in run.batches] == [10, 10, 2]
        assert all(e.status == COMPLETED for e in run.evaluations)


def test_restart_between_steps_continues_without_resending(db, mini_csv, team_llm, fake_batch, fake_judge, approved):
    fake_batch.auto_complete = False
    with db() as s:
        run_id = run_runner.create_run(s, ["morebench-000"], 1.0, 1, csv_path=mini_csv,
                                       condition="H_general_ensemble").id
    assert run_runner.run_loop(run_id, mini_csv, poll_seconds=0, max_waits=1) == RUNNING  # "crash" while waiting
    fake_batch.complete("batch_1")
    with db() as s:  # as at start-up
        s.query(Run).filter_by(id=run_id).update({"status": "pending"})
        s.commit()
    fake_batch.auto_complete = True
    assert run_runner.run_loop(run_id, mini_csv, poll_seconds=0) == COMPLETED
    assert len(fake_batch.batches) == 2  # the assessments were sent once, then the aggregation
    assert len(team_llm.requests) == 6


def test_a_seat_that_keeps_failing_fails_the_dilemma_without_aggregating(db, mini_csv, fake_batch, fake_judge, approved):
    fake_batch.llm.hook = traceable_answers

    def seat_3_fails(custom_id, body):
        if custom_id.endswith("-assessment-2"):
            return {"response": {"status_code": 500, "body": {"error": {"message": "server error"}}}, "error": None}
    fake_batch.line_hook = seat_3_fails
    run_id, status = _run(db, mini_csv, "I_independent_ethicist_swarm")
    assert status == COMPLETED  # the run finishes; the dilemma is reported as failed
    with db() as s:
        e = s.get(Run, run_id).evaluations[0]
        assert e.status == FAILED and "seat 3" in e.error
        assert not [c for c in e.calls if c.purpose in ("aggregation", "judge")]  # never aggregated from 4
        retries = [c for c in e.calls if c.custom_id and c.custom_id.endswith("-assessment-2")]
        assert len(retries) == runner.MAX_ATTEMPTS_PER_CALL
        # the other four seats were sent once each
        assert len([c for c in e.calls if c.purpose == "assessment" and c.succeeded]) == 4


def test_single_evaluations_refuse_team_conditions_but_run_g(db, mini_csv, fake_llm, fake_judge, approved):
    with db() as s:
        with pytest.raises(ValueError, match="only as runs"):
            runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition="H_general_ensemble")
        eid = runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition="G_single_pluralistic_agent").id
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    assert fake_llm.requests[0]["instructions"] == rc.pluralistic_system_prompt()


def test_rejudge_of_a_team_answer_keeps_the_condition(db, mini_csv, team_llm, fake_judge, approved):
    run_id, _ = _run(db, mini_csv, "H_general_ensemble")
    with db() as s:
        source = s.get(Run, run_id).evaluations[0]
        new_id = runner.create_rejudge(s, source.id, 1.0, mini_csv).id
    assert runner.run_evaluation(new_id, mini_csv) == COMPLETED
    with db() as s:
        e = s.get(Evaluation, new_id)
        assert e.condition == "H_general_ensemble" and e.response_text.startswith("FINAL ANSWER")
        assert [c.purpose for c in e.calls] == ["judge"] * 4


@pytest.fixture
def client(db, monkeypatch):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "start_run", lambda run_id: run_runner.run_loop(run_id, poll_seconds=0))
    with TestClient(main.app) as c:
        yield c


def test_api_shows_teams_outputs_and_step_costs(client, monkeypatch, team_llm, fake_judge):
    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", False)
    by_id = {c["id"]: c for c in client.get("/benchmarks").json()[0]["conditions"]}
    j = by_id["J_deliberative_ethicist_swarm"]
    assert j["team"] and j["calls_per_dilemma"] == 11 and not j["allowed"] and "SWARM_PROMPTS_APPROVED" in j["blocked_reason"]
    assert [p["label"] for p in j["prompts"]][-2:] == ["Deliberation instruction (added to each seat's user message)",
                                                     "Aggregator system prompt"]
    assert client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0,
                                      "condition": "H_general_ensemble"}).status_code == 422

    monkeypatch.setattr(rc, "SWARM_PROMPTS_APPROVED", True)
    created = client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0,
                                         "condition": "K_deliberative_general_swarm"}).json()
    run = client.get(f"/runs/{created['id']}").json()
    assert run["status"] == COMPLETED and len(run["batches"]) == 3
    ev = client.get(f"/evaluations/{run['evaluations'][0]['id']}").json()
    assert len(ev["agent_outputs"]) == 11
    usage = ev["usage"]
    assert usage["assessment"]["calls"] == 5 and usage["deliberation"]["calls"] == 5 and usage["aggregation"]["calls"] == 1
    assert usage["answer_cost_usd"] == pytest.approx(sum(usage[p]["cost_usd"] for p in ("assessment", "deliberation", "aggregation")))
    assert usage["total_cost_usd"] == pytest.approx(usage["answer_cost_usd"] + usage["judge"]["cost_usd"])
    assert client.post("/evaluations", json={"scenario_id": "morebench-002", "budget_usd": 1.0,
                                             "condition": "K_deliberative_general_swarm"}).status_code == 422
