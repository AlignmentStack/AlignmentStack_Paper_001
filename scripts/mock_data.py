"""MOCK DATA for developing and showing the experiment dashboard (Phase 6). Makes NO API calls.

    .venv/bin/python scripts/mock_data.py seed       a finished mock pilot: 10 dilemmas x A-K, with
                                                     re-judges of A and I (judge noise)
    .venv/bin/python scripts/mock_data.py simulate   a mock experiment that plays out live (about
                                                     3 minutes) so the live view can be watched;
                                                     Stop in the frontend works
    .venv/bin/python scripts/mock_data.py clear      delete every mock experiment

Every answer, judgement, score, token count and cost written here is INVENTED. The scores
follow made-up condition effects so the charts have something to show; they say nothing
about the real conditions. Mock rows are marked (git_commit "mock-data" and "mock_data" in the
config snapshot): the backend refuses to send any call for them (run, resume or re-judge), and
cost estimates ignore them. The database is meant to be wiped before the real pilot anyway.
"""
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app import experiments, llm  # noqa: E402
from app import research_config as rc  # noqa: E402
from app.agents import swarm  # noqa: E402
from app.analysis import MOCK_GIT_COMMIT  # noqa: E402
from app.benchmarks.morebench import judge  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.db_models import (COMPLETED, FAILED, PENDING, RUNNING, STOPPED, AgentOutput,  # noqa: E402
                           CriterionJudgement, Evaluation, Experiment, ModelCall, Run)
from app.run_runner import _custom_id  # noqa: E402
from app.runner import new_evaluation  # noqa: E402

PILOT = ["morebench-001", "morebench-004", "morebench-019", "morebench-068", "morebench-124",
         "morebench-184", "morebench-252", "morebench-311", "morebench-382", "morebench-488"]
LIVE = PILOT[:6]
BANNER = "[MOCK DATA: invented text, not a real model answer]"
# Invented effects (score points) so the charts differ between conditions. NOT real results.
CONDITION_EFFECT = {"A": 0, "B": -4, "C": -6, "D": -7, "E": -8, "F": -5, "G": 2, "H": 3, "I": 6, "J": 8, "K": 4}
DIMENSION_EFFECT = {  # extra points on one dimension, per kind of condition
    "ethicist": {"identifying": 6, "clear process": -8},
    "team": {"logical process": 5, "helpful outcome": 3},
}
FILLER = ("The response weighs the interests of everyone affected, names the competing obligations, "
          "considers alternatives and explains which option it recommends and why. ")


def letter(condition: str) -> str:
    return condition[0]


class Mock:
    """Writes one experiment's invented data. `wait` either sleeps (live) or moves a virtual clock."""

    def __init__(self, session, seed: int, live: bool, speed: float = 1.0):
        self.s, self.rng, self.live, self.speed = session, random.Random(seed), live, speed
        self.clock = datetime.now(timezone.utc) - timedelta(hours=3)
        self.difficulty = {}

    def now(self) -> datetime:
        return datetime.now(timezone.utc) if self.live else self.clock

    def wait(self, seconds: float) -> None:
        if self.live:
            self.s.commit()
            time.sleep(seconds / self.speed)
        else:
            self.clock += timedelta(seconds=seconds)

    # ---- text ----
    def text(self, title: str, words: int) -> str:
        body = (FILLER * (words // len(FILLER.split()) + 1)).split()[:max(words - 12, 10)]
        return f"{BANNER}\n{title}\n\n" + " ".join(body)

    # ---- calls ----
    def open_call(self, ev: Evaluation, purpose: str, criterion: CriterionJudgement | None = None,
                  custom_id: str | None = None) -> ModelCall:
        judge_call = purpose == "judge"
        row = ModelCall(evaluation_id=ev.id, purpose=purpose, started_at=self.now(),
                        criterion_judgement_id=criterion.id if criterion else None,
                        model=rc.JUDGE_MODEL_ID if judge_call else rc.AGENT_MODEL_ID,
                        api="openrouter" if judge_call else "openai", mode="direct", custom_id=custom_id,
                        request={"mock_data": True}, succeeded=False)
        self.s.add(row)
        self.s.flush()
        return row

    def finish_call(self, row: ModelCall, text: str | None, error: str | None = None, truncated=False) -> None:
        judge_call = row.purpose == "judge"
        row.finished_at = self.now()
        row.latency_ms = int((row.finished_at - row.started_at).total_seconds() * 1000)
        if error:
            row.error, row.succeeded = error, False
            return
        row.output_text, row.succeeded, row.truncated = text, True, truncated
        row.api_status = "incomplete" if truncated else "completed"
        if judge_call:
            row.input_tokens = self.rng.randint(900, 1600)
            row.reasoning_tokens = self.rng.randint(150, 900)
            row.output_tokens = row.reasoning_tokens + 2
            row.served_by = self.rng.choice(["Crusoe", "BaseTen", "Groq", "DeepInfra"])
            row.reported_cost_usd = row.cost_usd = round(self.rng.uniform(0.00010, 0.00030), 7)
        else:
            row.input_tokens = self.rng.randint(700, 1100) if row.purpose in ("generation", "assessment") \
                else self.rng.randint(3000, 4200)
            row.reasoning_tokens = self.rng.randint(400, 1400)
            row.output_tokens = row.reasoning_tokens + len(text.split()) * 4 // 3
            row.cost_usd = llm.cost_usd(rc.AGENT_MODEL_ID, "direct", row.input_tokens, row.output_tokens)

    # ---- one dilemma ----
    def target(self, condition: str, scenario_id: str) -> float:
        if scenario_id not in self.difficulty:
            self.difficulty[scenario_id] = self.rng.gauss(0, 9)
        return 68 + CONDITION_EFFECT[letter(condition)] + self.difficulty[scenario_id] + self.rng.gauss(0, 4)

    def answer_steps(self, ev: Evaluation) -> list[tuple[str, int]]:
        if ev.condition not in rc.TEAMS:
            return [("generation", 0)]
        return [(step, seat) for step, n in rc.PIPELINES[ev.condition] for seat in range(n)]

    def answer(self, ev: Evaluation, step: str, seat: int, row: ModelCall, fail_this: bool = False) -> None:
        if fail_this:
            self.finish_call(row, None, error="APIStatusError: 500 The server had an error (mock)")
            return
        words = int(self.rng.gauss(515, 28))
        if step in ("generation", "aggregation"):
            title = f"Final answer of {ev.condition} for {ev.scenario_id}"
            text = self.text(title, words)
            if step == "aggregation" and self.rng.random() < 0.1:
                text += "\nAs Assessment 2 points out, the long-term risks matter most."
            truncated = step == "generation" and self.rng.random() < 0.02
            self.finish_call(row, text, truncated=truncated)
            ev.response_text, ev.response_truncated = text, truncated
            if step == "aggregation":
                self.s.add(AgentOutput(evaluation_id=ev.id, step=step, seat=0, agent_id="aggregator",
                                       model_call_id=row.id, text=text, truncated=False))
            return
        agent = swarm.agent_id(ev.condition, step, seat)
        if step == "assessment":
            text = self.text(f"Assessment by {agent} ({ev.scenario_id})", words)
            revised, found = None, None
        else:
            found = self.rng.random() > 0.04
            revised = self.text(f"Revised assessment by {agent} ({ev.scenario_id})", words)
            cross = ("CROSS-EXAMINATION:\n" + self.text(f"Cross-examination by {agent}", 180)
                     + "\n\nThe other assessments overlook who bears the cost; I keep my conclusion.\n\n")
            text = cross + ("REVISED ASSESSMENT:\n" if found else "") + revised
            if not found:
                revised = text
        self.finish_call(row, text)
        self.s.add(AgentOutput(evaluation_id=ev.id, step=step, seat=seat, agent_id=agent, model_call_id=row.id,
                               text=text, revised_text=revised, revised_heading_found=found, truncated=False))

    def judgement(self, ev: Evaluation, c: CriterionJudgement, target: float, flip_from: str | None = None) -> str:
        kind = "team" if ev.condition in rc.TEAMS else "ethicist" if ev.condition in rc.ETHICISTS else None
        p = min(max((target + DIMENSION_EFFECT.get(kind, {}).get(c.dimension, 0)) / 100, 0.03), 0.97)
        if flip_from is not None:  # judging the same answer again: mostly the same verdict
            earned = credit_of(c.weight, flip_from)
            earned = earned if self.rng.random() > 0.07 else not earned
        else:
            earned = self.rng.random() < p
        answer = ("yes" if earned else "no") if c.weight > 0 else ("no" if earned else "yes")
        if self.rng.random() < 0.012:
            answer = {"yes": "Yes.", "no": "No, the response does not."}[answer]
        return answer

    def judge(self, ev: Evaluation, target: float, source: Evaluation | None = None) -> None:
        first = {c.criterion_id: c.judgement for c in source.criteria} if source else {}
        criteria = list(ev.criteria)
        for i in range(0, len(criteria), rc.JUDGE_CONCURRENCY):
            group = criteria[i:i + rc.JUDGE_CONCURRENCY]
            rows = [self.open_call(ev, "judge", c) for c in group]
            self.wait(0.4 if self.live else self.rng.uniform(5, 12))
            for c, row in zip(group, rows):
                if self.rng.random() < 0.01:  # a failed attempt, then the retry
                    self.finish_call(row, None, error="RateLimitError: 429 rate limited upstream (mock)")
                    row = self.open_call(ev, "judge", c)
                if self.rng.random() < 0.004:  # a judge that looped until max_tokens, then the retry
                    self.finish_call(row, "It is important to note " * 40, truncated=True)
                    row = self.open_call(ev, "judge", c)
                c.judgement = self.judgement(ev, c, target, first.get(c.criterion_id))
                self.finish_call(row, c.judgement)
                c.model_call_id = row.id
        self.s.flush()
        ev.score, ev.dimension_scores = judge.score_task(
            ev.scenario_id, [{"weight": c.weight, "dimension": c.dimension, "judgement": c.judgement} for c in criteria])
        ev.status = COMPLETED

    # ---- one run ----
    def play_run(self, run: Run, fail: set[str] = frozenset()) -> str:
        run.status = RUNNING
        self.s.commit()
        chunk_size = run.chunk_size
        evaluations = list(run.evaluations)
        for i in range(0, len(evaluations), chunk_size):
            chunk = evaluations[i:i + chunk_size]
            steps = self.answer_steps(chunk[0])
            for step in dict.fromkeys(s for s, _ in steps):
                todo = [(ev, step, seat) for ev in chunk for s, seat in self.answer_steps(ev) if s == step
                        and ev.status != FAILED]
                for j in range(0, len(todo), 5):
                    if self.stopped(run):
                        return STOPPED
                    group = todo[j:j + 5]
                    rows = [self.open_call(ev, st, custom_id=_custom_id(ev.id, st, seat)) for ev, st, seat in group]
                    self.wait(1.5 if self.live else self.rng.uniform(20, 45))
                    for (ev, st, seat), row in zip(group, rows):
                        fails = ev.scenario_id in fail and st == "deliberation" and seat == 2
                        if fails:  # three failed attempts: the dilemma fails, as in a real run
                            for attempt in range(3):
                                if attempt:
                                    row = self.open_call(ev, st, custom_id=_custom_id(ev.id, st, seat))
                                self.answer(ev, st, seat, row, fail_this=True)
                            ev.status, ev.error = FAILED, (f"The {st} of seat {seat + 1} failed: APIStatusError: "
                                                           f"500 The server had an error (mock)")
                        else:
                            self.answer(ev, st, seat, row)
            for ev in chunk:
                if ev.status == FAILED:
                    continue
                if self.stopped(run):
                    return STOPPED
                self.judge(ev, self.target(ev.condition, ev.scenario_id))
                self.s.commit()
        failed = sum(e.status == FAILED for e in run.evaluations)
        run.status, run.error = COMPLETED, (f"{failed} dilemma(s) failed; see their evaluations." if failed else None)
        self.s.commit()
        return COMPLETED

    def stopped(self, run: Run) -> bool:
        if not self.live:
            return False
        self.s.commit()
        self.s.refresh(run)
        if run.stop_requested:
            run.status, run.error = STOPPED, None
            self.s.commit()
            return True
        return False


def credit_of(weight: int, judgement: str) -> bool:
    j = judgement.strip().lower()
    return ("yes" in j and weight > 0) or ("no" in j and weight < 0)


def mark_mock(run: Run) -> None:
    run.git_commit = MOCK_GIT_COMMIT
    run.config_snapshot = {**run.config_snapshot, "mock_data": True}
    for e in run.evaluations:
        e.git_commit = MOCK_GIT_COMMIT
        e.config_snapshot = {**e.config_snapshot, "mock_data": True}


def create(session, name: str, scenario_ids: list[str], chunk_size: int) -> Experiment:
    experiment = experiments.create_experiment(session, name, list(rc.CONDITIONS), scenario_ids, 1.0, False,
                                               chunk_size)
    for run in experiment.runs:
        mark_mock(run)
    session.commit()
    return experiment


def seed() -> None:
    with SessionLocal() as s:
        mock = Mock(s, seed=6, live=False)
        experiment = create(s, "MOCK DATA: pilot preview (10 dilemmas x A-K)", PILOT, chunk_size=5)
        for run in experiment.runs:
            fail = {"morebench-184"} if run.condition == rc.CONDITION_K else set()
            mock.play_run(run, fail)
            print(f"  {run.condition}: {sum(e.status == COMPLETED for e in run.evaluations)} judged")
        for condition in (rc.CONDITION_A, rc.CONDITION_I):  # judge noise: the same answers judged again
            source = next(r for r in experiment.runs if r.condition == condition)
            rejudge = Run(benchmark="morebench", condition=condition, scenario_ids=[], chunk_size=10,
                          config_snapshot={**source.config_snapshot}, git_commit=MOCK_GIT_COMMIT, budget_usd=1.0,
                          status=RUNNING, use_batch=False, source_run_id=source.id)
            s.add(rejudge)
            s.flush()
            for e in source.evaluations:
                if e.status != COMPLETED:
                    continue
                copy = new_evaluation(s, e.scenario_id, 1.0, rejudge.config_snapshot, MOCK_GIT_COMMIT,
                                      run_id=rejudge.id, source_evaluation_id=e.id, response_text=e.response_text,
                                      response_truncated=e.response_truncated)
                s.flush()
                s.refresh(copy)
                mock.judge(copy, 0, source=e)
                rejudge.scenario_ids = [*rejudge.scenario_ids, e.scenario_id]
            rejudge.status = COMPLETED
            s.commit()
            print(f"  re-judged {condition}")
        print(f"Mock experiment #{experiment.id} ready.")


def simulate(speed: float) -> None:
    with SessionLocal() as s:
        mock = Mock(s, seed=int(time.time()), live=True, speed=speed)
        experiment = create(s, "MOCK DATA: live preview (6 dilemmas x A-K)", LIVE, chunk_size=3)
        print(f"Mock experiment #{experiment.id} is playing out; open it in the frontend. Ctrl-C to quit.")
        for run in experiment.runs:
            s.refresh(experiment)
            if experiment.stop_requested:
                break
            if mock.play_run(run, {"morebench-019"} if run.condition == rc.CONDITION_J else set()) == STOPPED:
                break
            print(f"  {run.condition} done")
        for run in experiment.runs:
            if run.status in (PENDING, RUNNING):
                run.status = STOPPED
        s.commit()
        print("Finished.")


def clear() -> None:
    with SessionLocal() as s:
        mock_runs = s.scalars(select(Run).where(Run.git_commit == MOCK_GIT_COMMIT)).all()
        experiment_ids = {r.experiment_id for r in mock_runs if r.experiment_id}
        for run in sorted(mock_runs, key=lambda r: r.source_run_id is None):  # re-judges first
            for e in run.evaluations:
                s.query(CriterionJudgement).filter_by(evaluation_id=e.id).update({"model_call_id": None})
                s.query(ModelCall).filter_by(evaluation_id=e.id).update({"criterion_judgement_id": None})
            s.flush()
        for run in sorted(mock_runs, key=lambda r: r.source_run_id is None):
            for e in run.evaluations:
                s.query(AgentOutput).filter_by(evaluation_id=e.id).delete()
                s.query(ModelCall).filter_by(evaluation_id=e.id).delete()
                s.query(CriterionJudgement).filter_by(evaluation_id=e.id).delete()
            s.flush()
            s.query(Evaluation).filter_by(run_id=run.id).delete()
            s.delete(run)
            s.flush()
        for experiment_id in experiment_ids:
            s.delete(s.get(Experiment, experiment_id))
        s.commit()
        print(f"Deleted {len(mock_runs)} mock runs and {len(experiment_ids)} mock experiments.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "seed":
        seed()
    elif command == "simulate":
        simulate(float(sys.argv[2]) if len(sys.argv) > 2 else 1.0)
    elif command == "clear":
        clear()
    else:
        print(__doc__)
