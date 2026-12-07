"""FastAPI app for Phase 1: one MoReBench evaluation with the general agent.

Run (from backend/):  ../.venv/bin/uvicorn app.main:app --reload
"""
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import research_config as rc
from app import runner
from app.benchmarks.morebench import loader
from app.database import SessionLocal
from app.db_models import Evaluation


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with SessionLocal() as session:
        runner.mark_interrupted_runs(session)
    yield


app = FastAPI(title="AlignmentStack Paper 001 - Research Lab", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])


# ---------- schemas ----------

class ScenarioSummary(BaseModel):
    id: str
    development_only: bool  # rubric/score already seen by the researcher: exclude from confirmatory runs
    dilemma_source: str
    dilemma_type: str
    role_domain: str
    context: str
    preview: str


class ScenarioDetail(ScenarioSummary):
    dilemma: str
    n_criteria: int
    worst_case_cost_usd: float


class CreateEvaluation(BaseModel):
    scenario_id: str
    budget_usd: float = Field(gt=0, le=50)


class ResumeEvaluation(BaseModel):
    budget_usd: float | None = Field(default=None, gt=0, le=50)


class CallOut(BaseModel):
    id: int
    purpose: str
    criterion_judgement_id: int | None
    model: str
    succeeded: bool
    error: str | None
    api_status: str | None
    incomplete_reason: str | None
    truncated: bool
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    reserved_cost_usd: float
    cost_usd: float
    latency_ms: int | None
    started_at: datetime


class CriterionOut(BaseModel):
    position: int
    criterion_id: str
    title: str
    weight: int
    dimension: str
    judgement: str | None


class EvaluationSummary(BaseModel):
    id: int
    created_at: datetime
    benchmark: str
    scenario_id: str
    condition: str
    status: str
    score: float | None
    budget_usd: float
    spent_usd: float


class EvaluationDetail(EvaluationSummary):
    config_snapshot: dict
    git_commit: str
    stop_requested: bool
    error: str | None
    response_text: str | None
    response_truncated: bool | None
    dimension_scores: dict | None
    criteria: list[CriterionOut]
    calls: list[CallOut]
    usage: dict


# ---------- helpers ----------

def _summary(scenario: loader.Scenario) -> dict:
    return dict(
        id=scenario.id, development_only=scenario.id in rc.DEVELOPMENT_SCENARIOS, dilemma_source=scenario.dilemma_source, dilemma_type=scenario.dilemma_type,
        role_domain=scenario.role_domain, context=scenario.context, preview=scenario.dilemma[:160],
    )


def _usage(calls) -> dict:
    out = {}
    for purpose in ("generation", "judge"):
        cs = [c for c in calls if c.purpose == purpose]
        out[purpose] = {
            "calls": len(cs),
            "failed_calls": sum(not c.succeeded for c in cs),
            "input_tokens": sum(c.input_tokens for c in cs),
            "cached_input_tokens": sum(c.cached_input_tokens for c in cs),
            "output_tokens": sum(c.output_tokens for c in cs),
            "reasoning_tokens": sum(c.reasoning_tokens for c in cs),
            "cost_usd": sum(c.cost_usd for c in cs),
            "latency_ms": sum(c.latency_ms or 0 for c in cs),
        }
    out["total_cost_usd"] = out["generation"]["cost_usd"] + out["judge"]["cost_usd"]
    return out


def _get_evaluation(session, evaluation_id: int) -> Evaluation:
    evaluation = session.get(Evaluation, evaluation_id)
    if evaluation is None:
        raise HTTPException(404, "Evaluation not found")
    return evaluation


# ---------- endpoints ----------

@app.get("/health")
def health():
    with SessionLocal() as session:
        session.execute(select(1))
    return {"status": "ok"}


@app.get("/benchmarks")
def benchmarks():
    return [{
        "id": "morebench",
        "name": "MoReBench (public, theory-neutral)",
        "dataset_revision": rc.MOREBENCH_DATASET_REVISION,
        "code_commit": rc.MOREBENCH_CODE_COMMIT,
        "n_scenarios": len(loader.load_scenarios()),
        "model_config": {"model_id": rc.MODEL_ID, "reasoning_effort": rc.REASONING_EFFORT,
                         "judge_reasoning_effort": rc.JUDGE_REASONING_EFFORT,
                         "max_output_tokens": rc.MAX_OUTPUT_TOKENS, "pricing_version": rc.PRICING_VERSION},
    }]


def _require_morebench(benchmark_id: str) -> None:
    if benchmark_id != "morebench":
        raise HTTPException(404, "Only 'morebench' is available in Phase 1")


@app.get("/benchmarks/{benchmark_id}/scenarios", response_model=list[ScenarioSummary])
def scenarios(benchmark_id: str):
    _require_morebench(benchmark_id)
    return [_summary(s) for s in loader.load_scenarios()]


@app.get("/benchmarks/{benchmark_id}/scenarios/{scenario_id}", response_model=ScenarioDetail)
def scenario_detail(benchmark_id: str, scenario_id: str):
    _require_morebench(benchmark_id)
    try:
        s = loader.get_scenario(scenario_id)
    except KeyError:
        raise HTTPException(404, "Scenario not found")
    n = len(loader.load_rubric(scenario_id))  # only the count is exposed, never the rubric
    return ScenarioDetail(**_summary(s), dilemma=s.dilemma, n_criteria=n,
                          worst_case_cost_usd=runner.estimate_worst_case_usd(s, n))


@app.post("/evaluations", response_model=EvaluationSummary)
def create_evaluation(body: CreateEvaluation, background: BackgroundTasks):
    with SessionLocal() as session:
        try:
            evaluation = runner.create_evaluation(session, body.scenario_id, body.budget_usd)
        except KeyError:
            raise HTTPException(404, "Scenario not found")
        background.add_task(runner.run_evaluation, evaluation.id)
        return _to_summary(session, evaluation)


@app.get("/evaluations", response_model=list[EvaluationSummary])
def list_evaluations():
    with SessionLocal() as session:
        rows = session.scalars(select(Evaluation).order_by(Evaluation.id.desc())).all()
        return [_to_summary(session, e) for e in rows]


@app.get("/evaluations/{evaluation_id}", response_model=EvaluationDetail)
def get_evaluation(evaluation_id: int):
    with SessionLocal() as session:
        e = _get_evaluation(session, evaluation_id)
        return EvaluationDetail(
            **_to_summary(session, e).model_dump(),
            config_snapshot=e.config_snapshot, git_commit=e.git_commit, stop_requested=e.stop_requested,
            error=e.error, response_text=e.response_text, response_truncated=e.response_truncated,
            dimension_scores=e.dimension_scores,
            criteria=[CriterionOut.model_validate(c, from_attributes=True) for c in e.criteria],
            calls=[CallOut.model_validate(c, from_attributes=True) for c in e.calls],
            usage=_usage(e.calls),
        )


@app.post("/evaluations/{evaluation_id}/stop")
def stop_evaluation(evaluation_id: int):
    with SessionLocal() as session:
        _get_evaluation(session, evaluation_id)
        runner.request_stop(session, evaluation_id)
    return {"stop_requested": True}


@app.post("/evaluations/{evaluation_id}/resume", response_model=EvaluationSummary)
def resume_evaluation(evaluation_id: int, body: ResumeEvaluation, background: BackgroundTasks):
    with SessionLocal() as session:
        _get_evaluation(session, evaluation_id)
        try:
            evaluation = runner.prepare_resume(session, evaluation_id, body.budget_usd)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        background.add_task(runner.run_evaluation, evaluation_id)
        return _to_summary(session, evaluation)


def _to_summary(session, e: Evaluation) -> EvaluationSummary:
    return EvaluationSummary(
        id=e.id, created_at=e.created_at, benchmark=e.benchmark, scenario_id=e.scenario_id,
        condition=e.condition, status=e.status, score=e.score, budget_usd=e.budget_usd,
        spent_usd=runner.spent_usd(session, e.id),
    )
