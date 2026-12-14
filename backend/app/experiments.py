"""Experiments (Phase 6): one run per condition on exactly the same dilemmas.

- Created together: the dilemmas are chosen once (a list, a random draw with its seed, or all
  500), then one run per condition is created with that list. Every condition is checked as
  allowed before anything is created.
- Batch API: all runs start at once (each waits for its own batches).
  Direct calls: the runs go one after another, so the conditions do not all hit the API at once.
- Stop stops every run; Resume continues every run that is not completed.
- At start-up, an experiment with direct calls whose run was cut off continues where it was.
- Direct calls: a run that FAILS (for example the judge API was down for longer than the retries
  of one call) is resumed automatically after a wait, a few times, before the experiment moves on
  to the next condition. Nothing is lost: a resumed run continues where it was.
- Re-judge runs of an experiment go one after another, never all at once, and only one set at a time.
"""
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import agents, run_runner
from app.database import SessionLocal
from app.db_models import COMPLETED, FAILED, PENDING, RUNNING, STOPPED, Experiment, Run

ACTIVE = (PENDING, RUNNING)
# Waits before a failed run of a direct-call experiment is resumed automatically (seconds).
AUTO_RESUME_WAITS = (5 * 60, 15 * 60, 30 * 60)


def create_experiment(session: Session, name: str, conditions: list[str], scenario_ids: list[str] | None,
                      budget_per_condition_usd: float, use_batch: bool, chunk_size: int,
                      random_count: int | None = None, random_seed: int | None = None,
                      csv_path=None, expected_sha256=None) -> Experiment:
    if not conditions:
        raise ValueError("Choose at least one condition")
    if len(set(conditions)) != len(conditions):
        raise ValueError("A condition is listed twice")
    for condition in conditions:  # refuse before anything is created
        agents.check_condition_allowed(condition)
    if random_count is not None:
        if scenario_ids is not None:
            raise ValueError("Give either a list of dilemmas or a random sample size, not both")
        scenario_ids, random_seed = run_runner.random_sample(random_count, random_seed, csv_path, expected_sha256)
    else:
        random_seed = None
    if scenario_ids is None:
        scenario_ids = run_runner.all_scenario_ids(csv_path, expected_sha256)
    experiment = Experiment(name=name.strip() or "Experiment", scenario_ids=list(scenario_ids),
                            conditions=list(conditions), budget_per_condition_usd=budget_per_condition_usd,
                            use_batch=use_batch, chunk_size=chunk_size, random_seed=random_seed,
                            random_count=random_count, stop_requested=False)
    session.add(experiment)
    session.flush()
    try:
        for condition in conditions:
            run = run_runner.create_run(session, list(scenario_ids), budget_per_condition_usd, chunk_size, csv_path,
                                        expected_sha256, condition=condition, use_batch=use_batch,
                                        experiment_id=experiment.id)
            # the random draw belongs to the experiment; record it on each run as well
            run.random_seed, run.random_count = random_seed, random_count
        session.commit()
    except Exception:
        session.rollback()
        raise
    return experiment


def status(experiment: Experiment) -> str:
    statuses = [r.status for r in experiment.runs]
    if any(s in ACTIVE for s in statuses):
        return "stopping" if experiment.stop_requested else "running"
    if statuses and all(s == COMPLETED for s in statuses):
        return "completed"
    return "stopped"


def request_stop(session: Session, experiment_id: int) -> None:
    """Stop every run. Runs that have not started yet (direct calls) are marked stopped at once."""
    experiment = session.get(Experiment, experiment_id)
    experiment.stop_requested = True
    for run in experiment.runs:
        run.stop_requested = True
        if run.status == PENDING:
            run.status = STOPPED
    session.commit()


def prepare_resume(session: Session, experiment_id: int, budget_per_condition_usd: float | None) -> Experiment:
    experiment = session.get(Experiment, experiment_id)
    if any(r.status == RUNNING for r in experiment.runs):
        raise ValueError("Some runs of this experiment are still running")
    experiment.stop_requested = False
    if budget_per_condition_usd is not None:
        experiment.budget_per_condition_usd = budget_per_condition_usd
    session.commit()
    for run in experiment.runs:
        if run.status != COMPLETED:
            run_runner.prepare_resume(session, run.id, budget_per_condition_usd)
    return experiment


def _stop_requested(experiment_id: int) -> bool:
    with SessionLocal() as session:
        return session.get(Experiment, experiment_id).stop_requested


def _wait(experiment_id: int, seconds: float, sleep) -> bool:
    """Wait, checking Stop every few seconds. False if Stop was pressed."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if _stop_requested(experiment_id):
            return False
        sleep(min(5.0, max(0.0, end - time.monotonic())))
    return not _stop_requested(experiment_id)


def run_sequentially(experiment_id: int, run_loop=run_runner.run_loop, waits=AUTO_RESUME_WAITS,
                     sleep=time.sleep) -> None:
    """Direct calls: run the conditions one after another, until done or stopped. A run that
    fails is resumed automatically after each wait in `waits`; if it still fails, its error stays
    visible and the experiment moves on (Resume tries it again later)."""
    with SessionLocal() as session:
        run_ids = [r.id for r in session.get(Experiment, experiment_id).runs]
    for run_id in run_ids:
        with SessionLocal() as session:
            experiment, run = session.get(Experiment, experiment_id), session.get(Run, run_id)
            if experiment.stop_requested:
                return
            if run.status != PENDING:  # completed, or stopped / failed until the researcher resumes
                continue
        status = run_loop(run_id)
        for seconds in waits:
            if status != FAILED:
                break
            if not _wait(experiment_id, seconds, sleep):
                return
            with SessionLocal() as session:
                run_runner.prepare_resume(session, run_id, None)
            status = run_loop(run_id)


def start_in_background(experiment_id: int, start_run=run_runner.start_in_background) -> None:
    with SessionLocal() as session:
        experiment = session.get(Experiment, experiment_id)
        use_batch, run_ids = experiment.use_batch, [r.id for r in experiment.runs if r.status == PENDING]
    if use_batch:
        for run_id in run_ids:
            start_run(run_id)
    else:
        threading.Thread(target=run_sequentially, args=(experiment_id,), daemon=True,
                         name=f"experiment-{experiment_id}").start()


def resume_interrupted_experiments(start=start_in_background) -> list[int]:
    """At start-up: experiments with direct calls whose run was cut off by the restart continue.
    (Runs with the Batch API are restarted by run_runner.resume_interrupted_runs.)"""
    ids = []
    with SessionLocal() as session:
        for experiment in session.scalars(select(Experiment).where(Experiment.use_batch.is_(False))).all():
            cut_off = [r for r in experiment.runs if r.status == RUNNING and not run_runner.is_mock(r.config_snapshot)]
            if cut_off and not experiment.stop_requested:
                for run in cut_off:
                    run.status = PENDING
                ids.append(experiment.id)
        session.commit()
    for experiment_id in ids:
        start(experiment_id)
    return ids


# ---------- re-judge runs ----------

def active_rejudges(session, experiment_id: int) -> list[Run]:
    """Re-judge runs of this experiment's runs that are waiting or running."""
    source_ids = select(Run.id).where(Run.experiment_id == experiment_id)
    return session.scalars(select(Run).where(Run.source_run_id.in_(source_ids), Run.status.in_(ACTIVE))
                           .order_by(Run.id)).all()


def run_rejudges(run_ids: list[int], run_loop=run_runner.run_loop) -> None:
    """Re-judge runs one after another (each already judges with several calls in flight)."""
    for run_id in run_ids:
        with SessionLocal() as session:
            if session.get(Run, run_id).status != PENDING:
                continue
        run_loop(run_id)


def start_rejudges(run_ids: list[int]) -> None:
    threading.Thread(target=run_rejudges, args=(list(run_ids),), daemon=True, name="rejudges").start()


def resume_interrupted_rejudges(start=start_rejudges) -> list[int]:
    """At start-up: re-judge runs that were running or still waiting continue, one after another."""
    with SessionLocal() as session:
        runs = session.scalars(select(Run).where(Run.source_run_id.is_not(None), Run.status.in_(ACTIVE))
                               .order_by(Run.id)).all()
        runs = [r for r in runs if not run_runner.is_mock(r.config_snapshot) and not r.stop_requested]
        for run in runs:
            run.status = PENDING
        session.commit()
        ids = [r.id for r in runs]
    if ids:
        start(ids)
    return ids
