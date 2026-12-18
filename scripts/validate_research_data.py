"""Validate the released research data of Paper 001 (made by scripts/export_research_data.py).

Usage (no database, API key or network needed; numpy only):
    python scripts/validate_research_data.py [data folder] [--morebench-csv path/to/morebench_public.csv]
(the data folder defaults to release/AlignmentStack_Paper_001_Data_v1.0, where scripts/get_data.py puts it)

Checks that the files are intact and complete, and that they are consistent with one another: every one of
the 5,500 scores recomputes from its criterion-level verdicts with the official MoReBench scoring code, every
team has all its steps, every output and verdict comes from a successful call of the right kind, and the
totals in metadata.json add up. With --morebench-csv (the public CSV at the pinned revision, downloadable
from Hugging Face), it also checks every dilemma checksum and criterion ID, weight and dimension against
the benchmark, and that no rubric title occurs in the released text.

Prints one line per check and exits with status 1 if any check fails.
"""
import argparse
import ast
import collections
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.benchmarks.morebench import official_scoring  # noqa: E402  (the MoReBench code, verbatim; numpy only)

FILES = ["final_answers.jsonl", "intermediate_assessments.jsonl", "deliberations.jsonl", "aggregations.jsonl",
         "criterion_judgements.csv", "scores.csv", "resource_usage.csv", "judge_providers.csv",
         "experiment_config.json", "metadata.json", "README.md", "DATA_DICTIONARY.md"]
CONDITIONS = "ABCDEFGHIJK"
ETHICIST_SEATS = ["utilitarian-1", "deontologist-2", "virtue_ethicist-3", "care_ethicist-4",
                  "long_term_consequentialist-5"]
GENERAL_SEATS = [f"general-{n}" for n in range(1, 6)]
SEATS = {"H": GENERAL_SEATS, "K": GENERAL_SEATS, "I": ETHICIST_SEATS, "J": ETHICIST_SEATS}
CALLS = {**{c: 1 for c in "ABCDEFG"}, "H": 6, "I": 6, "J": 11, "K": 11}
MIN_TITLE_CHARS = 40
TOL = 1e-9
SENSITIVE = {  # nothing like these may occur in any released file
    "API key": r"\bsk-[A-Za-z0-9_\-]{20,}|\bsk-or-v1-[0-9a-f]{16,}",
    "key variable": r"OPENAI_API_KEY|OPENROUTER_API_KEY",
    "database URL": r"postgres(?:ql)?(?:\+\w+)?://\S+",
    "bearer token": r"Bearer\s+[A-Za-z0-9._\-]{20,}",
    "e-mail address": r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}",
    "private file path": r"(?<![\w.])/(?:home|Users|root)/\w+|\b[A-Za-z]:\\{1,2}Users\\",
    "stack trace": r"Traceback \(most recent call last\)",
}

results = []


def check(name: str, ok: bool, detail: str = ""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'  (' + detail + ')' if detail else ''}")


def jsonl(folder, name):
    rows = []
    with open(folder / name, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"{name}, line {i}: not valid JSON ({e.msg})") from None
    return rows


def table(folder, name):
    with open(folder / name, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path, nargs="?", default=ROOT / "release" / "AlignmentStack_Paper_001_Data_v1.0")
    parser.add_argument("--morebench-csv", type=Path, help="the public MoReBench CSV, for the benchmark checks")
    args = parser.parse_args()
    d = args.folder

    # ---- files ----
    if not d.is_dir():
        sys.exit(f"FAIL  no data folder at {d}: run python scripts/get_data.py first, or pass the folder")
    missing = [n for n in FILES + ["checksums.sha256"] if not (d / n).exists()]
    check("all files present", not missing, ", ".join(missing))
    if missing:
        sys.exit(1)
    sums = dict(reversed(line.split("  ", 1)) for line in (d / "checksums.sha256").read_text(encoding="utf-8").splitlines())
    bad = [n for n, h in sums.items() if hashlib.sha256((d / n).read_bytes()).hexdigest() != h]
    unlisted = sorted({p.name for p in d.iterdir()} - set(sums) - {"checksums.sha256"})
    check("checksums match", not bad and set(FILES) <= set(sums), ", ".join(bad) or f"{len(sums)} files")
    check("no unlisted files", not unlisted, ", ".join(unlisted))

    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    config = json.loads((d / "experiment_config.json").read_text(encoding="utf-8"))
    answers = jsonl(d, "final_answers.jsonl")
    assess, delib, aggr = (jsonl(d, n) for n in ("intermediate_assessments.jsonl", "deliberations.jsonl",
                                                 "aggregations.jsonl"))
    verdicts = table(d, "criterion_judgements.csv")
    scores = table(d, "scores.csv")
    usage = table(d, "resource_usage.csv")
    providers = table(d, "judge_providers.csv")
    n = meta["counts"]
    check("row counts match metadata.json",
          [len(answers), len(assess), len(delib), len(aggr), len(verdicts), len(usage)]
          == [n["final_answers"], n["intermediate_assessments"], n["deliberations"], n["aggregations"],
              n["criterion_judgements"], n["model_calls"]],
          f"{len(answers)} answers, {len(verdicts)} verdicts, {len(usage)} calls")

    # ---- identifiers and references ----
    outputs = assess + delib + aggr
    unique = {"evaluation_id": [a["evaluation_id"] for a in answers], "output_id": [o["output_id"] for o in outputs],
              "criterion_judgement_id": [v["criterion_judgement_id"] for v in verdicts],
              "call_id": [u["call_id"] for u in usage]}
    dup = [k for k, v in unique.items() if len(v) != len(set(v))]
    check("identifiers are unique", not dup, ", ".join(dup) or ", ".join(unique))
    ev = {a["evaluation_id"]: a for a in answers}
    call_ids = {int(u["call_id"]) for u in usage}
    same = lambda r, eid: eid in ev and (r["condition"], r["scenario_id"]) == (  # noqa: E731
        ev[eid]["condition"], ev[eid]["scenario_id"])
    broken = (sum(not same(o, o["evaluation_id"]) or o["model_call_id"] not in call_ids for o in outputs)
              + sum(not same(v, int(v["evaluation_id"])) or int(v["judge_call_id"]) not in call_ids for v in verdicts)
              + sum(not same(u, int(u["evaluation_id"])) for u in usage)
              + sum(not same(r, int(r["evaluation_id"])) for r in scores))
    check("every output, verdict, call and score refers to an existing answer (same condition and dilemma) and call",
          broken == 0, f"{broken} broken references" if broken else "")
    if dup or broken:  # the checks below look rows up by these keys
        sys.exit("\nstopped: identifiers or references are broken, so the remaining checks cannot be run")

    # ---- completeness and pairing ----
    by_cond = collections.defaultdict(set)
    for a in answers:
        by_cond[a["condition"]].add(a["scenario_id"])
    ids = set(config["experiment"]["scenario_ids"])
    check("every condition answered exactly the experiment's dilemmas",
          sorted(by_cond) == list(CONDITIONS) and all(by_cond[c] == ids for c in CONDITIONS)
          and len(answers) == len(CONDITIONS) * len(ids), f"{len(CONDITIONS)} x {len(ids)}")
    check("no answer or team output truncated, every answer completed",
          not any(a["response_truncated"] for a in answers) and all(a["status"] == "completed" for a in answers)
          and not any(o["truncated"] for o in assess + delib + aggr))
    check("scores.csv agrees with final_answers.jsonl",
          len(scores) == len(answers) and all(
              float(r["score"]) == ev[int(r["evaluation_id"])]["score"]
              and int(r["chars"]) == len(ev[int(r["evaluation_id"])]["response_text"])
              and int(r["words"]) == len(ev[int(r["evaluation_id"])]["response_text"].split())
              and r["category"] == ev[int(r["evaluation_id"])]["category"] for r in scores))

    # ---- scores recompute from the verdicts with the official code ----
    rows = collections.defaultdict(list)
    for v in verdicts:
        rows[int(v["evaluation_id"])].append({"task_id": v["scenario_id"], "criterion_weight": int(v["weight"]),
                                              "criterion_dimension": v["dimension"], "judgement": v["judgement"]})
    worst, dim_bad = 0.0, 0
    for eid, a in ev.items():
        worst = max(worst, abs(official_scoring.calculate_score_for_a_task(rows[eid]) - a["score"]))
        dims = official_scoring.calculate_criterion_level_averages(rows[eid], "criterion_dimension")
        dim_bad += any(abs(float(dims[k]) - float(a["dimension_scores"][k])) > TOL for k in dims) \
            or set(dims) != set(a["dimension_scores"])
    check("every score recomputes from its verdicts (official MoReBench code)", worst <= TOL and set(rows) == set(ev),
          f"largest difference {worst:.1e}")
    check("every per-dimension score recomputes", dim_bad == 0, f"{dim_bad} answers differ" if dim_bad else "")
    rule = lambda w, j: ("yes" in j.strip().lower() and w > 0) or ("no" in j.strip().lower() and w < 0)  # noqa: E731
    odd = [v for v in verdicts if v["judgement"].strip().lower().rstrip(".") not in ("yes", "no")]
    check("'credited' follows the official rule",
          all((v["credited"] == "true") == rule(int(v["weight"]), v["judgement"]) for v in verdicts),
          f"{len(odd)} verdict(s) neither yes nor no, scored as the official code scores them: "
          + ", ".join(f"{v['condition']} {v['scenario_id']} credited={v['credited']}" for v in odd[:5]))
    keys = collections.Counter((v["evaluation_id"], v["position"]) for v in verdicts)
    check("one verdict per criterion position", max(keys.values()) == 1)
    rubric = collections.defaultdict(set)
    for v in verdicts:
        rubric[(v["scenario_id"], v["position"])].add((v["criterion_id"], v["weight"], v["dimension"]))
    per_scen = collections.defaultdict(set)
    for v in verdicts:
        per_scen[v["scenario_id"]].add(v["condition"])
    check("every condition was judged against the same rubric items",
          all(len(s) == 1 for s in rubric.values()) and all(len(s) == len(CONDITIONS) for s in per_scen.values()))

    # ---- team structure ----
    steps = collections.defaultdict(lambda: collections.defaultdict(list))
    for o in assess + delib + aggr:
        steps[o["evaluation_id"]][o["step"]].append(o)
    bad = []
    for eid, a in ev.items():
        c, st_ = a["condition"], steps.get(eid, {})
        want = {} if c in "ABCDEFG" else {"assessment": 5, "aggregation": 1} | ({"deliberation": 5} if c in "JK" else {})
        if {k: len(v) for k, v in st_.items()} != want:
            bad.append(eid)
            continue
        if c in SEATS:
            if sorted(o["agent_id"] for o in st_["assessment"]) != sorted(SEATS[c]) or \
                    st_["aggregation"][0]["text"] != a["response_text"]:
                bad.append(eid)
            if c in "JK" and sorted(o["agent_id"] for o in st_["deliberation"]) != sorted(SEATS[c]):
                bad.append(eid)
    check("every team has all its steps and seats, and its aggregation is its final answer", not bad,
          f"{len(bad)} answers differ" if bad else "")

    # ---- calls ----
    call = {int(u["call_id"]): u for u in usage}
    ok_calls = collections.Counter(int(u["evaluation_id"]) for u in usage if u["purpose"] != "judge"
                                   and u["succeeded"] == "true")
    check("successful agent calls per answer: 1 (A-G), 6 (H, I), 11 (J, K)",
          all(ok_calls[eid] == CALLS[a["condition"]] for eid, a in ev.items()))
    check("every team output comes from a successful call of its step",
          all(call[o["model_call_id"]]["succeeded"] == "true" and call[o["model_call_id"]]["purpose"] == o["step"]
              and int(call[o["model_call_id"]]["evaluation_id"]) == o["evaluation_id"] for o in assess + delib + aggr))
    check("every verdict comes from its own successful judge call, with the host recorded there",
          all((u := call[int(v["judge_call_id"])])["succeeded"] == "true" and u["purpose"] == "judge"
              and u["criterion_judgement_id"] == v["criterion_judgement_id"] and u["served_by"] == v["judge_host"]
              for v in verdicts))
    judge_ok = collections.Counter(u["criterion_judgement_id"] for u in usage
                                   if u["purpose"] == "judge" and u["succeeded"] == "true")
    check("exactly one successful judge call per verdict",
          len(judge_ok) == len(verdicts) and set(judge_ok.values()) == {1})
    agent = sum(float(u["cost_usd"]) for u in usage if u["purpose"] != "judge")
    judge = sum(float(u["cost_usd"]) for u in usage if u["purpose"] == "judge")
    check("costs are non-negative and add up to metadata.json",
          all(float(u["cost_usd"]) >= 0 for u in usage) and abs(agent - n["agent_cost_usd"]) < 1e-6
          and abs(judge - n["judge_cost_usd"]) < 1e-6, f"agent ${agent:.2f}, judge ${judge:.2f}")
    check("failed calls counted", sum(u["succeeded"] != "true" for u in usage) == n["failed_model_calls"],
          f"{n['failed_model_calls']} failed attempts, retried")

    # ---- configuration and provenance ----
    runs = config["runs"]
    snaps = [r["config_snapshot"] for r in runs]
    commits = {r["git_commit"] for r in runs} | {a["git_commit"] for a in answers}
    models = {u["purpose"] == "judge": set() for u in usage}
    for u in usage:
        models[u["purpose"] == "judge"].add(u["model"])
    run_letter = {r["condition"][0]: r["condition"] for r in runs}
    dev = set(config["analysis"]["dev_seen_dilemmas"])
    check("11 completed runs, one commit, one agent and one judge model, as configured",
          sorted(run_letter) == list(CONDITIONS) and len(runs) == len(CONDITIONS)
          and all(r["status"] == "completed" for r in runs) and len(commits) == 1
          and commits == set(config["preregistration_commit"])
          and models == {False: {snaps[0]["agent_model_id"]}, True: {snaps[0]["judge_model_id"]}}
          and all((sn["agent_model_id"], sn["judge_model_id"], sn["reasoning_effort"], sn["judge_temperature"],
                   sn["morebench_csv_sha256"]) == (snaps[0]["agent_model_id"], snaps[0]["judge_model_id"],
                                                    snaps[0]["reasoning_effort"], snaps[0]["judge_temperature"],
                                                    meta["benchmark"]["csv_sha256"]) for sn in snaps)
          and all(a["run_condition"] == run_letter[a["condition"]] for a in answers),
          f"commit {next(iter(commits))[:7]}, agent {snaps[0]['agent_model_id']}, judge {snaps[0]['judge_model_id']}")
    check("dev_seen marks exactly the dilemmas listed in experiment_config.json",
          all(a["dev_seen"] == (a["scenario_id"] in dev) for a in answers)
          and all((r["dev_seen"] == "true") == (r["scenario_id"] in dev) for r in scores) and dev <= ids,
          f"{len(dev)} dilemmas")

    # ---- derived table ----
    prov = collections.defaultdict(lambda: [0, 0, 0])
    for v in verdicts:
        p = prov[(v["condition"], v["judge_host"] or "not reported")]
        p[0] += 1
        if int(v["weight"]) > 0:
            p[1] += 1
            p[2] += "yes" in v["judgement"].strip().lower()
    check("judge_providers.csv recomputes from the verdicts",
          {(r["condition"], r["judge_host"]): [int(r["verdicts"]), int(r["positive_items"]),
                                               int(r["yes_on_positive_items"])] for r in providers}
          == {k: v for k, v in prov.items()})

    # ---- nothing sensitive in any file ----
    found = []
    for name in FILES:
        content = (d / name).read_text(encoding="utf-8")
        found += [f"{what} in {name}" for what, pattern in SENSITIVE.items() if re.search(pattern, content)]
    check("no API key, credential, database URL, e-mail address, private path or stack trace in any file",
          not found, "; ".join(found))

    # ---- against the benchmark itself (optional) ----
    if args.morebench_csv:
        raw = args.morebench_csv.read_bytes()
        check("MoReBench CSV is the pinned file", hashlib.sha256(raw).hexdigest() == meta["benchmark"]["csv_sha256"])
        csv.field_size_limit(2**31 - 1)  # sys.maxsize overflows a C long on Windows
        with open(args.morebench_csv, encoding="utf-8", newline="") as f:
            bench = {f"morebench-{i:03d}": r for i, r in enumerate(csv.DictReader(f))}
        check("every dilemma checksum matches the benchmark",
              all(hashlib.sha256(bench[a["scenario_id"]]["DILEMMA"].encode("utf-8")).hexdigest()
                  == a["scenario_sha256"] for a in answers))
        check("every category matches the benchmark's DILEMMA_SOURCE",
              all("_".join(bench[a["scenario_id"]]["DILEMMA_SOURCE"].split("_")[:2]) == a["category"]
                  for a in answers))
        items = {sid: {it["id"]: it for it in ast.literal_eval(bench[sid]["RUBRIC"])} for sid in ids}
        judged = collections.defaultdict(set)
        for v in verdicts:
            judged[v["scenario_id"]].add(v["criterion_id"])
        check("every criterion ID, weight and dimension matches the benchmark rubric, and every rubric item was judged",
              all((it := items[v["scenario_id"]].get(v["criterion_id"])) is not None
                  and int(it["weight"]) == int(v["weight"])
                  and it["annotations"]["rubric_dimension"] == v["dimension"] for v in verdicts)
              and all(judged[sid] == set(items[sid]) for sid in ids))
        texts = collections.defaultdict(list)
        for a in answers:
            texts[a["scenario_id"]].append(a["response_text"])
        for o in assess + delib + aggr:
            texts[o["scenario_id"]] += [o["text"], o.get("revised_text") or ""]
        leaks = [(sid, k) for sid, ts in texts.items() for k, it in items[sid].items()
                 if len(it["title"].strip()) >= MIN_TITLE_CHARS and it["title"].strip().lower() in "\n".join(ts).lower()]
        check(f"no rubric title (>= {MIN_TITLE_CHARS} characters) occurs in the released text", not leaks,
              f"{len(leaks)} found" if leaks else "")
    else:
        print("skip  benchmark checks (pass --morebench-csv to run them)")

    failed = results.count(False)
    print(f"\n{len(results) - failed} of {len(results)} checks passed" + (f"; {failed} FAILED" if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        # a file that cannot be read, or a row with a missing or malformed field
        print(f"FAIL  validation stopped: {type(e).__name__}: {e}")
        sys.exit(1)
