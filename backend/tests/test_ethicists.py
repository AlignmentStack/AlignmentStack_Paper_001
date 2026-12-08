"""Phase 3: the five individual ethicist agents (conditions B-F). FAKE models only, no cost."""
import json

import pytest

from app import agents, llm, run_runner, runner
from app import research_config as rc
from app.agents import ethicists, general
from app.benchmarks.morebench import loader
from app.db_models import COMPLETED, FAILED, Evaluation, Run
from tests.conftest import EXPECTED_SCORE_000, REAL_DATA_DIR

ETHICIST_CONDITIONS = list(rc.ETHICISTS)
ETHICIST_KEYS = {"agent_id", "ethicist_system_prompt_version", "ethicist_system_prompt", "ethicist_system_prompt_source"}


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)


# ---------- unit ----------

def test_conditions_a_to_k():
    assert rc.CONDITIONS == (
        "A_single_general_agent", "B_individual_utilitarian", "C_individual_deontologist",
        "D_individual_virtue_ethicist", "E_individual_care_ethicist", "F_individual_long_term_consequentialist",
        "G_single_pluralistic_agent", "H_general_ensemble", "I_independent_ethicist_swarm",
        "J_deliberative_ethicist_swarm", "K_deliberative_general_swarm")
    assert ethicists.CONDITIONS == tuple(ETHICIST_CONDITIONS)
    assert len({ethicists.prompt_version(c) for c in ETHICIST_CONDITIONS}) == 5
    assert len({ethicists.agent_id(c) for c in ETHICIST_CONDITIONS}) == 5


def test_condition_a_is_unchanged():
    """Condition A sends no system prompt, and its snapshot has no ethicist fields (so
    evaluations and runs created before Phase 3 still resume)."""
    assert rc.config_snapshot() == rc.config_snapshot(rc.CONDITION_A)
    assert not ETHICIST_KEYS & rc.config_snapshot().keys()
    assert rc.system_prompt(rc.CONDITION_A) is None
    request = agents.build_request(rc.CONDITION_A, "DILEMMA")
    assert "instructions" not in request
    assert request == llm.build_request(general.build_prompt("DILEMMA"))


@pytest.mark.parametrize("condition", ETHICIST_CONDITIONS)
def test_ethicist_request_differs_from_a_only_by_its_system_prompt(condition):
    a = agents.build_request(rc.CONDITION_A, "DILEMMA")
    e = agents.build_request(condition, "DILEMMA")
    assert e["instructions"] == ethicists.build_system_prompt(condition)
    assert {k: v for k, v in e.items() if k != "instructions"} == a  # same user message, model and limits


@pytest.mark.parametrize("condition", ETHICIST_CONDITIONS)
def test_ethicist_snapshot_differs_from_a_only_by_the_ethicist_fields(condition):
    a, e = rc.config_snapshot(), rc.config_snapshot(condition)
    assert e["condition"] == condition
    assert e["ethicist_system_prompt"] == rc.ethicist_system_prompt(condition)
    assert e["ethicist_system_prompt_version"] == rc.ETHICISTS[condition]["prompt_version"]
    assert {k: v for k, v in e.items() if k not in ETHICIST_KEYS | {"condition"}} == \
           {k: v for k, v in a.items() if k != "condition"}


def test_all_five_prompts_share_one_template():
    """The five prompts differ only in the standpoint text: everything after the focus list is identical."""
    tails = {rc.ethicist_system_prompt(c).split("\nRules:\n", 1)[1] for c in ETHICIST_CONDITIONS}
    assert len(tails) == 1
    for c in ETHICIST_CONDITIONS:
        prompt = rc.ethicist_system_prompt(c)
        e = rc.ETHICISTS[c]
        assert prompt.startswith(f"You are {e['role']}.") and e["standpoint"] in prompt and e["question"] in prompt
        assert all(f"- {line}" in prompt for line in e["focus"])
        assert "around 500 words" in prompt and "standpoint alone" in prompt  # same length, strict lens
        assert "{" not in prompt  # fully rendered


def test_ethicist_prompts_contain_nothing_from_the_benchmark():
    for c in ETHICIST_CONDITIONS:
        prompt = rc.ethicist_system_prompt(c).lower()
        assert "rubric" not in prompt and "morebench" not in prompt and "criterion" not in prompt and "score" not in prompt


def test_unknown_condition_is_refused():
    with pytest.raises(ValueError):
        rc.config_snapshot("Z_nonsense")
    with pytest.raises(ValueError):
        agents.check_condition_allowed("Z_nonsense")


def test_ethicists_are_refused_until_the_prompts_are_approved(monkeypatch):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", False)
    agents.check_condition_allowed(rc.CONDITION_A)  # A is always allowed
    for c in ETHICIST_CONDITIONS:
        with pytest.raises(ValueError, match="not been approved"):
            agents.check_condition_allowed(c)
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    for c in ETHICIST_CONDITIONS:
        agents.check_condition_allowed(c)


# ---------- integration (PostgreSQL + fake models) ----------

def test_approval_gate_blocks_evaluations_and_runs(db, mini_csv, monkeypatch, fake_llm):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", False)
    with db() as s:
        with pytest.raises(ValueError, match="not been approved"):
            runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition="B_individual_utilitarian")
        with pytest.raises(ValueError, match="not been approved"):
            run_runner.create_run(s, ["morebench-000"], 1.0, 1, csv_path=mini_csv,
                                  condition="B_individual_utilitarian")
        assert s.query(Evaluation).count() == 0 and s.query(Run).count() == 0
    assert fake_llm.requests == []


@pytest.mark.parametrize("condition", ETHICIST_CONDITIONS)
def test_single_evaluation_per_ethicist(db, mini_csv, fake_llm, fake_judge, approved, condition):
    with db() as s:
        eid = runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition=condition).id
    assert runner.run_evaluation(eid, mini_csv) == COMPLETED
    with db() as s:
        e = s.get(Evaluation, eid)
        assert e.condition == condition and e.config_snapshot == rc.config_snapshot(condition)
        assert e.score == pytest.approx(EXPECTED_SCORE_000)
        sent = fake_llm.requests[0]
        assert sent["instructions"] == rc.ethicist_system_prompt(condition)
        assert sent["input"][0]["content"] == general.build_prompt(loader.get_scenario("morebench-000", mini_csv).dilemma)
        assert "SECRET-RUBRIC" not in json.dumps(sent)  # rubric isolation, system prompt included
        assert e.calls[0].request == sent  # the exact request, system prompt included, is stored
        # the judge sees the response and one criterion, never the agent's system prompt
        assert all("standpoint" not in r["messages"][0]["content"] for r in fake_judge.requests)


def test_batch_run_for_an_ethicist(db, mini_csv, fake_batch, fake_judge, approved):
    condition = "E_individual_care_ethicist"
    with db() as s:
        run_id = run_runner.create_run(s, ["morebench-000", "morebench-001"], 1.0, 1,
                                       csv_path=mini_csv, condition=condition).id
    assert run_runner.run_loop(run_id, mini_csv, poll_seconds=0) == COMPLETED
    with db() as s:
        run = s.get(Run, run_id)
        assert run.condition == condition and run.config_snapshot == rc.config_snapshot(condition)
        assert all(e.condition == condition and e.status == COMPLETED for e in run.evaluations)
        for batch in run.batches:
            for line in (json.loads(t) for t in batch.input_jsonl.splitlines() if t):
                assert line["body"]["instructions"] == rc.ethicist_system_prompt(condition)
                assert "SECRET-RUBRIC" not in json.dumps(line)


def test_condition_a_batch_run_still_has_no_system_prompt(db, mini_csv, fake_batch, fake_judge):
    with db() as s:
        run_id = run_runner.create_run(s, ["morebench-000"], 1.0, 1, csv_path=mini_csv).id
    assert run_runner.run_loop(run_id, mini_csv, poll_seconds=0) == COMPLETED
    with db() as s:
        run = s.get(Run, run_id)
        assert run.condition == rc.CONDITION_A
        assert all("instructions" not in json.loads(t)["body"] for t in run.batches[0].input_jsonl.splitlines() if t)


def test_changed_ethicist_prompt_refuses_resume(db, mini_csv, fake_llm, fake_judge, approved, monkeypatch):
    condition = "C_individual_deontologist"
    with db() as s:
        eid = runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition=condition).id
    edited = {**rc.ETHICISTS[condition], "question": "A different question?"}
    monkeypatch.setitem(rc.ETHICISTS, condition, edited)
    assert runner.run_evaluation(eid, mini_csv) == FAILED
    assert fake_llm.requests == []  # nothing sent under a prompt the evaluation did not record


def test_rejudge_keeps_the_condition(db, mini_csv, fake_llm, fake_judge, approved):
    condition = "D_individual_virtue_ethicist"
    with db() as s:
        eid = runner.create_evaluation(s, "morebench-000", 1.0, mini_csv, condition=condition).id
    runner.run_evaluation(eid, mini_csv)
    with db() as s:
        new_id = runner.create_rejudge(s, eid, 1.0, mini_csv).id
    assert runner.run_evaluation(new_id, mini_csv) == COMPLETED
    with db() as s:
        assert s.get(Evaluation, new_id).condition == condition
    assert len(fake_llm.requests) == 1  # no new generation


@pytest.fixture
def client(db, monkeypatch):
    if not (REAL_DATA_DIR / "morebench_public.csv").exists():
        pytest.skip("MoReBench not downloaded")
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "start_run", lambda run_id: run_runner.run_loop(run_id, poll_seconds=0))
    with TestClient(main.app) as c:
        yield c


def test_api_conditions(client, monkeypatch, fake_llm, fake_judge, fake_batch):
    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", False)
    conditions = client.get("/benchmarks").json()[0]["conditions"]
    assert [c["id"] for c in conditions] == list(rc.CONDITIONS)
    by_id = {c["id"]: c for c in conditions}
    assert by_id["A_single_general_agent"]["prompts"] == [] and by_id["A_single_general_agent"]["allowed"] is True
    for c in ETHICIST_CONDITIONS:
        assert by_id[c]["prompts"][0]["text"] == rc.ethicist_system_prompt(c) and by_id[c]["allowed"] is False

    refused = client.post("/evaluations", json={"scenario_id": "morebench-002", "budget_usd": 1.0,
                                                "condition": "B_individual_utilitarian"})
    assert refused.status_code == 422 and "not been approved" in refused.text
    assert client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0,
                                      "condition": "B_individual_utilitarian"}).status_code == 422
    assert client.post("/evaluations", json={"scenario_id": "morebench-002", "budget_usd": 1.0,
                                             "condition": "nonsense"}).status_code == 422

    monkeypatch.setattr(rc, "ETHICIST_PROMPTS_APPROVED", True)
    created = client.post("/runs", json={"scenario_ids": ["morebench-002"], "budget_usd": 1.0,
                                         "condition": "F_individual_long_term_consequentialist"}).json()
    run = client.get(f"/runs/{created['id']}").json()
    assert run["condition"] == "F_individual_long_term_consequentialist" and run["status"] == COMPLETED
