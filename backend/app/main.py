"""FastAPI app: single MoReBench evaluations (Phase 1), runs of many dilemmas through the
OpenAI Batch API, and re-judging saved responses (Phase 2).

Run (from backend/):  ../.venv/bin/uvicorn app.main:app --reload
"""
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app import research_config as rc
from app import agents, api_experiments, experiments, run_runner, runner
from app.benchmarks.morebench import loader
from app.database import SessionLocal
from app.db_models import COMPLETED, FAILED, CriterionJudgement, Evaluation, ModelCall, Run


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with SessionLocal() as session:
        runner.mark_interrupted_runs(session)
    # Runs that were running when the server stopped: start them again. They reconnect to
    # their OpenAI batches (which keep running on OpenAI's side) and continue.
    run_runner.resume_interrupted_runs(start=lambda run_id: start_run(run_id))
    # Experiments with direct calls run their conditions one after another: continue those too.
    experiments.resume_interrupted_experiments(start=lambda eid: api_experiments.start_experiment(eid))
    # Re-judge runs that were waiting or running continue, one after another.
    experiments.resume_interrupted_rejudges(start=lambda ids: api_experiments.start_rejudges(ids))
    yield


app = FastAPI(title="AlignmentStack Paper 001 - Research Lab", lifespan=lifespan)
app.include_router(api_experiments.router)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])


# ---------- schemas ----------

class ScenarioSummary(BaseModel):
    id: str
    dilemma_source: str
    dilemma_type: str
    role_domain: str
    context: str
    preview: str


class ScenarioDetail(ScenarioSummary):
    dilemma: str
    n_criteria: int


class CreateEvaluation(BaseModel):
    scenario_id: str
    budget_usd: float = Field(gt=0, le=50)
    condition: str = rc.CONDITION_A


class ResumeEvaluation(BaseModel):
    budget_usd: float | None = Field(default=None, gt=0, le=50)


class RejudgeEvaluation(BaseModel):
    budget_usd: float = Field(gt=0, le=50)


class CreateRun(BaseModel):
    scenario_ids: list[str] | None = None  # None = all 500 dilemmas
    budget_usd: float = Field(gt=0, le=50)
    chunk_size: int = Field(default=50, ge=1, le=500)
    condition: str = rc.CONDITION_A
    random_count: int | None = Field(default=None, ge=1)  # draw this many dilemmas at random from all 500
    use_batch: bool = True  # False: send generation directly (standard price, no waiting)


class CallOut(BaseModel):
    id: int
    purpose: str
    criterion_judgement_id: int | None
    model: str
    api: str
    mode: str
    batch_id: int | None
    served_by: str | None
    succeeded: bool
    error: str | None
    api_status: str | None
    incomplete_reason: str | None
    truncated: bool
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    reserved_cost_usd: float | None
    reported_cost_usd: float | None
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
    clean: bool | None  # True if the judge replied exactly "yes" or "no" (ignoring case and spaces)


def is_clean(judgement: str | None) -> bool | None:
    """The official scorer only checks whether "yes"/"no" appears ANYWHERE in the reply.
    Flag replies that are not exactly yes/no so the researcher can check them."""
    return None if judgement is None else judgement.strip().lower() in ("yes", "no")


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
    run_id: int | None
    source_evaluation_id: int | None
    judge_model_id: str | None


class AgentOutputOut(BaseModel):
    step: str
    seat: int
    agent_id: str
    model_call_id: int
    text: str
    revised_text: str | None
    revised_heading_found: bool | None
    truncated: bool


class EvaluationDetail(EvaluationSummary):
    config_snapshot: dict
    git_commit: str
    stop_requested: bool
    error: str | None
    response_text: str | None
    response_truncated: bool | None
    dimension_scores: dict | None
    criteria: list[CriterionOut]
    unclean_judgements: int
    calls: list[CallOut]
    usage: dict
    agent_outputs: list[AgentOutputOut]  # team conditions (H-K): every intermediate answer


class BatchOut(BaseModel):
    id: int
    purpose: str
    status: str
    openai_batch_id: str | None
    openai_status: str | None
    evaluation_ids: list[int]
    request_counts: dict | None
    created_at: datetime
    submitted_at: datetime | None
    finished_at: datetime | None
    error: str | None


class RunSummary(BaseModel):
    id: int
    created_at: datetime
    condition: str
    status: str
    n_dilemmas: int
    n_completed: int
    budget_usd: float
    spent_usd: float
    random_seed: int | None  # set when the dilemmas were drawn at random
    random_count: int | None
    use_batch: bool
    experiment_id: int | None
    source_run_id: int | None  # set for a re-judge run


class RunDetail(RunSummary):
    config_snapshot: dict
    git_commit: str
    chunk_size: int
    stop_requested: bool
    error: str | None
    n_generated: int
    n_failed: int
    n_judged: int
    batches: list[BatchOut]
    evaluations: list[EvaluationSummary]


# ---------- helpers ----------

def _summary(scenario: loader.Scenario) -> dict:
    return dict(
        id=scenario.id, dilemma_source=scenario.dilemma_source, dilemma_type=scenario.dilemma_type,
        role_domain=scenario.role_domain, context=scenario.context, preview=scenario.dilemma[:160],
    )


def _usage(calls) -> dict:
    out = {}
    for purpose in USAGE_PURPOSES:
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
    # Answer cost (all generation steps) is kept apart from grading cost, as the research spec asks.
    out["answer_cost_usd"] = sum(out[p]["cost_usd"] for p in USAGE_PURPOSES if p != "judge")
    out["total_cost_usd"] = out["answer_cost_usd"] + out["judge"]["cost_usd"]
    return out


USAGE_PURPOSES = ("generation", "assessment", "deliberation", "aggregation", "judge")


def start_run(run_id: int) -> None:
    """Indirection so tests can run a run synchronously."""
    run_runner.start_in_background(run_id)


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
        "model_config": {"model_id": rc.AGENT_MODEL_ID, "reasoning_effort": rc.REASONING_EFFORT,
                         "max_output_tokens": rc.MAX_OUTPUT_TOKENS,
                         "judge_model_id": rc.JUDGE_MODEL_ID, "judge_api": rc.JUDGE_API,
                         "judge_temperature": rc.JUDGE_TEMPERATURE,
                         "judge_reasoning_effort": rc.JUDGE_REASONING_EFFORT,
                         "judge_max_output_tokens": rc.JUDGE_MAX_OUTPUT_TOKENS,
                         "judge_concurrency": rc.JUDGE_CONCURRENCY,
                         "pricing_version": rc.PRICING_VERSION},
        "conditions": [_condition_info(condition) for condition in rc.CONDITIONS],
    }]


def _condition_info(condition: str) -> dict:
    """What a condition sends: its steps and every prompt (for the researcher to inspect)."""
    try:
        agents.check_condition_allowed(condition)
        blocked = None
    except ValueError as exc:
        blocked = str(exc)
    if condition not in rc.TEAMS:
        prompt = rc.system_prompt(condition)
        prompts = [{"label": "System prompt", "version": rc.agent_prompt_version(condition), "text": prompt}] if prompt else []
        return {"id": condition, "team": False, "allowed": blocked is None, "blocked_reason": blocked,
                "steps": [["generation", 1]], "calls_per_dilemma": 1, "prompts": prompts}
    prompts = []
    for seat, agent_condition in enumerate(rc.TEAMS[condition], 1):
        text = rc.system_prompt(agent_condition)
        prompts.append({"label": f"Seat {seat}: {rc.agent_id(agent_condition)}",
                        "version": rc.agent_prompt_version(agent_condition),
                        "text": text or "(no system prompt: the general agent, as in condition A)"})
    steps = rc.PIPELINES[condition]
    if any(step == "deliberation" for step, _ in steps):
        prompts.append({"label": "Deliberation instruction (added to each seat's user message)",
                        "version": rc.DELIBERATION_PROMPT_VERSION, "text": rc.DELIBERATION_INSTRUCTION})
    prompts.append({"label": "Aggregator system prompt", "version": rc.AGGREGATION_PROMPT_VERSION,
                    "text": rc.AGGREGATOR_SYSTEM_PROMPT})
    return {"id": condition, "team": True, "allowed": blocked is None, "blocked_reason": blocked,
            "steps": [list(step) for step in steps], "calls_per_dilemma": sum(n for _, n in steps), "prompts": prompts}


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
    return ScenarioDetail(**_summary(s), dilemma=s.dilemma, n_criteria=n)


@app.post("/evaluations", response_model=EvaluationSummary)
def create_evaluation(body: CreateEvaluation, background: BackgroundTasks):
    with SessionLocal() as session:
        try:
            evaluation = runner.create_evaluation(session, body.scenario_id, body.budget_usd,
                                                  condition=body.condition)
        except KeyError:
            raise HTTPException(404, "Scenario not found")
        except ValueError as exc:  # unknown condition, or ethicist prompts not approved yet
            raise HTTPException(422, str(exc))
        background.add_task(runner.run_evaluation, evaluation.id)
        return _to_summary(session, evaluation)


@app.get("/evaluations", response_model=list[EvaluationSummary])
def list_evaluations(include_run_evaluations: bool = False):
    """Single evaluations and re-judges. Evaluations inside runs are listed on their run."""
    with SessionLocal() as session:
        query = select(Evaluation).order_by(Evaluation.id.desc())
        if not include_run_evaluations:
            query = query.where(Evaluation.run_id.is_(None))
        rows = session.scalars(query).all()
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
            criteria=[CriterionOut(position=c.position, criterion_id=c.criterion_id, title=c.title,
                                   weight=c.weight, dimension=c.dimension, judgement=c.judgement,
                                   clean=is_clean(c.judgement)) for c in e.criteria],
            unclean_judgements=sum(is_clean(c.judgement) is False for c in e.criteria),
            calls=[CallOut.model_validate(c, from_attributes=True) for c in e.calls],
            usage=_usage(e.calls),
            agent_outputs=[AgentOutputOut.model_validate(o, from_attributes=True) for o in e.agent_outputs],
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


@app.post("/evaluations/{evaluation_id}/rejudge", response_model=EvaluationSummary)
def rejudge_evaluation(evaluation_id: int, body: RejudgeEvaluation, background: BackgroundTasks):
    """Judge a saved response again with the CURRENT judge (no new generation)."""
    with SessionLocal() as session:
        _get_evaluation(session, evaluation_id)
        try:
            evaluation = runner.create_rejudge(session, evaluation_id, body.budget_usd)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        background.add_task(runner.run_evaluation, evaluation.id)
        return _to_summary(session, evaluation)


def _to_summary(session, e: Evaluation, spent: float | None = None) -> EvaluationSummary:
    return EvaluationSummary(
        id=e.id, created_at=e.created_at, benchmark=e.benchmark, scenario_id=e.scenario_id,
        condition=e.condition, status=e.status, score=e.score, budget_usd=e.budget_usd,
        spent_usd=runner.spent_usd(session, e.id) if spent is None else float(spent), run_id=e.run_id,
        source_evaluation_id=e.source_evaluation_id, judge_model_id=e.config_snapshot.get("judge_model_id"),
    )


# ---------- runs (Phase 2) ----------

def _get_run(session, run_id: int) -> Run:
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def _run_summary(session, run: Run) -> RunSummary:
    return RunSummary(
        id=run.id, created_at=run.created_at, condition=run.condition, status=run.status,
        n_dilemmas=len(run.scenario_ids),
        n_completed=sum(e.status == COMPLETED for e in run.evaluations),
        budget_usd=run.budget_usd, spent_usd=runner.run_spent_usd(session, run.id),
        random_seed=run.random_seed, random_count=run.random_count, use_batch=run.use_batch,
        experiment_id=run.experiment_id, source_run_id=run.source_run_id,
    )


@app.post("/runs", response_model=RunSummary)
def create_run(body: CreateRun):
    with SessionLocal() as session:
        try:
            run = run_runner.create_run(session, body.scenario_ids, body.budget_usd, body.chunk_size,
                                        condition=body.condition,
                                        random_count=body.random_count, use_batch=body.use_batch)
        except KeyError as exc:
            raise HTTPException(404, f"Scenario not found: {exc}")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        run_id = run.id
    start_run(run_id)
    with SessionLocal() as session:
        return _run_summary(session, _get_run(session, run_id))


@app.get("/runs", response_model=list[RunSummary])
def list_runs():
    with SessionLocal() as session:
        return [_run_summary(session, r) for r in session.scalars(select(Run).order_by(Run.id.desc())).all()]


@app.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: int):
    with SessionLocal() as session:
        run = _get_run(session, run_id)
        evaluations = run.evaluations
        n_judged = session.scalar(select(func.count(Evaluation.id)).where(
            Evaluation.run_id == run.id, Evaluation.response_text.is_not(None),
            ~Evaluation.criteria.any(CriterionJudgement.judgement.is_(None))))
        spent = dict(session.execute(
            select(ModelCall.evaluation_id, func.sum(ModelCall.cost_usd))
            .join(Evaluation, ModelCall.evaluation_id == Evaluation.id)
            .where(Evaluation.run_id == run.id).group_by(ModelCall.evaluation_id)).all())
        return RunDetail(
            **_run_summary(session, run).model_dump(),
            config_snapshot=run.config_snapshot, git_commit=run.git_commit, chunk_size=run.chunk_size,
            stop_requested=run.stop_requested, error=run.error,
            n_generated=sum(e.response_text is not None for e in evaluations),
            n_failed=sum(e.status == FAILED for e in evaluations),
            n_judged=n_judged,
            batches=[BatchOut.model_validate(b, from_attributes=True) for b in run.batches],
            evaluations=[_to_summary(session, e, spent.get(e.id, 0.0)) for e in evaluations],
        )


@app.post("/runs/{run_id}/stop")
def stop_run(run_id: int):
    with SessionLocal() as session:
        _get_run(session, run_id)
        run_runner.request_stop(session, run_id)
    return {"stop_requested": True}


@app.post("/runs/{run_id}/resume", response_model=RunSummary)
def resume_run(run_id: int, body: ResumeEvaluation):
    with SessionLocal() as session:
        _get_run(session, run_id)
        try:
            run_runner.prepare_resume(session, run_id, body.budget_usd)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    start_run(run_id)
    with SessionLocal() as session:
        return _run_summary(session, _get_run(session, run_id))
