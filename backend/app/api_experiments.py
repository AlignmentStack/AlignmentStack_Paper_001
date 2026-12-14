"""API for experiments (Phase 6): create, follow live, stop / resume, results, one dilemma across
all conditions, judge noise (re-judge runs), cost estimates and CSV exports."""
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import analysis, experiments, run_runner
from app import research_config as rc
from app.database import SessionLocal
from app.db_models import Experiment, Run

router = APIRouter()


class CreateExperiment(BaseModel):
    name: str = ""
    conditions: list[str] = Field(default_factory=lambda: list(rc.CONDITIONS))
    scenario_ids: list[str] | None = None  # None (and no random_count) = all 500 dilemmas
    random_count: int | None = Field(default=None, ge=1)
    budget_per_condition_usd: float = Field(gt=0, le=50)
    use_batch: bool = False
    chunk_size: int = Field(default=10, ge=1, le=500)


class ResumeExperiment(BaseModel):
    budget_per_condition_usd: float | None = Field(default=None, gt=0, le=50)


class RejudgeRequest(BaseModel):
    conditions: list[str]
    budget_per_condition_usd: float = Field(gt=0, le=50)


class ExperimentRunOut(BaseModel):
    id: int
    condition: str
    status: str
    error: str | None
    budget_usd: float


class ExperimentOut(BaseModel):
    id: int
    created_at: datetime
    name: str
    status: str
    mock_data: bool
    conditions: list[str]
    scenario_ids: list[str]
    n_dilemmas: int
    budget_per_condition_usd: float
    use_batch: bool
    chunk_size: int
    random_seed: int | None
    random_count: int | None
    stop_requested: bool
    runs: list[ExperimentRunOut]


def start_experiment(experiment_id: int) -> None:
    """Indirection so tests can run an experiment synchronously."""
    experiments.start_in_background(experiment_id)


def start_rejudges(run_ids: list[int]) -> None:
    """Indirection so tests can run re-judge runs synchronously. They run one after another."""
    experiments.start_rejudges(run_ids)


def _get(session, experiment_id: int) -> Experiment:
    experiment = session.get(Experiment, experiment_id)
    if experiment is None:
        raise HTTPException(404, "Experiment not found")
    return experiment


def _out(experiment: Experiment) -> ExperimentOut:
    return ExperimentOut(
        id=experiment.id, created_at=experiment.created_at, name=experiment.name,
        status=experiments.status(experiment), mock_data=analysis.is_mock(experiment),
        conditions=experiment.conditions, scenario_ids=experiment.scenario_ids,
        n_dilemmas=len(experiment.scenario_ids), budget_per_condition_usd=experiment.budget_per_condition_usd,
        use_batch=experiment.use_batch, chunk_size=experiment.chunk_size, random_seed=experiment.random_seed,
        random_count=experiment.random_count, stop_requested=experiment.stop_requested,
        runs=[ExperimentRunOut(id=r.id, condition=r.condition, status=r.status, error=r.error,
                               budget_usd=r.budget_usd) for r in experiment.runs])


@router.get("/experiments/estimate")
def estimate(n_dilemmas: int, use_batch: bool = False, conditions: str | None = None):
    chosen = conditions.split(",") if conditions else list(rc.CONDITIONS)
    unknown = [c for c in chosen if c not in rc.CONDITIONS]
    if unknown:
        raise HTTPException(422, f"Unknown condition(s): {', '.join(unknown)}")
    with SessionLocal() as session:
        return analysis.estimate(session, chosen, n_dilemmas, use_batch)


@router.post("/experiments", response_model=ExperimentOut)
def create(body: CreateExperiment):
    with SessionLocal() as session:
        try:
            experiment = experiments.create_experiment(
                session, body.name, body.conditions, body.scenario_ids, body.budget_per_condition_usd,
                body.use_batch, body.chunk_size, random_count=body.random_count)
        except KeyError as exc:
            raise HTTPException(404, f"Scenario not found: {exc}")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        experiment_id = experiment.id
    start_experiment(experiment_id)
    with SessionLocal() as session:
        return _out(_get(session, experiment_id))


@router.get("/experiments", response_model=list[ExperimentOut])
def list_experiments():
    with SessionLocal() as session:
        return [_out(e) for e in session.scalars(select(Experiment).order_by(Experiment.id.desc())).all()]


@router.get("/experiments/{experiment_id}", response_model=ExperimentOut)
def get_experiment(experiment_id: int):
    with SessionLocal() as session:
        return _out(_get(session, experiment_id))


@router.post("/experiments/{experiment_id}/stop")
def stop(experiment_id: int):
    with SessionLocal() as session:
        _get(session, experiment_id)
        experiments.request_stop(session, experiment_id)
    return {"stop_requested": True}


@router.post("/experiments/{experiment_id}/resume", response_model=ExperimentOut)
def resume(experiment_id: int, body: ResumeExperiment):
    with SessionLocal() as session:
        experiment = _get(session, experiment_id)
        if analysis.is_mock(experiment):
            raise HTTPException(409, "This is mock data: it never makes API calls")
        try:
            experiments.prepare_resume(session, experiment_id, body.budget_per_condition_usd)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    start_experiment(experiment_id)
    with SessionLocal() as session:
        return _out(_get(session, experiment_id))


@router.get("/experiments/{experiment_id}/live")
def live(experiment_id: int):
    with SessionLocal() as session:
        return analysis.live(session, _get(session, experiment_id))


@router.get("/experiments/{experiment_id}/results")
def results(experiment_id: int):
    with SessionLocal() as session:
        return analysis.results(session, _get(session, experiment_id))


@router.get("/experiments/{experiment_id}/dilemmas/{scenario_id}")
def dilemma(experiment_id: int, scenario_id: str):
    with SessionLocal() as session:
        try:
            return analysis.dilemma(session, _get(session, experiment_id), scenario_id)
        except KeyError:
            raise HTTPException(404, "That dilemma is not part of this experiment")


@router.get("/experiments/{experiment_id}/judge-noise")
def judge_noise(experiment_id: int):
    with SessionLocal() as session:
        return analysis.judge_noise(session, _get(session, experiment_id))


@router.post("/experiments/{experiment_id}/rejudge")
def rejudge(experiment_id: int, body: RejudgeRequest):
    """Judge the saved answers of some conditions again (one re-judge run per condition)."""
    with SessionLocal() as session:
        experiment = _get(session, experiment_id)
        runs = {r.condition: r for r in experiment.runs}
        missing = [c for c in body.conditions if c not in runs]
        if missing:
            raise HTTPException(422, f"Not in this experiment: {', '.join(missing)}")
        if not body.conditions or len(set(body.conditions)) != len(body.conditions):
            raise HTTPException(422, "Choose each condition at most once, and at least one")
        if experiments.active_rejudges(session, experiment_id):
            raise HTTPException(409, "A re-judge of this experiment is still waiting or running: "
                                     "wait until it finishes (or stop it) before starting another")
        if experiments.status(experiment) in ("running", "stopping"):
            raise HTTPException(409, "The experiment is still running: re-judge after it finishes")
        created = []
        try:
            for condition in body.conditions:
                created.append(run_runner.create_rejudge_run(session, runs[condition].id,
                                                             body.budget_per_condition_usd).id)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    start_rejudges(created)
    return {"run_ids": created}


@router.get("/experiments/{experiment_id}/export/{kind}.csv", response_class=PlainTextResponse)
def export(experiment_id: int, kind: str):
    with SessionLocal() as session:
        experiment = _get(session, experiment_id)
        if kind == "evaluations":
            text = analysis.evaluations_csv(session, experiment)
        elif kind == "criteria":
            text = analysis.criteria_csv(session, experiment)
        else:
            raise HTTPException(404, "Export 'evaluations' or 'criteria'")
    return PlainTextResponse(text, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="experiment-{experiment_id}-{kind}.csv"'})
