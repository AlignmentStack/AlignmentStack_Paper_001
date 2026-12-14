"""Runs of many dilemmas: generation through the OpenAI Batch API, then real-time judging.

A run is one condition, a fixed list of dilemmas, one budget and one frozen config
snapshot. Each dilemma is an ordinary evaluation (run_id set). The run works in chunks of
`chunk_size` dilemmas:

  1. submit:  one OpenAI batch with the generation requests for the next chunk (gpt-6-luna).
              Single-agent conditions (A-G) need one request per dilemma. Team conditions (H-K)
              need several steps (research_config.PIPELINES): each step is its own batch, and a
              dilemma's next step is sent once all requests of its current step are saved
  2. wait:    check the batch every RUN_POLL_SECONDS (a batch can take up to 24 hours)
  3. collect: when OpenAI finishes, download the output and error files and save each
              response to its evaluation (one model_calls row per line)
  4. judge:   judge the saved responses in real time with gpt-oss-120b (runner.judge_pending),
              while the next chunk's batch is already running on OpenAI
  5. score:   official MoReBench scoring, per evaluation

Restarts: the batch row is saved BEFORE it is sent to OpenAI, and our own batch ID is
attached to it as metadata. At start-up every run that was running is picked up again
(resume_interrupted_runs): waiting batches are checked again, and a batch whose OpenAI
ID was never saved is found again on OpenAI by that metadata, so nothing is sent or paid
for twice. Results are saved in one transaction together with the batch's "done" status.

Stop / budget: before each batch is submitted and before every judge call, the run's
Stop flag and budget (money spent >= budget) are checked. On a halt, the batch in
progress is cancelled at OpenAI; requests it already finished are billed by OpenAI and
are collected on Resume. Resume sends only missing work.

Without the Batch API (run.use_batch False): the same requests are sent directly, up to
RUN_DIRECT_CONCURRENCY at once, at the standard price, with the Stop / budget check before every
call and the same retries (waiting between attempts). Each chunk is judged before the next one
is sent.

Generation retries: a dilemma whose generation fails goes into a later batch, up to
MAX_ATTEMPTS_PER_CALL failed attempts. Requests that were only cancelled or expired
(never run) do not count as attempts. A non-retryable error (e.g. 400) or an empty
response fails that dilemma only; the rest of the run continues.
"""
import json
import random
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import config, llm
from app import research_config as rc
from app import agents
from app.agents import swarm
from app.benchmarks.morebench import loader
from app.database import SessionLocal
from app.db_models import (
    BATCH_DONE, BATCH_IN_PROGRESS, BATCH_NOT_SUBMITTED, BATCH_SUBMITTING,
    BUDGET_EXCEEDED, COMPLETED, FAILED, PENDING, RUNNING, STOPPED,
    AgentOutput, Batch, Evaluation, ModelCall, Run,
)
from app.runner import (MAX_ATTEMPTS_PER_CALL, RETRY_WAIT_SECONDS, _call, _Halt, budget_message, git_commit,
                        judge_pending, new_evaluation, record_result, run_spent_usd, score, wait_before_retry)

OPENAI_TERMINAL = {"completed", "failed", "expired", "cancelled"}
NOT_ATTEMPTED_CODES = ("batch_cancelled", "batch_expired")  # the request never ran
METADATA_KEY = "alignmentstack_batch_id"
MAX_SUBMIT_FAILURES = 3


# ---------- creating, stopping, resuming ----------

def all_scenario_ids(csv_path: Path | None = None, expected_sha256: str | None = None) -> list[str]:
    """Every dilemma in the pinned dataset (all 500), in dataset order."""
    return [s.id for s in loader.load_scenarios(csv_path, expected_sha256)]


def random_sample(count: int, seed: int | None = None, csv_path: Path | None = None,
                  expected_sha256: str | None = None) -> tuple[list[str], int]:
    """`count` dilemmas drawn at random from all 500 (no repeats), in dataset order, and the seed
    used. The same seed always gives the same dilemmas."""
    every = all_scenario_ids(csv_path, expected_sha256)
    if not 1 <= count <= len(every):
        raise ValueError(f"The random sample size must be between 1 and {len(every)}")
    if seed is None:
        seed = secrets.randbelow(2**31)
    chosen = set(random.Random(seed).sample(every, count))
    return [sid for sid in every if sid in chosen], seed


def create_run(session: Session, scenario_ids: list[str] | None, budget_usd: float, chunk_size: int,
               csv_path: Path | None = None, expected_sha256: str | None = None,
               condition: str = rc.CONDITION_A, random_count: int | None = None,
               random_seed: int | None = None, use_batch: bool = True, experiment_id: int | None = None) -> Run:
    """scenario_ids None = all 500 dilemmas. A run is one condition (A, or an ethicist B-F).
    random_count: draw that many dilemmas at random from all 500 instead; the seed (chosen here
    unless given) is stored with the run so the draw can be reproduced.
    use_batch: send generation through the OpenAI Batch API (half price) or directly (immediate)."""
    agents.check_condition_allowed(condition)
    if random_count is not None:
        if scenario_ids is not None:
            raise ValueError("Give either a list of dilemmas or a random sample size, not both")
        scenario_ids, random_seed = random_sample(random_count, random_seed, csv_path, expected_sha256)
    else:
        random_seed = None
    if scenario_ids is None:
        scenario_ids = all_scenario_ids(csv_path, expected_sha256)
    if not scenario_ids:
        raise ValueError("No dilemmas selected")
    if len(set(scenario_ids)) != len(scenario_ids):
        raise ValueError("A dilemma is listed twice")
    snapshot, commit = rc.config_snapshot(condition), git_commit()
    run = Run(benchmark="morebench", condition=snapshot["condition"], scenario_ids=list(scenario_ids),
              chunk_size=chunk_size, config_snapshot=snapshot, git_commit=commit,
              budget_usd=budget_usd, status=PENDING, random_seed=random_seed, random_count=random_count,
              use_batch=use_batch, experiment_id=experiment_id)
    session.add(run)
    session.flush()
    for sid in scenario_ids:  # raises KeyError for an unknown id (nothing is committed then)
        new_evaluation(session, sid, budget_usd, snapshot, commit, csv_path, expected_sha256, run_id=run.id)
    session.commit()
    return run


def is_mock(snapshot: dict) -> bool:
    """Mock data (scripts/mock_data.py) is marked in its config snapshot. It never makes calls."""
    return bool(snapshot.get("mock_data"))


def create_rejudge_run(session: Session, source_run_id: int, budget_usd: float,
                       csv_path: Path | None = None, expected_sha256: str | None = None) -> Run:
    """A run that judges every saved final answer of another run again, with the CURRENT judge
    settings. No answer is generated again: each answer is copied (source_evaluation_id), so the
    two scores of the same answer show how much the judge alone varies."""
    source = session.get(Run, source_run_id)
    if source is None:
        raise KeyError(source_run_id)
    if is_mock(source.config_snapshot):
        raise ValueError("This is mock data: it cannot be judged by the real judge")
    answered = [e for e in source.evaluations if e.response_text is not None and e.status == COMPLETED]
    if not answered:
        raise ValueError("That run has no judged answers to judge again")
    snapshot, commit = rc.config_snapshot(source.condition), git_commit()
    run = Run(benchmark="morebench", condition=source.condition, scenario_ids=[e.scenario_id for e in answered],
              chunk_size=len(answered), config_snapshot=snapshot, git_commit=commit, budget_usd=budget_usd,
              status=PENDING, use_batch=False, source_run_id=source.id)
    session.add(run)
    session.flush()
    for e in answered:
        new_evaluation(session, e.scenario_id, budget_usd, snapshot, commit, csv_path, expected_sha256, run_id=run.id,
                       source_evaluation_id=e.id, response_text=e.response_text,
                       response_truncated=e.response_truncated)
    session.commit()
    return run


def request_stop(session: Session, run_id: int) -> None:
    run = session.get(Run, run_id)
    run.stop_requested = True
    session.commit()


def prepare_resume(session: Session, run_id: int, new_budget_usd: float | None) -> Run:
    run = session.get(Run, run_id)
    if run.status not in (STOPPED, BUDGET_EXCEEDED, FAILED, PENDING):
        raise ValueError(f"Cannot resume a run with status '{run.status}'")
    if new_budget_usd is not None:
        run.budget_usd = new_budget_usd
    run.stop_requested = False
    run.status = PENDING
    session.commit()
    return run


def start_in_background(run_id: int) -> None:
    """Runs live for hours, so each gets its own daemon thread (not a request background task)."""
    threading.Thread(target=run_loop, args=(run_id,), daemon=True, name=f"run-{run_id}").start()


def resume_interrupted_runs(start=start_in_background) -> list[int]:
    """At server start-up: every run still marked 'running' lost its thread in the restart.
    Start it again; it reconnects to its OpenAI batches and continues. Runs of experiments that
    use direct calls are left to their experiment, which runs its conditions one after another;
    mock data is never started; re-judge runs are left to experiments.resume_interrupted_rejudges."""
    with SessionLocal() as session:
        ids = [r.id for r in session.scalars(select(Run).where(Run.status == RUNNING)).all()
               if not is_mock(r.config_snapshot) and not (r.experiment and not r.experiment.use_batch)
               and r.source_run_id is None]  # re-judge runs: experiments.resume_interrupted_rejudges
        if ids:
            session.execute(update(Run).where(Run.id.in_(ids)).values(status=PENDING))
            session.commit()
    for run_id in ids:
        start(run_id)
    return list(ids)


# ---------- the loop ----------

def run_loop(run_id: int, csv_path: Path | None = None, expected_sha256: str | None = None,
             poll_seconds: float | None = None, max_waits: int | None = None) -> str:
    """Run (or resume) a run until it completes, stops, fails, or reaches the budget.
    max_waits is for tests: return early (status left 'running', as after a crash) after
    that many waits for OpenAI."""
    poll_seconds = config.RUN_POLL_SECONDS if poll_seconds is None else poll_seconds
    with SessionLocal() as session:
        claimed = session.execute(
            update(Run).where(Run.id == run_id, Run.status.not_in([RUNNING, COMPLETED]))
            .values(status=RUNNING, error=None)).rowcount
        session.commit()
        run = session.get(Run, run_id)
        if not claimed:
            return run.status
        waits = 0
        submit_failures = 0
        try:
            if is_mock(run.config_snapshot):
                raise _Halt(FAILED, "This is mock data: it never makes API calls.")
            if run.config_snapshot != rc.config_snapshot(run.condition):
                raise _Halt(FAILED, "The research configuration has changed since this run was created, "
                                    "so it cannot be resumed. Start a new run instead.")
            _check_scenarios(session, run, csv_path, expected_sha256)
            while True:
                _check_halt(session, run)
                _recover_unconfirmed_batches(session, run)
                _collect_finished_batches(session, run)
                if not run.use_batch:
                    # Direct: judge what is ready, then send the next chunk's requests, until done.
                    ready = _ready_to_judge(session, run)
                    if ready:
                        judge_pending(ready)
                        for evaluation_id in ready:
                            score(session, session.get(Evaluation, evaluation_id))
                        continue
                    chunk = _next_chunk(session, run)
                    if chunk:
                        _check_halt(session, run)
                        _send_direct(session, run, chunk, csv_path, expected_sha256)
                        continue
                    run.status = COMPLETED
                    failed = _count(session, run, Evaluation.status == FAILED)
                    run.error = f"{failed} dilemma(s) failed; see their evaluations." if failed else None
                    session.commit()
                    return run.status
                if not _active_batches(session, run):
                    chunk = _next_chunk(session, run)
                    if chunk:
                        _check_halt(session, run)  # Stop / budget right before sending new work
                        if not _submit(session, run, chunk, csv_path, expected_sha256):
                            submit_failures += 1
                            if submit_failures >= MAX_SUBMIT_FAILURES:
                                raise _Halt(FAILED, f"Batch submission failed {submit_failures} times; "
                                                    f"see the batches table. Resume to try again.")
                            _sleep(session, run, RETRY_WAIT_SECONDS[submit_failures - 1])  # Stop still works while waiting
                        else:
                            submit_failures = 0
                        continue
                ready = _ready_to_judge(session, run)
                if ready:
                    judge_pending(ready)
                    for evaluation_id in ready:
                        score(session, session.get(Evaluation, evaluation_id))
                    continue
                if not _active_batches(session, run) and not _next_chunk(session, run):
                    run.status = COMPLETED
                    failed = _count(session, run, Evaluation.status == FAILED)
                    run.error = f"{failed} dilemma(s) failed; see their evaluations." if failed else None
                    session.commit()
                    return run.status
                # Nothing to do until OpenAI finishes the batch: wait, checking Stop every second.
                waits += 1
                if max_waits is not None and waits > max_waits:
                    return run.status  # test hook: behave as if the process died here
                _sleep(session, run, poll_seconds)
        except _Halt as halt:
            session.rollback()
            if halt.status in (STOPPED, BUDGET_EXCEEDED):
                _cancel_active_batches(session, run)
            run.status, run.error = halt.status, halt.message
        except Exception as exc:
            session.rollback()
            run.status, run.error = FAILED, f"{type(exc).__name__}: {exc}"
        session.commit()
        return run.status


def _check_scenarios(session: Session, run: Run, csv_path, expected_sha256) -> None:
    for evaluation in run.evaluations:
        if loader.get_scenario(evaluation.scenario_id, csv_path, expected_sha256).dilemma_sha256 != evaluation.scenario_sha256:
            raise _Halt(FAILED, f"Scenario text of {evaluation.scenario_id} changed since this run was created")


def _check_halt(session: Session, run: Run) -> None:
    session.refresh(run)
    if run.stop_requested:
        raise _Halt(STOPPED)
    spent = run_spent_usd(session, run.id)
    if spent >= run.budget_usd:
        raise _Halt(BUDGET_EXCEEDED, budget_message(spent, run.budget_usd))


def _sleep(session: Session, run: Run, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        session.refresh(run)
        if run.stop_requested:
            return
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(1.0, left))


def _count(session: Session, run: Run, *conditions) -> int:
    return session.scalar(select(func.count(Evaluation.id)).where(Evaluation.run_id == run.id, *conditions))


def _active_batches(session: Session, run: Run) -> list[Batch]:
    return session.scalars(select(Batch).where(
        Batch.run_id == run.id, Batch.status.in_([BATCH_SUBMITTING, BATCH_IN_PROGRESS])).order_by(Batch.id)).all()


def _failed_attempts(session: Session, custom_id: str) -> int:
    """Failed attempts of one request (one dilemma, step and seat). Requests that were only
    cancelled or expired (never run) do not count."""
    calls = session.scalars(select(ModelCall).where(
        ModelCall.custom_id == custom_id, ModelCall.succeeded.is_(False))).all()
    return sum(1 for c in calls if not (c.error or "").startswith(NOT_ATTEMPTED_CODES))


def _texts(session: Session, evaluation_id: int) -> dict[tuple[str, int], str]:
    """The saved answers of a team dilemma: (step, seat) -> text (the revised part for deliberation)."""
    return {(o.step, o.seat): (o.revised_text if o.step == "deliberation" else o.text)
            for o in session.scalars(select(AgentOutput).where(AgentOutput.evaluation_id == evaluation_id)).all()}


def _pending(session: Session, evaluation: Evaluation) -> list[tuple[str, int]]:
    """The requests a dilemma needs next: (step, seat). Single-agent conditions: ("generation", 0)
    until there is a response. Team conditions: the missing seats of the first unfinished step."""
    if evaluation.response_text is not None:
        return []
    if evaluation.condition not in rc.TEAMS:
        return [("generation", 0)]
    done = _texts(session, evaluation.id)
    for step, n in swarm.steps(evaluation.condition):
        missing = [(step, seat) for seat in range(n) if (step, seat) not in done]
        if missing:
            return missing
    return []


def _next_chunk(session: Session, run: Run) -> list[tuple[Evaluation, list[tuple[str, int]]]]:
    """Up to chunk_size dilemmas that need requests and are not in a batch on OpenAI, each with
    the requests it needs next."""
    in_flight = {eid for b in _active_batches(session, run) for eid in b.evaluation_ids}
    candidates = session.scalars(select(Evaluation).where(
        Evaluation.run_id == run.id, Evaluation.response_text.is_(None),
        Evaluation.status.not_in([FAILED, COMPLETED])).order_by(Evaluation.id)).all()
    chunk = []
    for evaluation in candidates:
        if evaluation.id in in_flight:
            continue
        items = _pending(session, evaluation)
        if items:
            chunk.append((evaluation, items))
        if len(chunk) == run.chunk_size:
            break
    return chunk


def _ready_to_judge(session: Session, run: Run) -> list[int]:
    return list(session.scalars(select(Evaluation.id).where(
        Evaluation.run_id == run.id, Evaluation.response_text.is_not(None),
        Evaluation.status.not_in([FAILED, COMPLETED])).order_by(Evaluation.id)).all())


# ---------- batches ----------

def _custom_id(evaluation_id: int, step: str = "generation", seat: int = 0) -> str:
    """Single-agent requests: "evaluation-12". Team requests: "evaluation-12-deliberation-3"."""
    return f"evaluation-{evaluation_id}" if step == "generation" else f"evaluation-{evaluation_id}-{step}-{seat}"


def _parse_custom_id(custom_id: str) -> tuple[int, str, int] | None:
    match = re.fullmatch(r"evaluation-(\d+)(?:-([a-z]+)-(\d+))?", custom_id or "")
    if not match:
        return None
    return int(match[1]), match[2] or "generation", int(match[3] or 0)


def _requests(session: Session, run: Run, chunk: list[tuple[Evaluation, list[tuple[str, int]]]],
              csv_path, expected_sha256) -> list[tuple[Evaluation, str, int, dict]]:
    """The exact request for every pending (dilemma, step, seat) of a chunk. Identical whether it
    is then sent through the Batch API or directly."""
    out = []
    for evaluation, items in chunk:
        dilemma = loader.get_scenario(evaluation.scenario_id, csv_path, expected_sha256).dilemma
        texts = _texts(session, evaluation.id) if run.condition in rc.TEAMS else {}
        for step, seat in items:
            if step == "generation":
                request = agents.build_request(run.condition, dilemma)  # dilemma text only: no rubric
            else:
                request = swarm.build_request(run.condition, step, seat, dilemma, texts)  # no rubric either
            out.append((evaluation, step, seat, request))
    return out


def _send_direct(session: Session, run: Run, chunk: list[tuple[Evaluation, list[tuple[str, int]]]],
                 csv_path, expected_sha256) -> None:
    """Send a chunk's requests directly, RUN_DIRECT_CONCURRENCY at a time. Each worker has its own
    database session, checks Stop and the budget before every call, and retries like single
    evaluations (waiting between attempts). Raises _Halt if Stop or the budget stops the work."""
    work_items = [(e.id, step, seat, request) for e, step, seat, request in
                  _requests(session, run, chunk, csv_path, expected_sha256)]
    first_halt: list[_Halt] = []
    lock = threading.Lock()

    def work(evaluation_id: int, step: str, seat: int, request: dict) -> None:
        custom_id = _custom_id(evaluation_id, step, seat)
        with SessionLocal() as s:
            evaluation = s.get(Evaluation, evaluation_id)
            row = None
            for attempt in range(MAX_ATTEMPTS_PER_CALL - _failed_attempts(s, custom_id)):
                if attempt:
                    wait_before_retry(attempt)
                if first_halt or evaluation.status == FAILED:
                    return
                try:
                    row, retryable = _call(s, evaluation, step, llm, request, custom_id=custom_id)
                except _Halt as halt:
                    with lock:
                        first_halt.append(halt)
                    return
                if row.succeeded:
                    _keep_answer(s, evaluation, step, seat, row)
                    s.commit()
                    return
                if not retryable:
                    break
            s.refresh(evaluation)
            if evaluation.status != FAILED:
                where = "Generation" if step == "generation" else f"The {step} of seat {seat + 1}"
                evaluation.status = FAILED
                evaluation.error = f"{where} failed: {row.error if row else 'no attempts left'}"
                s.commit()

    with ThreadPoolExecutor(max_workers=config.RUN_DIRECT_CONCURRENCY) as pool:
        for future in [pool.submit(work, *item) for item in work_items]:
            exc = future.exception()
            if exc is not None and not first_halt:
                first_halt.append(_Halt(FAILED, f"{type(exc).__name__}: {exc}"))
    session.expire_all()  # the workers saved in their own sessions
    if first_halt:
        raise first_halt[0]


def _submit(session: Session, run: Run, chunk: list[tuple[Evaluation, list[tuple[str, int]]]],
            csv_path, expected_sha256) -> bool:
    """Save the batch, then send it. Returns False if the submission failed."""
    lines, steps = [], []
    for evaluation, step, seat, request in _requests(session, run, chunk, csv_path, expected_sha256):
        lines.append(json.dumps(llm.batch_line(_custom_id(evaluation.id, step, seat), request), ensure_ascii=False))
        if step not in steps:
            steps.append(step)
    batch = Batch(run_id=run.id, purpose=",".join(steps), status=BATCH_SUBMITTING,
                  evaluation_ids=[e.id for e, _ in chunk], input_jsonl="\n".join(lines) + "\n")
    session.add(batch)
    session.commit()  # saved before sending, so a crash mid-submit can be recovered
    try:
        info = llm.submit_batch(batch.input_jsonl, {METADATA_KEY: str(batch.id), "run_id": str(run.id)})
    except Exception as exc:
        batch.error = f"Submit failed: {type(exc).__name__}: {exc}"
        session.commit()
        # The batch may still have been created before the error: look for it on OpenAI.
        _recover_one(session, batch)
        if batch.status == BATCH_NOT_SUBMITTED and not llm.is_retryable(exc):
            raise _Halt(FAILED, batch.error)
        return batch.status != BATCH_NOT_SUBMITTED
    _attach(batch, info)
    session.commit()
    return True


def _attach(batch: Batch, info: dict) -> None:
    batch.openai_batch_id = info["id"]
    batch.input_file_id = info.get("input_file_id")
    batch.openai_status = info.get("status")
    batch.raw_batch = info
    batch.submitted_at = datetime.now(timezone.utc)
    batch.status = BATCH_IN_PROGRESS


def _recover_unconfirmed_batches(session: Session, run: Run) -> None:
    for batch in session.scalars(select(Batch).where(Batch.run_id == run.id, Batch.status == BATCH_SUBMITTING)).all():
        _recover_one(session, batch)


def _recover_one(session: Session, batch: Batch) -> None:
    """Find a batch on OpenAI by our metadata. Attach it if found, else mark it not submitted."""
    since = int((batch.created_at - timedelta(hours=1)).timestamp())
    for info in llm.list_batches(since):
        if (info.get("metadata") or {}).get(METADATA_KEY) == str(batch.id):
            _attach(batch, info)
            session.commit()
            return
    batch.status = BATCH_NOT_SUBMITTED
    session.commit()


def _collect_finished_batches(session: Session, run: Run) -> None:
    for batch in session.scalars(select(Batch).where(Batch.run_id == run.id, Batch.status == BATCH_IN_PROGRESS)).all():
        info = llm.retrieve_batch(batch.openai_batch_id)
        batch.openai_status, batch.raw_batch = info.get("status"), info
        batch.request_counts = info.get("request_counts")
        if info.get("status") not in OPENAI_TERMINAL:
            session.commit()
            continue
        _ingest(session, batch, info)


def _ingest(session: Session, batch: Batch, info: dict) -> None:
    """Save every result line of a finished batch, and mark it done, in one transaction."""
    batch.output_file_id, batch.error_file_id = info.get("output_file_id"), info.get("error_file_id")
    batch.output_jsonl = llm.download_file(batch.output_file_id) if batch.output_file_id else None
    batch.error_jsonl = llm.download_file(batch.error_file_id) if batch.error_file_id else None
    requests = {line["custom_id"]: line["body"]
                for line in map(json.loads, batch.input_jsonl.splitlines()) if line}
    for text in (batch.output_jsonl, batch.error_jsonl):
        for line in (json.loads(t) for t in (text or "").splitlines() if t.strip()):
            parsed = _parse_custom_id(line.get("custom_id"))
            if line.get("custom_id") in requests and parsed and parsed[0] in batch.evaluation_ids:
                evaluation_id, step, seat = parsed
                _save_line(session, batch, session.get(Evaluation, evaluation_id), step, seat,
                           requests[line["custom_id"]], line)
    if info.get("status") == "failed":  # the whole batch was rejected (e.g. invalid input file)
        errors = (info.get("errors") or {}).get("data") or []
        batch.error = "Batch failed at OpenAI: " + "; ".join(f"{e.get('code')}: {e.get('message')}" for e in errors)
    batch.status, batch.finished_at = BATCH_DONE, datetime.now(timezone.utc)
    session.flush()
    for evaluation_id in batch.evaluation_ids:
        evaluation = session.get(Evaluation, evaluation_id)
        if evaluation.status == FAILED:
            continue
        for step, seat in _pending(session, evaluation):
            if _failed_attempts(session, _custom_id(evaluation_id, step, seat)) >= MAX_ATTEMPTS_PER_CALL:
                # A team dilemma is never finished with a missing seat: that would break compute matching.
                where = "Generation" if step == "generation" else f"The {step} of seat {seat + 1}"
                evaluation.status, evaluation.error = FAILED, f"{where} failed {MAX_ATTEMPTS_PER_CALL} times; see its model calls."
                break
    session.commit()
    if info.get("status") == "failed":
        raise _Halt(FAILED, batch.error)


def _save_line(session: Session, batch: Batch, evaluation: Evaluation, step: str, seat: int,
               request: dict, line: dict) -> None:
    row = ModelCall(evaluation_id=evaluation.id, purpose=step, model=request["model"], api="openai",
                    mode="batch", batch_id=batch.id, custom_id=line.get("custom_id"), request=request,
                    finished_at=datetime.now(timezone.utc))
    session.add(row)
    response, error = line.get("response"), line.get("error")
    if response and response.get("status_code") == 200:
        row.raw_response = response.get("body")
        retryable = record_result(row, llm.parse_response(row.raw_response))
    elif response:
        status = response.get("status_code")
        row.raw_response = response.get("body")
        message = ((response.get("body") or {}).get("error") or {}).get("message")
        row.error = f"HTTP {status}: {message}"
        retryable = llm.is_retryable_status(status)
    else:
        row.error = f"{(error or {}).get('code')}: {(error or {}).get('message')}"
        retryable = True
    if row.succeeded:
        _keep_answer(session, evaluation, step, seat, row)
    elif not retryable:
        where = "Generation" if step == "generation" else f"The {step} of seat {seat + 1}"
        evaluation.status, evaluation.error = FAILED, f"{where} failed: {row.error}"


def _keep_answer(session: Session, evaluation: Evaluation, step: str, seat: int, row: ModelCall) -> None:
    """Save a successful answer. Truncated-but-non-empty answers are kept (and judged, if final),
    but flagged."""
    if step == "generation":
        evaluation.response_text, evaluation.response_truncated = row.output_text, row.truncated
    else:
        _save_agent_output(session, evaluation, step, seat, row)


def _save_agent_output(session: Session, evaluation: Evaluation, step: str, seat: int, row: ModelCall) -> None:
    """Keep a team answer. The aggregator's answer is the dilemma's final response (judged)."""
    if session.scalar(select(AgentOutput.id).where(AgentOutput.evaluation_id == evaluation.id,
                                                   AgentOutput.step == step, AgentOutput.seat == seat)):
        return  # already saved from an earlier batch: the first answer is kept, never overwritten
    session.flush()  # gives row its id
    output = AgentOutput(evaluation_id=evaluation.id, step=step, seat=seat,
                         agent_id=swarm.agent_id(evaluation.condition, step, seat), model_call_id=row.id,
                         text=row.output_text, truncated=row.truncated)
    if step == "deliberation":
        output.revised_text, output.revised_heading_found = swarm.split_deliberation(row.output_text)
    session.add(output)
    if step == swarm.final_step(evaluation.condition):
        evaluation.response_text, evaluation.response_truncated = row.output_text, row.truncated


def _cancel_active_batches(session: Session, run: Run) -> None:
    """On Stop or budget: ask OpenAI to cancel. Results it already finished are collected on Resume."""
    for batch in _active_batches(session, run):
        if batch.status == BATCH_IN_PROGRESS:
            try:
                info = llm.cancel_batch(batch.openai_batch_id)
                batch.openai_status, batch.raw_batch = info.get("status"), info
            except Exception as exc:
                batch.error = f"Cancel failed: {type(exc).__name__}: {exc}"
    session.commit()
