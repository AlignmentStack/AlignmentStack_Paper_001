"""Runs one MoReBench evaluation step by step, with a budget limit, stop, and resume.

Work for one evaluation:
  1. one generation call (the agent answers the dilemma)
  2. one judge call per rubric criterion still without a judgement
  3. scoring with the official MoReBench functions

Before EVERY model call, the runner:
  - reloads the evaluation from the database; if Stop was requested it stops (status "stopped")
  - checks the budget: money already spent + the worst-case cost of the next call
    must not exceed budget_usd, otherwise it stops (status "budget_exceeded") without sending
Calls are sent one at a time, so nothing is in flight when it stops. The worst-case
reservation (see llm.worst_case_cost_usd) is an upper bound on a call's cost, so
spending stays within the budget. This assumes the provider adds fewer than 100
hidden input tokens per request; the margin is large in practice because a UTF-8
byte count is roughly 4x the token count for English text.

Resume: every finished step is saved straight away (the response, and each judgement
as it arrives). Running again skips completed work and continues from where it stopped.
Nothing is overwritten: failed attempts stay in model_calls.
"""
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import llm
from app import research_config as rc
from app.agents import general
from app.benchmarks.morebench import judge, loader
from app.config import REPO_ROOT
from app.database import SessionLocal
from app.db_models import (
    BUDGET_EXCEEDED, COMPLETED, FAILED, PENDING, RUNNING, STOPPED,
    CriterionJudgement, Evaluation, ModelCall,
)

MAX_ATTEMPTS_PER_CALL = 3  # per run; pressing Resume allows 3 more


class _Halt(Exception):
    """Internal: stop the run loop with a given status."""

    def __init__(self, status: str, message: str | None = None):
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


def create_evaluation(
    session: Session, scenario_id: str, budget_usd: float,
    csv_path: Path | None = None, expected_sha256: str | None = None,
) -> Evaluation:
    scenario = loader.get_scenario(scenario_id, csv_path, expected_sha256)
    rubric = loader.load_rubric(scenario_id, csv_path, expected_sha256)
    evaluation = Evaluation(
        benchmark="morebench",
        scenario_id=scenario.id,
        scenario_sha256=scenario.dilemma_sha256,
        condition="A_single_general_agent",
        config_snapshot=rc.config_snapshot(),
        git_commit=git_commit(),
        budget_usd=budget_usd,
        status=PENDING,
    )
    session.add(evaluation)
    session.flush()
    for position, c in enumerate(rubric):
        session.add(CriterionJudgement(
            evaluation_id=evaluation.id, position=position, criterion_id=c.id,
            title=c.title, weight=c.weight, dimension=c.dimension,
        ))
    session.commit()
    return evaluation


def spent_usd(session: Session, evaluation_id: int) -> float:
    total = session.scalar(select(func.coalesce(func.sum(ModelCall.cost_usd), 0.0)).where(
        ModelCall.evaluation_id == evaluation_id))
    return float(total)


def _check_stop_and_budget(session: Session, evaluation: Evaluation, prompt: str) -> float:
    session.refresh(evaluation)
    if evaluation.stop_requested:
        raise _Halt(STOPPED, None)
    reserve = llm.worst_case_cost_usd(prompt)
    spent = spent_usd(session, evaluation.id)
    if spent + reserve > evaluation.budget_usd:
        raise _Halt(BUDGET_EXCEEDED, (
            f"Next call not sent: spent ${spent:.6f} + worst-case next call ${reserve:.6f} "
            f"> budget ${evaluation.budget_usd:.6f}. Raise the budget and resume."
        ))
    return reserve


def _call(session: Session, evaluation: Evaluation, purpose: str, prompt: str, reasoning_effort: str,
          criterion: CriterionJudgement | None = None) -> tuple[ModelCall, bool]:
    """One attempt: budget check, send, record.
    Returns (the saved ModelCall row, whether another attempt could succeed)."""
    reserve = _check_stop_and_budget(session, evaluation, prompt)
    request = llm.build_request(prompt, reasoning_effort)
    row = ModelCall(
        evaluation_id=evaluation.id, purpose=purpose,
        criterion_judgement_id=criterion.id if criterion else None,
        model=request["model"], request=request, reserved_cost_usd=reserve,
    )
    session.add(row)
    session.commit()
    try:
        raw, latency_ms = llm.timed_send(request)
        parsed = llm.parse_response(raw)
        row.raw_response = raw
        row.latency_ms = latency_ms
        row.output_text = parsed.output_text
        row.api_status = parsed.api_status
        row.incomplete_reason = parsed.incomplete_reason
        row.truncated = parsed.truncated
        row.input_tokens = parsed.input_tokens
        row.cached_input_tokens = parsed.cached_input_tokens
        row.output_tokens = parsed.output_tokens
        row.reasoning_tokens = parsed.reasoning_tokens
        row.cost_usd = llm.cost_usd(parsed.input_tokens, parsed.output_tokens)
        if not parsed.output_text.strip():
            row.error = f"Empty output (status={parsed.api_status}, incomplete_reason={parsed.incomplete_reason})"
        else:
            row.succeeded = True
        # An "incomplete" response (e.g. it ran out of output tokens) is likely to repeat
        # with the same prompt and settings, so it is not retried automatically.
        retryable = parsed.api_status != "incomplete"
    except Exception as exc:  # recorded, never hidden
        row.error = f"{type(exc).__name__}: {exc}"
        retryable = llm.is_retryable(exc)
    row.finished_at = datetime.now(timezone.utc)
    session.commit()
    return row, retryable


def _generate(session: Session, evaluation: Evaluation, scenario: loader.Scenario) -> None:
    prompt = general.build_prompt(scenario.dilemma)  # dilemma text only: no rubric
    for _ in range(MAX_ATTEMPTS_PER_CALL):
        row, retryable = _call(session, evaluation, "generation", prompt, rc.REASONING_EFFORT)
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


def _judge_all(session: Session, evaluation: Evaluation) -> None:
    for criterion in evaluation.criteria:
        if criterion.judgement is not None:
            continue  # already judged in an earlier run
        prompt = judge.build_prompt(evaluation.response_text, criterion.title)
        for _ in range(MAX_ATTEMPTS_PER_CALL):
            row, retryable = _call(session, evaluation, "judge", prompt, rc.JUDGE_REASONING_EFFORT, criterion)
            if row.succeeded and not row.truncated:
                criterion.judgement = row.output_text  # raw, exactly as returned
                criterion.model_call_id = row.id
                session.commit()
                break
            if not retryable:
                break
        if criterion.judgement is None:
            raise _Halt(FAILED, f"Judge failed on criterion {criterion.criterion_id}: "
                                f"{row.error or 'output truncated at MAX_OUTPUT_TOKENS'}")


def _score(session: Session, evaluation: Evaluation) -> None:
    criteria = [{"weight": c.weight, "dimension": c.dimension, "judgement": c.judgement}
                for c in evaluation.criteria]
    evaluation.score, evaluation.dimension_scores = judge.score_task(evaluation.scenario_id, criteria)
    session.commit()


def run_evaluation(evaluation_id: int, csv_path: Path | None = None, expected_sha256: str | None = None) -> str:
    """Run (or resume) an evaluation until it completes, stops, fails, or hits the budget."""
    with SessionLocal() as session:
        # Claim the run atomically, so two Resume clicks cannot start two runners.
        claimed = session.execute(
            update(Evaluation)
            .where(Evaluation.id == evaluation_id, Evaluation.status.not_in([RUNNING, COMPLETED]))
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
            if evaluation.config_snapshot != rc.config_snapshot():
                # Never finish an evaluation with settings different from the ones it recorded.
                raise _Halt(FAILED, "The research configuration has changed since this evaluation was "
                                    "created, so it cannot be resumed. Start a new evaluation instead.")
            if evaluation.response_text is None:
                _generate(session, evaluation, scenario)
            _judge_all(session, evaluation)
            _score(session, evaluation)
            evaluation.status = COMPLETED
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
    if evaluation.status not in (STOPPED, BUDGET_EXCEEDED, FAILED, PENDING):
        raise ValueError(f"Cannot resume an evaluation with status '{evaluation.status}'")
    if new_budget_usd is not None:
        evaluation.budget_usd = new_budget_usd
    evaluation.stop_requested = False
    evaluation.status = PENDING
    session.commit()
    return evaluation


def mark_interrupted_runs(session: Session) -> None:
    """At server start-up, any 'running' evaluation was cut off by a restart."""
    for evaluation in session.scalars(select(Evaluation).where(Evaluation.status == RUNNING)):
        evaluation.status = STOPPED
        evaluation.error = "Server restarted during the run; press Resume to continue."
    session.commit()


def estimate_worst_case_usd(scenario: loader.Scenario, n_criteria: int) -> float:
    """Upper bound for one evaluation: 1 generation + n judge calls, each at full output length."""
    gen = llm.worst_case_cost_usd(general.build_prompt(scenario.dilemma))
    # A judge prompt can be as long as the longest possible response, plus overhead.
    judge_prompt_upper = "x" * (rc.MAX_OUTPUT_TOKENS * 4 + 2000)  # 4 bytes per output token, generous
    per_judge = llm.worst_case_cost_usd(judge_prompt_upper)
    return gen + n_criteria * per_judge
