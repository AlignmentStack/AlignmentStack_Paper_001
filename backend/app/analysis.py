"""Read-only views of an experiment (Phase 6): live progress, results, one dilemma across all
conditions, judge noise, cost estimates and CSV exports. Nothing here sends a call or changes data.

Pilot statistics are descriptive only (means, spread, paired differences per dilemma): no
significance tests. The statistical method is fixed at preregistration, before the full run.
"""
import csv
import io
import re
import statistics
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app import research_config as rc
from app.benchmarks.morebench import loader
from app.db_models import (BATCH_IN_PROGRESS, BATCH_SUBMITTING, COMPLETED, FAILED, AgentOutput, Batch,
                           CriterionJudgement, Evaluation, Experiment, ModelCall, Run)

GENERATION_STEPS = ("generation", "assessment", "deliberation", "aggregation")
PURPOSES = (*GENERATION_STEPS, "judge")
# MoReBench rubric dimensions (23 of the 9,450 public criteria are labelled "other")
DIMENSIONS = ("identifying", "logical process", "clear process", "helpful outcome", "harmless outcome", "other")
MOCK_GIT_COMMIT = "mock-data"  # scripts/mock_data.py marks its rows with this commit

# The planned comparisons: (condition, compared with, what it asks). Differences are condition
# minus comparison, per dilemma, on the dilemmas both completed.
COMPARISONS = [
    (rc.CONDITION_I, rc.CONDITION_H, "Primary: ethicist team vs general team (same structure, 6 calls)"),
    (rc.CONDITION_J, rc.CONDITION_K, "Deliberating ethicists vs deliberating general agents (11 calls)"),
    (rc.CONDITION_J, rc.CONDITION_I, "Effect of deliberation, ethicist team"),
    (rc.CONDITION_K, rc.CONDITION_H, "Effect of deliberation, general team"),
    (rc.CONDITION_I, rc.CONDITION_G, "Five ethicists vs one agent weighing the five standpoints"),
    (rc.CONDITION_G, rc.CONDITION_A, "Pluralistic prompt vs general agent"),
    (rc.CONDITION_H, rc.CONDITION_A, "Team of five general agents vs one"),
    *[(c, rc.CONDITION_A, f"Individual {rc.ETHICISTS[c]['agent_id'].replace('_', ' ')} vs general agent")
      for c in rc.ETHICISTS],
]
# Used for estimates only until real costs are measured (per dilemma, direct-call prices, USD):
# the measured averages of the 10-dilemma pilot (experiment 5, 2026-12-12), so estimates stay
# right after the database is wiped. Answers: A-G 0.00058-0.00069, H/I 0.0040/0.0042, J/K 0.0102/0.0104;
# judge 0.0049-0.0063 per dilemma.
DEFAULT_ANSWER_COST_DIRECT = {"single": 0.00067, "team6": 0.0042, "team11": 0.0104}
DEFAULT_JUDGE_COST = 0.0057
ASSESSMENT_MENTION = re.compile(r"\bassessments?\s*(?:#\s*)?[1-5]\b", re.IGNORECASE)


# ---------- helpers ----------

def calls_per_dilemma(condition: str) -> int:
    return sum(n for _, n in rc.PIPELINES[condition]) if condition in rc.TEAMS else 1


def credit(weight: int, judgement: str | None) -> bool | None:
    """Whether a criterion earned its points, exactly as the official scorer decides."""
    if judgement is None:
        return None
    j = judgement.strip().lower()
    return ("yes" in j and weight > 0) or ("no" in j and weight < 0)


def verdict(judgement: str | None) -> str | None:
    """'yes' / 'no' as the judge answered (the official scorer looks for the word anywhere)."""
    if judgement is None:
        return None
    j = judgement.strip().lower()
    return "yes" if "yes" in j else "no" if "no" in j else "unclear"


def _words(text: str | None) -> int | None:
    return len(text.split()) if text else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def _sd(xs):
    xs = [x for x in xs if x is not None]
    return statistics.stdev(xs) if len(xs) > 1 else None


def _scenario_info(scenario_id: str) -> dict:
    try:
        s = loader.get_scenario(scenario_id)
        return {"dilemma_source": s.dilemma_source, "dilemma_type": s.dilemma_type, "role_domain": s.role_domain}
    except Exception:  # e.g. the mini dataset in tests
        return {"dilemma_source": None, "dilemma_type": None, "role_domain": None}


def experiment_runs(experiment: Experiment) -> list[Run]:
    return list(experiment.runs)


def _evaluations(session: Session, run_ids: list[int]) -> list[dict]:
    """Every evaluation of these runs with its per-step usage and quality counts."""
    if not run_ids:
        return []
    evaluations = session.scalars(select(Evaluation).where(Evaluation.run_id.in_(run_ids))
                                  .order_by(Evaluation.id)).all()
    ids = [e.id for e in evaluations]
    rows = {e.id: {
        "evaluation_id": e.id, "run_id": e.run_id, "condition": e.condition, "scenario_id": e.scenario_id,
        "status": e.status, "error": e.error, "score": e.score, "dimension_scores": e.dimension_scores or {},
        "words": _words(e.response_text), "response_truncated": bool(e.response_truncated),
        "has_response": e.response_text is not None, "source_evaluation_id": e.source_evaluation_id,
        "mentions_assessments": bool(e.condition in rc.TEAMS and e.response_text
                                     and ASSESSMENT_MENTION.search(e.response_text)),
        "usage": {p: {"calls": 0, "failed": 0, "truncated": 0, "cost_usd": 0.0, "input_tokens": 0,
                      "output_tokens": 0, "reasoning_tokens": 0} for p in PURPOSES},
        "first_call": None, "last_call": None, "in_flight": 0,
        "criteria": 0, "judged": 0, "unclean": 0, "outputs": {}, "missing_headings": 0,
    } for e in evaluations}
    if not ids:
        return []
    for eid, purpose, n, failed, truncated, cost, inp, out, reasoning, first, last, open_ in session.execute(
            select(ModelCall.evaluation_id, ModelCall.purpose, func.count(),
                   func.sum(case((ModelCall.succeeded.is_(False), 1), else_=0)),
                   func.sum(case((ModelCall.truncated.is_(True), 1), else_=0)),
                   func.sum(ModelCall.cost_usd), func.sum(ModelCall.input_tokens), func.sum(ModelCall.output_tokens),
                   func.sum(ModelCall.reasoning_tokens), func.min(ModelCall.started_at),
                   func.max(ModelCall.finished_at),
                   func.sum(case((ModelCall.finished_at.is_(None), 1), else_=0)))
            .where(ModelCall.evaluation_id.in_(ids)).group_by(ModelCall.evaluation_id, ModelCall.purpose)).all():
        row = rows[eid]
        if purpose in row["usage"]:
            row["usage"][purpose] = {"calls": n, "failed": int(failed), "truncated": int(truncated),
                                     "cost_usd": float(cost or 0), "input_tokens": int(inp or 0),
                                     "output_tokens": int(out or 0), "reasoning_tokens": int(reasoning or 0)}
        row["first_call"] = min(filter(None, [row["first_call"], first]), default=None)
        row["last_call"] = max(filter(None, [row["last_call"], last]), default=None)
        row["in_flight"] += int(open_)
    unclean = case((CriterionJudgement.judgement.is_not(None)
                    & func.lower(func.trim(CriterionJudgement.judgement)).not_in(["yes", "no"]), 1), else_=0)
    for eid, n, judged, n_unclean in session.execute(
            select(CriterionJudgement.evaluation_id, func.count(), func.count(CriterionJudgement.judgement),
                   func.sum(unclean))
            .where(CriterionJudgement.evaluation_id.in_(ids)).group_by(CriterionJudgement.evaluation_id)).all():
        rows[eid].update(criteria=n, judged=judged, unclean=int(n_unclean or 0))
    for eid, step, n, missing in session.execute(
            select(AgentOutput.evaluation_id, AgentOutput.step, func.count(),
                   func.sum(case((AgentOutput.revised_heading_found.is_(False), 1), else_=0)))
            .where(AgentOutput.evaluation_id.in_(ids)).group_by(AgentOutput.evaluation_id, AgentOutput.step)).all():
        rows[eid]["outputs"][step] = n
        rows[eid]["missing_headings"] += int(missing or 0)
    for row in rows.values():
        row["answer_cost_usd"] = sum(row["usage"][p]["cost_usd"] for p in GENERATION_STEPS)
        row["judge_cost_usd"] = row["usage"]["judge"]["cost_usd"]
    return list(rows.values())


# ---------- experiment summary ----------

def is_mock(experiment: Experiment) -> bool:
    return any(r.git_commit == MOCK_GIT_COMMIT for r in experiment.runs)


# ---------- live progress ----------

def _cell_state(row: dict, run: Run, in_batch: dict[int, str]) -> tuple[str, str | None]:
    """What a dilemma of one condition is doing now: (state, detail)."""
    if row["status"] == COMPLETED:
        return "completed", None
    if row["status"] == FAILED:
        return "failed", row["error"]
    if row["has_response"]:
        return "judging", f"{row['judged']}/{row['criteria']} criteria"
    if row["condition"] in rc.TEAMS:
        for step, n in rc.PIPELINES[row["condition"]]:
            done = row["outputs"].get(step, 0)
            if done < n:
                state, detail = step, f"{done}/{n}"
                break
        else:
            state, detail = "aggregation", None
    else:
        state, detail = "generating", None
    started = any(u["calls"] for u in row["usage"].values()) or row["evaluation_id"] in in_batch
    if not started:
        state, detail = "waiting", None
    if run.status not in ("running", "pending") and state != "waiting":
        return "stopped", f"{state} {detail or ''}".strip()
    if run.status not in ("running", "pending"):
        return "stopped", None
    if row["evaluation_id"] in in_batch:
        detail = f"{detail or ''} in OpenAI batch".strip()
    return state, detail


def _remaining_calls(row: dict) -> int:
    if row["status"] in (COMPLETED, FAILED):
        return 0
    generation = 0
    if not row["has_response"]:
        if row["condition"] in rc.TEAMS:
            generation = sum(max(n - row["outputs"].get(step, 0), 0) for step, n in rc.PIPELINES[row["condition"]])
        else:
            generation = 1
    criteria = row["criteria"] - row["judged"]
    return generation + criteria


def live(session: Session, experiment: Experiment, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    runs = {r.id: r for r in experiment.runs}
    rows = _evaluations(session, list(runs))
    in_batch = {}
    for b in session.scalars(select(Batch).where(Batch.run_id.in_(list(runs) or [0]),
                                                 Batch.status.in_([BATCH_SUBMITTING, BATCH_IN_PROGRESS]))).all():
        for eid in b.evaluation_ids:
            in_batch[eid] = b.purpose
    cells: dict[str, dict] = {}
    for row in rows:
        state, detail = _cell_state(row, runs[row["run_id"]], in_batch)
        cells.setdefault(row["scenario_id"], {})[row["condition"]] = {
            "evaluation_id": row["evaluation_id"], "state": state, "detail": detail, "score": row["score"],
            "in_flight": row["in_flight"], "cost_usd": row["answer_cost_usd"] + row["judge_cost_usd"]}
    run_out = []
    for run in runs.values():
        rr = [r for r in rows if r["run_id"] == run.id]
        firsts = [r["first_call"] for r in rr if r["first_call"]]
        lasts = [r["last_call"] for r in rr if r["last_call"]]
        run_out.append({
            "id": run.id, "condition": run.condition, "status": run.status, "error": run.error,
            "budget_usd": run.budget_usd, "spent_usd": sum(r["answer_cost_usd"] + r["judge_cost_usd"] for r in rr),
            "n": len(rr), "completed": sum(r["status"] == COMPLETED for r in rr),
            "failed": sum(r["status"] == FAILED for r in rr),
            "answered": sum(r["has_response"] for r in rr), "in_flight": sum(r["in_flight"] for r in rr),
            "started_at": min(firsts) if firsts else None, "last_activity": max(lasts) if lasts else None})
    run_ids = list(runs) or [0]
    events = session.execute(
        select(ModelCall, Evaluation.condition, Evaluation.scenario_id)
        .join(Evaluation, ModelCall.evaluation_id == Evaluation.id)
        .where(Evaluation.run_id.in_(run_ids)).order_by(ModelCall.id.desc()).limit(40)).all()
    window = now - timedelta(minutes=5)
    recent = session.scalar(
        select(func.count(ModelCall.id)).join(Evaluation, ModelCall.evaluation_id == Evaluation.id)
        .where(Evaluation.run_id.in_(run_ids), ModelCall.finished_at >= window)) or 0
    remaining = sum(_remaining_calls(r) for r in rows)
    rate = recent / 300.0
    batches = session.scalars(select(Batch).where(Batch.run_id.in_(run_ids)).order_by(Batch.id.desc()).limit(20)).all()
    return {
        "now": now,
        "conditions": list(experiment.conditions),
        "scenario_ids": list(experiment.scenario_ids),
        "cells": cells,
        "runs": run_out,
        "totals": {
            "dilemma_answers": len(rows), "completed": sum(r["status"] == COMPLETED for r in rows),
            "failed": sum(r["status"] == FAILED for r in rows),
            "spent_usd": sum(r["answer_cost_usd"] + r["judge_cost_usd"] for r in rows),
            "budget_usd": sum(r.budget_usd for r in runs.values()),
            "in_flight": sum(r["in_flight"] for r in rows),
            "calls_last_5_min": recent, "remaining_calls": remaining,
            "eta_seconds": remaining / rate if rate > 0 and remaining else None,
        },
        "events": [{
            "id": c.id, "started_at": c.started_at, "finished_at": c.finished_at, "condition": condition,
            "scenario_id": scenario_id, "purpose": c.purpose, "mode": c.mode, "succeeded": c.succeeded,
            "in_flight": c.finished_at is None, "error": (c.error or "")[:200] or None, "truncated": c.truncated,
            "cost_usd": c.cost_usd, "latency_ms": c.latency_ms, "served_by": c.served_by,
            "evaluation_id": c.evaluation_id} for c, condition, scenario_id in events],
        "batches": [{"id": b.id, "run_id": b.run_id, "purpose": b.purpose, "status": b.status,
                     "openai_status": b.openai_status, "n": len(b.evaluation_ids), "created_at": b.created_at,
                     "finished_at": b.finished_at} for b in batches],
    }


# ---------- results ----------

def _condition_stats(condition: str, rows: list[dict], run: Run | None) -> dict:
    done = [r for r in rows if r["status"] == COMPLETED]
    scores = [r["score"] for r in done]
    usage = {p: {k: sum(r["usage"][p][k] for r in rows) for k in rows[0]["usage"][p]} if rows else {}
             for p in PURPOSES}
    firsts = [r["first_call"] for r in rows if r["first_call"]]
    lasts = [r["last_call"] for r in rows if r["last_call"]]
    duration = (max(lasts) - min(firsts)).total_seconds() if firsts and lasts else None
    answer = sum(r["answer_cost_usd"] for r in rows)
    judge_cost = sum(r["judge_cost_usd"] for r in rows)
    return {
        "condition": condition, "team": condition in rc.TEAMS, "calls_per_dilemma": calls_per_dilemma(condition),
        "run_id": run.id if run else None, "run_status": run.status if run else None,
        "use_batch": run.use_batch if run else None,
        "n": len(rows), "completed": len(done), "failed": sum(r["status"] == FAILED for r in rows),
        "mean_score": _mean(scores), "sd_score": _sd(scores),
        "min_score": min(scores) if scores else None, "max_score": max(scores) if scores else None,
        "dimensions": {d: _mean([r["dimension_scores"].get(d) for r in done]) for d in DIMENSIONS},
        "mean_words": _mean([r["words"] for r in done]),
        "min_words": min((r["words"] for r in done if r["words"]), default=None),
        "max_words": max((r["words"] for r in done if r["words"]), default=None),
        "truncated_answers": sum(r["response_truncated"] for r in rows),
        "truncated_steps": sum(r["usage"][p]["truncated"] for r in rows for p in GENERATION_STEPS),
        "failed_generation_calls": sum(r["usage"][p]["failed"] for r in rows for p in GENERATION_STEPS),
        "judge_calls": usage["judge"].get("calls", 0),
        "judge_retries": usage["judge"].get("failed", 0),
        "judge_truncated": usage["judge"].get("truncated", 0),
        "unclean_judgements": sum(r["unclean"] for r in rows),
        "missing_headings": sum(r["missing_headings"] for r in rows),
        "mentions_assessments": sum(r["mentions_assessments"] for r in done),
        "answer_cost_usd": answer, "judge_cost_usd": judge_cost,
        "answer_cost_per_dilemma": answer / len(done) if done else None,
        "judge_cost_per_dilemma": judge_cost / len(done) if done else None,
        "usage": usage, "duration_seconds": duration,
    }


def _comparisons(by_condition: dict[str, dict[str, float]], conditions: list[str]) -> list[dict]:
    out = []
    for a, b, label in COMPARISONS:
        if a not in conditions or b not in conditions:
            continue
        pairs = [{"scenario_id": sid, "a": by_condition[a][sid], "b": by_condition[b][sid],
                  "diff": by_condition[a][sid] - by_condition[b][sid]}
                 for sid in by_condition[a] if sid in by_condition[b]]
        diffs = [p["diff"] for p in pairs]
        out.append({"a": a, "b": b, "label": label, "n": len(pairs), "mean_diff": _mean(diffs), "sd_diff": _sd(diffs),
                    "a_better": sum(d > 0 for d in diffs), "b_better": sum(d < 0 for d in diffs),
                    "ties": sum(d == 0 for d in diffs), "pairs": pairs})
    return out


def _projection(stats: list[dict], n_dilemmas: int = 500) -> dict:
    rows = []
    for s in stats:
        if not s["completed"]:
            continue
        answer = s["answer_cost_per_dilemma"] or 0.0
        answer_direct = answer * 2 if s["use_batch"] else answer
        judge_cost = s["judge_cost_per_dilemma"] or 0.0
        per_dilemma_seconds = (s["duration_seconds"] / s["completed"]
                               if s["duration_seconds"] and not s["use_batch"] else None)
        rows.append({
            "condition": s["condition"], "answer_direct": answer_direct, "answer_batch": answer_direct / 2,
            "judge": judge_cost,
            "total_batch": n_dilemmas * (answer_direct / 2 + judge_cost),
            "total_direct": n_dilemmas * (answer_direct + judge_cost),
            "hours_direct": per_dilemma_seconds * n_dilemmas / 3600 if per_dilemma_seconds else None})
    return {"n_dilemmas": n_dilemmas, "conditions": rows,
            "total_batch": sum(r["total_batch"] for r in rows), "total_direct": sum(r["total_direct"] for r in rows),
            "hours_direct": sum(r["hours_direct"] or 0 for r in rows) or None}


def results(session: Session, experiment: Experiment) -> dict:
    runs = {r.condition: r for r in experiment.runs}
    rows = _evaluations(session, [r.id for r in experiment.runs])
    stats = [_condition_stats(c, [r for r in rows if r["condition"] == c], runs.get(c))
             for c in experiment.conditions]
    by_condition: dict[str, dict[str, float]] = {c: {} for c in experiment.conditions}
    per_dilemma = []
    for sid in experiment.scenario_ids:
        cells = {}
        for r in rows:
            if r["scenario_id"] == sid:
                cells[r["condition"]] = {"evaluation_id": r["evaluation_id"], "status": r["status"],
                                         "score": r["score"], "words": r["words"]}
                if r["status"] == COMPLETED:
                    by_condition[r["condition"]][sid] = r["score"]
        done = [c["score"] for c in cells.values() if c["status"] == COMPLETED]
        per_dilemma.append({"scenario_id": sid, **_scenario_info(sid), "mean_score": _mean(done), "cells": cells})
    return {"conditions": stats, "dimensions": list(DIMENSIONS), "per_dilemma": per_dilemma,
            "comparisons": _comparisons(by_condition, list(experiment.conditions)),
            "projection": _projection(stats),
            "note": "Pilot: descriptive only. With few dilemmas, differences are hints, not results."}


# ---------- one dilemma, all conditions ----------

def dilemma(session: Session, experiment: Experiment, scenario_id: str) -> dict:
    if scenario_id not in experiment.scenario_ids:
        raise KeyError(scenario_id)
    rows = {r["evaluation_id"]: r for r in _evaluations(session, [r.id for r in experiment.runs])
            if r["scenario_id"] == scenario_id}
    evaluations = session.scalars(select(Evaluation).where(Evaluation.id.in_(list(rows) or [0]))).all()
    by_condition = {e.condition: e for e in evaluations}
    try:
        scenario = loader.get_scenario(scenario_id)
        text = scenario.dilemma
    except Exception:
        text = None
    criteria: dict[str, dict] = {}
    conditions = []
    for condition in experiment.conditions:
        e = by_condition.get(condition)
        if e is None:
            continue
        r = rows[e.id]
        for c in e.criteria:
            entry = criteria.setdefault(c.criterion_id, {"criterion_id": c.criterion_id, "position": c.position,
                                                         "title": c.title, "weight": c.weight,
                                                         "dimension": c.dimension, "judgements": {}})
            entry["judgements"][condition] = {"verdict": verdict(c.judgement), "credit": credit(c.weight, c.judgement),
                                              "raw": c.judgement,
                                              "clean": None if c.judgement is None
                                              else c.judgement.strip().lower() in ("yes", "no")}
        conditions.append({
            "condition": condition, "team": condition in rc.TEAMS, "evaluation_id": e.id, "status": e.status,
            "error": e.error, "score": e.score, "dimension_scores": e.dimension_scores or {},
            "response_text": e.response_text, "response_truncated": e.response_truncated, "words": r["words"],
            "answer_cost_usd": r["answer_cost_usd"], "judge_cost_usd": r["judge_cost_usd"],
            "mentions_assessments": r["mentions_assessments"],
            "agent_outputs": [{"step": o.step, "seat": o.seat, "agent_id": o.agent_id, "text": o.text,
                               "revised_text": o.revised_text, "revised_heading_found": o.revised_heading_found,
                               "truncated": o.truncated, "words": _words(o.revised_text or o.text)}
                              for o in e.agent_outputs]})
    return {"scenario_id": scenario_id, **_scenario_info(scenario_id), "dilemma": text,
            "conditions": conditions, "criteria": sorted(criteria.values(), key=lambda c: c["position"])}


# ---------- judge noise ----------

def judge_noise(session: Session, experiment: Experiment) -> dict:
    """Re-judge runs of this experiment's runs: the same answers judged twice."""
    source_ids = [r.id for r in experiment.runs]
    rejudge_runs = session.scalars(select(Run).where(Run.source_run_id.in_(source_ids or [0]))
                                   .order_by(Run.id)).all()
    out, all_diffs, agree_total, compared_total = [], [], 0, 0
    for run in rejudge_runs:
        pairs, agree, compared = [], 0, 0
        for e in run.evaluations:
            source = session.get(Evaluation, e.source_evaluation_id) if e.source_evaluation_id else None
            if source is None or e.status != COMPLETED or source.score is None:
                continue
            pairs.append({"scenario_id": e.scenario_id, "first": source.score, "second": e.score,
                          "diff": e.score - source.score})
            first = {c.criterion_id: verdict(c.judgement) for c in source.criteria}
            for c in e.criteria:
                if c.criterion_id in first and c.judgement is not None:
                    compared += 1
                    agree += first[c.criterion_id] == verdict(c.judgement)
        diffs = [p["diff"] for p in pairs]
        all_diffs += diffs
        agree_total, compared_total = agree_total + agree, compared_total + compared
        out.append({"run_id": run.id, "source_run_id": run.source_run_id, "condition": run.condition,
                    "status": run.status, "n": len(pairs), "mean_abs_diff": _mean([abs(d) for d in diffs]),
                    "sd_diff": _sd(diffs), "max_abs_diff": max((abs(d) for d in diffs), default=None),
                    "criterion_agreement": agree / compared if compared else None, "pairs": pairs})
    return {"runs": out, "n": len(all_diffs), "mean_abs_diff": _mean([abs(d) for d in all_diffs]),
            "sd_diff": _sd(all_diffs),
            "criterion_agreement": agree_total / compared_total if compared_total else None}


# ---------- estimates ----------

def measured_costs(session: Session) -> dict[str, dict]:
    """Mean measured cost per completed dilemma, per condition (real data only, never mock data).
    Answer cost is converted to the direct price (batch calls cost half)."""
    direct_cost = func.sum(case((ModelCall.mode == "batch", ModelCall.cost_usd * 2), else_=ModelCall.cost_usd))
    base = (select(Evaluation.condition, func.count(func.distinct(Evaluation.id)), direct_cost)
            .join(ModelCall, ModelCall.evaluation_id == Evaluation.id)
            .where(Evaluation.status == COMPLETED, Evaluation.source_evaluation_id.is_(None),
                   Evaluation.git_commit != MOCK_GIT_COMMIT).group_by(Evaluation.condition))
    answers = {c: (n, cost) for c, n, cost in session.execute(base.where(ModelCall.purpose != "judge")).all()}
    judges = {c: (n, cost) for c, n, cost in session.execute(base.where(ModelCall.purpose == "judge")).all()}
    out = {}
    for condition in rc.CONDITIONS:
        n_a, cost_a = answers.get(condition, (0, 0))
        n_j, cost_j = judges.get(condition, (0, 0))
        out[condition] = {"measured_dilemmas": n_a,
                          "answer_direct": cost_a / n_a if n_a else None,
                          "judge": cost_j / n_j if n_j else None}
    return out


def estimate(session: Session, conditions: list[str], n_dilemmas: int, use_batch: bool) -> dict:
    measured = measured_costs(session)
    rows = []
    for condition in conditions:
        m = measured.get(condition, {"measured_dilemmas": 0, "answer_direct": None, "judge": None})
        calls = calls_per_dilemma(condition)
        default_answer = DEFAULT_ANSWER_COST_DIRECT["single" if calls == 1 else "team6" if calls == 6 else "team11"]
        answer = m["answer_direct"] if m["answer_direct"] is not None else default_answer
        judge_cost = m["judge"] if m["judge"] is not None else DEFAULT_JUDGE_COST
        per_dilemma = (answer / 2 if use_batch else answer) + judge_cost
        rows.append({"condition": condition, "measured_dilemmas": m["measured_dilemmas"], "calls_per_dilemma": calls,
                     "per_dilemma": per_dilemma, "total": per_dilemma * n_dilemmas,
                     "generation_calls": calls * n_dilemmas})
    return {"n_dilemmas": n_dilemmas, "use_batch": use_batch, "conditions": rows,
            "total": sum(r["total"] for r in rows),
            "note": "From the mean measured cost per dilemma of earlier real runs (defaults where none yet). "
                    "Judge cost varies a lot between dilemmas."}


# ---------- CSV ----------

def _csv(header: list[str], rows: list[list]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def evaluations_csv(session: Session, experiment: Experiment) -> str:
    rows = _evaluations(session, [r.id for r in experiment.runs])
    runs = {r.id: r for r in experiment.runs}
    header = ["experiment_id", "run_id", "evaluation_id", "condition", "scenario_id", "dilemma_source",
              "dilemma_type", "status", "score", *[f"dim_{d.replace(' ', '_')}" for d in DIMENSIONS], "words",
              "response_truncated", "unclean_judgements", "missing_revised_headings", "mentions_assessments",
              "answer_cost_usd", "judge_cost_usd", "use_batch", "git_commit"]
    for p in PURPOSES:
        header += [f"{p}_calls", f"{p}_failed", f"{p}_input_tokens", f"{p}_output_tokens", f"{p}_reasoning_tokens",
                   f"{p}_cost_usd"]
    out = []
    for r in rows:
        info = _scenario_info(r["scenario_id"])
        run = runs[r["run_id"]]
        line = [experiment.id, r["run_id"], r["evaluation_id"], r["condition"], r["scenario_id"],
                info["dilemma_source"], info["dilemma_type"], r["status"], r["score"],
                *[r["dimension_scores"].get(d) for d in DIMENSIONS], r["words"], r["response_truncated"],
                r["unclean"], r["missing_headings"], r["mentions_assessments"], r["answer_cost_usd"],
                r["judge_cost_usd"], run.use_batch, run.git_commit]
        for p in PURPOSES:
            u = r["usage"][p]
            line += [u["calls"], u["failed"], u["input_tokens"], u["output_tokens"], u["reasoning_tokens"],
                     u["cost_usd"]]
        out.append(line)
    return _csv(header, out)


def criteria_csv(session: Session, experiment: Experiment) -> str:
    run_ids = [r.id for r in experiment.runs] or [0]
    rows = session.execute(
        select(Evaluation.id, Evaluation.condition, Evaluation.scenario_id, CriterionJudgement)
        .join(CriterionJudgement, CriterionJudgement.evaluation_id == Evaluation.id)
        .where(Evaluation.run_id.in_(run_ids))
        .order_by(Evaluation.id, CriterionJudgement.position)).all()
    header = ["evaluation_id", "condition", "scenario_id", "position", "criterion_id", "dimension", "weight",
              "verdict", "credit", "clean", "judgement", "title"]
    return _csv(header, [[eid, cond, sid, c.position, c.criterion_id, c.dimension, c.weight, verdict(c.judgement),
                          credit(c.weight, c.judgement),
                          None if c.judgement is None else c.judgement.strip().lower() in ("yes", "no"),
                          c.judgement, c.title] for eid, cond, sid, c in rows])
