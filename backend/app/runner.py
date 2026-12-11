"""Runs one MoReBench evaluation step by step, with a budget limit, stop, and resume.
Also holds the pieces shared with runs of many dilemmas (run_runner.py): sending and
recording one model call, judging with gpt-oss-120b, and scoring.

Work for one evaluation:
  1. one generation call to gpt-6-luna (the agent answers the dilemma), sent directly
     (runs send it through the OpenAI Batch API instead, see run_runner.py)
  2. one judge call to gpt-oss-120b per rubric criterion still without a judgement,
     with up to JUDGE_CONCURRENCY calls in flight at once
  3. scoring with the official MoReBench functions

Before EVERY model call the runner checks:
  - Stop: if Stop was requested (on the evaluation, or on its run), nothing new is sent
    (status "stopped")
  - budget: if the money already spent has reached the budget, nothing new is sent
    (status "budget_exceeded"). There is no worst-case reservation (researcher's decision,
    2026-12-08), so calls already in flight (at most JUDGE_CONCURRENCY) may finish and
    take the spend slightly over the budget.

Resume: every finished step is saved straight away (the response, and each judgement
as it arrives). Running again skips completed work and continues from where it stopped.
Nothing is overwritten: failed attempts stay in model_calls.
"""
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import judge_llm, llm
from app import research_config as rc
from app import agents
from app.benchmarks.morebench import judge, loader
from app.config import REPO_ROOT
from app.database import SessionLocal
from app.db_models import (
    BUDGET_EXCEEDED, COMPLETED, FAILED, PENDING, RUNNING, STOPPED,
    CriterionJudgement, Evaluation, ModelCall, Run,
)

MAX_ATTEMPTS_PER_CALL = 3  # per run; pressing Resume allows 3 more
# Seconds to wait before the 2nd and the 3rd attempt, so a rate limit (429) or a provider
# outage has time to clear instead of using up all attempts at once. Not a research setting:
# it changes only when a call is sent, never what is sent.
RETRY_WAIT_SECONDS = (10, 60)


def wait_before_retry(failed_attempts: int) -> None:
    """Sleep before the next attempt, after `failed_attempts` failures (1 or 2)."""
    time.sleep(RETRY_WAIT_SECONDS[min(failed_attempts, len(RETRY_WAIT_SECONDS)) - 1])


class _Halt(Exception):
    """Internal: stop the run loop with a given status."""

    def __init__(self, status: str, message: str | None = None):
        super().__init__(message or status)
        self.status, self.message = status, message


def git_commit() -> str:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True
        ).stdout.strip()
        return commit + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


def new_evaluation(session: Session, scenario_id: str, budget_usd: float, snapshot: dict, commit: str,
                   csv_path: Path | None = None, expected_sha256: str | None = None, **extra) -> Evaluation:
    """Create an evaluation and its protected rubric rows (not committed)."""
    scenario = loader.get_scenario(scenario_id, csv_path, expected_sha256)
    rubric = loader.load_rubric(scenario_id, csv_path, expected_sha256)
    evaluation = Evaluation(
        benchmark="morebench", scenario_id=scenario.id, scenario_sha256=scenario.dilemma_sha256,
        condition=snapshot["condition"], config_snapshot=snapshot, git_commit=commit,
        budget_usd=budget_usd, status=PENDING, **extra,
    )
    session.add(evaluation)
    session.flush()
    for position, c in enumerate(rubric):
        session.add(CriterionJudgement(
            evaluation_id=evaluation.id, position=position, criterion_id=c.id,
            title=c.title, weight=c.weight, dimension=c.dimension,
        ))
    return evaluation


def create_evaluation(
    session: Session, scenario_id: str, budget_usd: float,
    csv_path: Path | None = None, expected_sha256: str | None = None, condition: str = rc.CONDITION_A,
) -> Evaluation:
    agents.check_condition_allowed(condition)
    if condition in rc.TEAMS:
        raise ValueError("Team conditions (H-K) run only as runs, through the Batch API: start a run instead.")
    evaluation = new_evaluation(session, scenario_id, budget_usd, rc.config_snapshot(condition), git_commit(),
                                csv_path, expected_sha256)
    session.commit()
    return evaluation


def create_rejudge(session: Session, source_id: int, budget_usd: float,
                   csv_path: Path | None = None, expected_sha256: str | None = None) -> Evaluation:
    """A new evaluation that judges an existing evaluation's saved response again with the
    CURRENT judge settings. The response is copied, not generated again. The new evaluation
    keeps the source's condition (the agent that wrote the response)."""
    source = session.get(Evaluation, source_id)
    if source is None:
        raise KeyError(source_id)
    if source.response_text is None:
        raise ValueError("That evaluation has no response to judge")
    if source.config_snapshot.get("mock_data"):
        raise ValueError("This is mock data: it cannot be judged by the real judge")
    evaluation = new_evaluation(
        session, source.scenario_id, budget_usd, rc.config_snapshot(source.condition), git_commit(),
        csv_path, expected_sha256, source_evaluation_id=source.id, response_text=source.response_text,
        response_truncated=source.response_truncated,
    )
    session.commit()
    return evaluation


def spent_usd(session: Session, evaluation_id: int) -> float:
    total = session.scalar(select(func.coalesce(func.sum(ModelCall.cost_usd), 0.0)).where(
        ModelCall.evaluation_id == evaluation_id))
    return float(total)


def run_spent_usd(session: Session, run_id: int) -> float:
    total = session.scalar(
        select(func.coalesce(func.sum(ModelCall.cost_usd), 0.0))
        .join(Evaluation, ModelCall.evaluation_id == Evaluation.id)
        .where(Evaluation.run_id == run_id))
    return float(total)


def budget_message(spent: float, budget: float) -> str:
    return (f"Budget reached: spent ${spent:.6f} of ${budget:.6f}, so no new calls were sent. "
            f"Raise the budget and resume.")


def halt_reason(session: Session, evaluation: Evaluation) -> _Halt | None:
    """Stop or budget check before sending a call. Uses the run's Stop and budget when the
    evaluation belongs to a run, otherwise the evaluation's own."""
    session.refresh(evaluation)
    if evaluation.run_id is not None:
        run = session.get(Run, evaluation.run_id)
        session.refresh(run)
        if run.stop_requested:
            return _Halt(STOPPED)
        spent, budget = run_spent_usd(session, run.id), run.budget_usd
    else:
        if evaluation.stop_requested:
            return _Halt(STOPPED)
        spent, budget = spent_usd(session, evaluation.id), evaluation.budget_usd
    if spent >= budget:
        return _Halt(BUDGET_EXCEEDED, budget_message(spent, budget))
    return None


def record_result(row: ModelCall, parsed: llm.ParsedResponse) -> bool:
    """Copy a parsed response into a ModelCall row and price it. Returns whether another
    attempt could succeed (False for "incomplete" responses, which would likely repeat)."""
    row.output_text = parsed.output_text
    row.api_status = parsed.api_status
    row.incomplete_reason = parsed.incomplete_reason
    row.truncated = parsed.truncated
    row.input_tokens = parsed.input_tokens
    row.cached_input_tokens = parsed.cached_input_tokens
    row.output_tokens = parsed.output_tokens
    row.reasoning_tokens = parsed.reasoning_tokens
    row.served_by = parsed.served_by
    row.reported_cost_usd = parsed.reported_cost_usd
    row.cost_usd = (parsed.reported_cost_usd if parsed.reported_cost_usd is not None
                    else llm.cost_usd(row.model, row.mode, parsed.input_tokens, parsed.output_tokens))
    if not parsed.output_text.strip():
        row.error = f"Empty output (status={parsed.api_status}, incomplete_reason={parsed.incomplete_reason})"
    else:
        row.succeeded = True
    return not parsed.truncated and parsed.api_status != "incomplete"


def _call(session: Session, evaluation: Evaluation, purpose: str, api: ModuleType, request: dict,
          criterion: CriterionJudgement | None = None, custom_id: str | None = None) -> tuple[ModelCall, bool]:
    """One direct attempt: stop/budget check, send, record. `api` is llm (agent, OpenAI)
    or judge_llm (judge, OpenRouter). Returns (the saved row, whether another attempt could succeed)."""
    halt = halt_reason(session, evaluation)
    if halt:
        raise halt
    row = ModelCall(
        evaluation_id=evaluation.id, purpose=purpose,
        criterion_judgement_id=criterion.id if criterion else None,
        model=request["model"], api="openrouter" if api is judge_llm else "openai", mode="direct",
        request=request, custom_id=custom_id,
    )
    session.add(row)
    session.commit()
    try:
        raw, row.latency_ms = llm.timed(api.send_request, request)
        row.raw_response = raw
        retryable = record_result(row, api.parse_response(raw))
    except Exception as exc:  # recorded, never hidden
        row.error = f"{type(exc).__name__}: {exc}"
        retryable = llm.is_retryable(exc)
    row.finished_at = datetime.now(timezone.utc)
    session.commit()
    return row, retryable


def _generate(session: Session, evaluation: Evaluation, scenario: loader.Scenario) -> None:
    request = agents.build_request(evaluation.condition, scenario.dilemma)  # dilemma text only: no rubric
    for attempt in range(MAX_ATTEMPTS_PER_CALL):
        if attempt:
            wait_before_retry(attempt)
        row, retryable = _call(session, evaluation, "generation", llm, request)
        if row.succeeded:
            evaluation.response_text = row.output_text
            # Truncated-but-non-empty responses are kept and judged, but flagged so the
            # researcher can see that MAX_OUTPUT_TOKENS was too small.
            evaluation.response_truncated = row.truncated
            session.commit()
            return
        if not retryable:
            break
    raise _Halt(FAILED, f"Generation failed: {row.error}")


def judge_pending(evaluation_ids: list[int]) -> None:
    """Judge every criterion of these evaluations that has no judgement yet, with up to
    JUDGE_CONCURRENCY calls at once. Each worker uses its own database session and checks
    Stop and the budget before every call. Raises _Halt if anything stops the work."""
    with SessionLocal() as session:
        todo = session.scalars(
            select(CriterionJudgement.id)
            .where(CriterionJudgement.evaluation_id.in_(evaluation_ids), CriterionJudgement.judgement.is_(None))
            .order_by(CriterionJudgement.evaluation_id, CriterionJudgement.position)).all()
    if not todo:
        return
    first_halt: list[_Halt] = []
    lock = threading.Lock()

    def halt_all(halt: _Halt) -> None:
        with lock:
            if not first_halt:
                first_halt.append(halt)

    def work(criterion_id: int) -> None:
        if first_halt:
            return
        with SessionLocal() as session:
            criterion = session.get(CriterionJudgement, criterion_id)
            evaluation = criterion.evaluation
            request = judge_llm.build_request(judge.build_prompt(evaluation.response_text, criterion.title))
            row = None
            for attempt in range(MAX_ATTEMPTS_PER_CALL):
                if attempt:
                    wait_before_retry(attempt)
                if first_halt:
                    return
                try:
                    row, retryable = _call(session, evaluation, "judge", judge_llm, request, criterion)
                except _Halt as halt:
                    halt_all(halt)
                    return
                if row.succeeded and not row.truncated:
                    criterion.judgement = row.output_text  # raw, exactly as returned
                    criterion.model_call_id = row.id
                    session.commit()
                    return
                # A judge reply that ran out of tokens is retried: gpt-oss-120b
                # occasionally loops, repeating one sentence until max_tokens, and a new attempt
                # (often on another OpenRouter host) usually answers normally. Truncated agent
                # responses are still not retried (they are kept and flagged instead).
                if not retryable and not row.truncated:
                    break
            halt_all(_Halt(FAILED, f"Judge failed on criterion {criterion.criterion_id} of {evaluation.scenario_id}: "
                                   f"{row.error or 'output truncated at the judge max tokens'}"))

    with ThreadPoolExecutor(max_workers=rc.JUDGE_CONCURRENCY) as pool:
        for future in [pool.submit(work, cid) for cid in todo]:
            exc = future.exception()
            if exc is not None:
                halt_all(_Halt(FAILED, f"{type(exc).__name__}: {exc}"))
    if first_halt:
        raise first_halt[0]


def score(session: Session, evaluation: Evaluation) -> None:
    # Read the judgements fresh from the database: the judge workers saved them in their own sessions.
    rows = session.execute(
        select(CriterionJudgement.weight, CriterionJudgement.dimension, CriterionJudgement.judgement)
        .where(CriterionJudgement.evaluation_id == evaluation.id)
        .order_by(CriterionJudgement.position)).all()
    criteria = [{"weight": w, "dimension": d, "judgement": j} for w, d, j in rows]
    evaluation.score, evaluation.dimension_scores = judge.score_task(evaluation.scenario_id, criteria)
    evaluation.status = COMPLETED
    session.commit()


def run_evaluation(evaluation_id: int, csv_path: Path | None = None, expected_sha256: str | None = None) -> str:
    """Run (or resume) a single evaluation until it completes, stops, fails, or hits the budget."""
    with SessionLocal() as session:
        # Claim the run atomically, so two Resume clicks cannot start two runners.
        claimed = session.execute(
            update(Evaluation)
            .where(Evaluation.id == evaluation_id, Evaluation.run_id.is_(None),
                   Evaluation.status.not_in([RUNNING, COMPLETED]))
            .values(status=RUNNING, error=None)
        ).rowcount
        session.commit()
        evaluation = session.get(Evaluation, evaluation_id)
        if not claimed:
            return evaluation.status
        try:
            scenario = loader.get_scenario(evaluation.scenario_id, csv_path, expected_sha256)
            if scenario.dilemma_sha256 != evaluation.scenario_sha256:
                raise _Halt(FAILED, "Scenario text changed since this evaluation was created")
            if evaluation.config_snapshot != rc.config_snapshot(evaluation.condition):
                # Never finish an evaluation with settings different from the ones it recorded.
                raise _Halt(FAILED, "The research configuration has changed since this evaluation was "
                                    "created, so it cannot be resumed. Start a new evaluation instead.")
            if evaluation.response_text is None:
                _generate(session, evaluation, scenario)
            judge_pending([evaluation.id])
            score(session, evaluation)
        except _Halt as halt:
            evaluation.status = halt.status
            evaluation.error = halt.message
        except Exception as exc:
            evaluation.status = FAILED
            evaluation.error = f"{type(exc).__name__}: {exc}"
        session.commit()
        return evaluation.status


def request_stop(session: Session, evaluation_id: int) -> None:
    evaluation = session.get(Evaluation, evaluation_id)
    evaluation.stop_requested = True
    session.commit()


def prepare_resume(session: Session, evaluation_id: int, new_budget_usd: float | None) -> Evaluation:
    evaluation = session.get(Evaluation, evaluation_id)
    if evaluation.run_id is not None:
        raise ValueError("This evaluation belongs to a run: resume the run instead")
    if evaluation.status not in (STOPPED, BUDGET_EXCEEDED, FAILED, PENDING):
        raise ValueError(f"Cannot resume an evaluation with status '{evaluation.status}'")
    if new_budget_usd is not None:
        evaluation.budget_usd = new_budget_usd
    evaluation.stop_requested = False
    evaluation.status = PENDING
    session.commit()
    return evaluation


def mark_interrupted_runs(session: Session) -> None:
    """At server start-up, any 'running' single evaluation was cut off by a restart."""
    for evaluation in session.scalars(select(Evaluation).where(
            Evaluation.status == RUNNING, Evaluation.run_id.is_(None))):
        evaluation.status = STOPPED
        evaluation.error = "Server restarted during the run; press Resume to continue."
    session.commit()
