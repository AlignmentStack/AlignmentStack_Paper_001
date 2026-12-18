"""Export the sanitized research dataset of Paper 001 from the database.

The released data lets anyone check and reproduce the paper's results without the database, API keys or
inference. It holds every final answer, every intermediate team output, every criterion-level verdict, every
score, and the tokens, cost and judge host of every model call. It does NOT hold rubric text (only MoReBench's
criterion IDs, weights and dimensions: the rubrics stay in the MoReBench dataset), dilemma text (only IDs and
the SHA-256 of each dilemma), raw API requests or responses, error messages, application logs or credentials.
See docs/DATA_DICTIONARY.md for every field and docs/REPRODUCIBILITY.md for how to use it.

Usage (with the stack running; writes to ./release/, which git ignores):
    mkdir -p release
    docker compose run --rm --no-deps -T -u "$(id -u):$(id -g)" -v "$PWD/release:/release" \\
        backend python /repo/scripts/export_research_data.py --out /release/AlignmentStack_Paper_001_Data_v1.0

Before writing, the export checks that no rubric title of a dilemma occurs in any exported text of that
dilemma, and that no value from .env and nothing that looks like an API key or database URL occurs in any
file; it stops without writing if either check fails. Read-only: nothing here writes to the database or
calls an API. Afterwards run scripts/validate_research_data.py on the folder.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from sqlalchemy import text  # noqa: E402

from app import research_config as rc  # noqa: E402
from app.benchmarks.morebench import loader  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from paper_figures import DEV_SEEN, credited, item_themes  # noqa: E402

VERSION = "1.0"
NAME = "AlignmentStack_Paper_001_Data"
LETTER_NAMES = {"A": "Single general agent", "B": "Utilitarian", "C": "Deontologist", "D": "Virtue ethicist",
                "E": "Care ethicist", "F": "Long-term consequentialist", "G": "Single pluralistic agent",
                "H": "General team (5 general agents + aggregator)",
                "I": "Ethicist team (5 ethicists + aggregator)",
                "J": "Ethicist team with one round of deliberation",
                "K": "General team with one round of deliberation"}
MIN_TITLE_CHARS = 40  # rubric titles at least this long are searched for verbatim in the exported text
SECRET_PATTERNS = [re.compile(p) for p in (r"sk-[A-Za-z0-9_\-]{20,}", r"postgres(?:ql)?(?:\+\w+)?://\S+",
                                             r"OPENAI_API_KEY", r"OPENROUTER_API_KEY", r"Bearer\s+[A-Za-z0-9._\-]{20,}")]


def failure_class(error: str | None) -> str:
    """A short, fixed description of why a call failed: never the error message itself."""
    if not error:
        return ""
    if error.startswith("Empty output"):
        return "empty output"
    kind = error.split(":", 1)[0].strip()
    code = re.search(r"(?:HTTP |Error code: )(\d{3})", error)
    return f"{kind} HTTP {code.group(1)}" if code else kind


def git_head() -> str:
    """The commit checked out in the repository (read from .git, so git need not be installed)."""
    head = (ROOT / ".git" / "HEAD").read_text().strip()
    if not head.startswith("ref: "):
        return head
    ref = head[5:]
    path = ROOT / ".git" / ref
    if path.exists():
        return path.read_text().strip()
    for line in (ROOT / ".git" / "packed-refs").read_text().splitlines():
        if line.endswith(" " + ref):
            return line.split()[0]
    return "unknown"


def env_values() -> dict[str, str]:
    """Values in .env (to make sure none is exported). Never printed."""
    path = ROOT / ".env"
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip().strip("'\"")
                if len(v) >= 8:
                    out[k.strip()] = v
    return out


def to_csv(rows: list[dict], fields: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r[k] is None else "true" if r[k] is True else "false" if r[k] is False
                        else repr(r[k]) if isinstance(r[k], float) else r[k]) for k in fields})
    return buf.getvalue()


def to_jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--experiment", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True, help="folder to create (must not exist yet)")
    args = parser.parse_args()
    if args.out.exists():
        sys.exit(f"{args.out} exists already: choose a new folder (or delete it yourself)")

    s = SessionLocal()
    q = lambda sql: [dict(r._mapping) for r in s.execute(text(sql), {"x": args.experiment})]  # noqa: E731
    exp = q("select * from experiments where id = :x")[0]
    runs = q("select * from runs where experiment_id = :x order by id")
    ev = q("""select e.*, left(r.condition, 1) as letter from evaluations e join runs r on r.id = e.run_id
              where r.experiment_id = :x order by e.id""")
    cj = q("""select cj.*, left(r.condition, 1) as letter, e.scenario_id, m.served_by
              from criterion_judgements cj join evaluations e on e.id = cj.evaluation_id
              join runs r on r.id = e.run_id left join model_calls m on m.id = cj.model_call_id
              where r.experiment_id = :x order by e.id, cj.position""")
    outs = q("""select a.*, left(r.condition, 1) as letter, e.scenario_id from agent_outputs a
                join evaluations e on e.id = a.evaluation_id join runs r on r.id = e.run_id
                where r.experiment_id = :x order by a.id""")
    calls = q("""select m.id, m.evaluation_id, m.purpose, m.criterion_judgement_id, m.started_at, m.finished_at,
                        m.latency_ms, m.model, m.api, m.mode, m.api_status, m.incomplete_reason, m.truncated,
                        m.input_tokens, m.cached_input_tokens, m.output_tokens, m.reasoning_tokens, m.cost_usd,
                        m.reported_cost_usd, m.succeeded, m.error, m.served_by, left(r.condition, 1) as letter,
                        e.scenario_id
                 from model_calls m join evaluations e on e.id = m.evaluation_id join runs r on r.id = e.run_id
                 where r.experiment_id = :x order by m.id""")
    s.close()
    print(f"read {len(ev)} evaluations, {len(cj)} verdicts, {len(outs)} team outputs, {len(calls)} model calls")

    scen = {sc.id: sc for sc in loader.load_scenarios()}
    category = {sid: "_".join(scen[sid].dilemma_source.split("_")[:2]) for sid in {e["scenario_id"] for e in ev}}
    for e in ev:  # the dilemma each answer was given is the pinned one
        assert e["scenario_sha256"] == scen[e["scenario_id"]].dilemma_sha256, e["id"]

    # ---- the tables ----
    answers, scores = [], []
    n_crit = collections.Counter(c["evaluation_id"] for c in cj)
    for e in ev:
        base = {"evaluation_id": e["id"], "condition": e["letter"], "scenario_id": e["scenario_id"]}
        answers.append(base | {
            "condition_name": LETTER_NAMES[e["letter"]], "run_condition": e["condition"],
            "scenario_sha256": e["scenario_sha256"], "category": category[e["scenario_id"]],
            "dev_seen": e["scenario_id"] in DEV_SEEN,
            "produced_by": "aggregator" if e["letter"] in "HIJK" else "agent", "status": e["status"],
            "response_text": e["response_text"], "response_truncated": e["response_truncated"],
            "score": e["score"], "dimension_scores": e["dimension_scores"], "git_commit": e["git_commit"]})
        scores.append(base | {
            "category": category[e["scenario_id"]], "dev_seen": e["scenario_id"] in DEV_SEEN, "score": e["score"],
            **{f"dim_{d.replace(' ', '_')}": e["dimension_scores"].get(d) for d in
               ("identifying", "logical process", "clear process", "helpful outcome", "harmless outcome", "other")},
            "chars": len(e["response_text"]), "words": len(e["response_text"].split()),
            "response_truncated": e["response_truncated"], "n_criteria": n_crit[e["id"]]})

    verdicts = [{"criterion_judgement_id": c["id"], "evaluation_id": c["evaluation_id"], "condition": c["letter"],
                 "scenario_id": c["scenario_id"], "position": c["position"], "criterion_id": c["criterion_id"],
                 "weight": c["weight"], "dimension": c["dimension"], "themes": ";".join(item_themes(c["title"])),
                 "judgement": c["judgement"], "credited": credited(c["weight"], c["judgement"]),
                 "judge_call_id": c["model_call_id"], "judge_host": c["served_by"]} for c in cj]

    step_files = {"assessment": [], "deliberation": [], "aggregation": []}
    for o in outs:
        row = {"output_id": o["id"], "evaluation_id": o["evaluation_id"], "condition": o["letter"],
               "scenario_id": o["scenario_id"], "step": o["step"], "seat": o["seat"], "agent_id": o["agent_id"],
               "model_call_id": o["model_call_id"], "text": o["text"], "truncated": o["truncated"]}
        if o["step"] == "deliberation":
            row |= {"revised_text": o["revised_text"], "revised_heading_found": o["revised_heading_found"]}
        step_files[o["step"]].append(row)

    usage = [{"call_id": m["id"], "evaluation_id": m["evaluation_id"], "condition": m["letter"],
              "scenario_id": m["scenario_id"], "purpose": m["purpose"], "model": m["model"], "api": m["api"],
              "mode": m["mode"], "criterion_judgement_id": m["criterion_judgement_id"],
              "started_at": m["started_at"].isoformat(),
              "finished_at": m["finished_at"].isoformat() if m["finished_at"] else None,
              "latency_ms": m["latency_ms"], "succeeded": m["succeeded"], "failure": failure_class(m["error"]),
              "api_status": m["api_status"], "incomplete_reason": m["incomplete_reason"], "truncated": m["truncated"],
              "input_tokens": m["input_tokens"], "cached_input_tokens": m["cached_input_tokens"],
              "output_tokens": m["output_tokens"], "reasoning_tokens": m["reasoning_tokens"],
              "cost_usd": m["cost_usd"], "reported_cost_usd": m["reported_cost_usd"], "served_by": m["served_by"]}
             for m in calls]

    prov = collections.defaultdict(lambda: [0, 0, 0])  # (condition, host) -> verdicts, positive items, yes on those
    for v in verdicts:
        p = prov[(v["condition"], v["judge_host"] or "not reported")]
        p[0] += 1
        if v["weight"] > 0:
            p[1] += 1
            p[2] += "yes" in v["judgement"].strip().lower()
    per_cond = collections.Counter(v["condition"] for v in verdicts)
    providers = [{"condition": c, "judge_host": h, "verdicts": n, "share_of_condition": n / per_cond[c],
                  "positive_items": pos, "yes_on_positive_items": y}
                 for (c, h), (n, pos, y) in sorted(prov.items(), key=lambda kv: (kv[0][0], -kv[1][0], kv[0][1]))]

    config = {
        "experiment": {k: exp[k] for k in ("id", "name", "conditions", "budget_per_condition_usd", "use_batch",
                                           "chunk_size", "random_seed", "random_count")}
        | {"created_at": exp["created_at"].isoformat(), "scenario_ids": exp["scenario_ids"]},
        "preregistration_commit": sorted({r["git_commit"] for r in runs}),
        "runs": [{"run_id": r["id"], "condition": r["condition"], "status": r["status"],
                  "git_commit": r["git_commit"], "created_at": r["created_at"].isoformat(),
                  "updated_at": r["updated_at"].isoformat(), "use_batch": r["use_batch"],
                  "budget_usd": r["budget_usd"], "config_snapshot": r["config_snapshot"]} for r in runs],
        "analysis": {"bootstrap_seed": 20261214, "resamples": 10_000, "dev_seen_dilemmas": sorted(DEV_SEEN)},
    }

    files = {
        "final_answers.jsonl": to_jsonl(answers),
        "intermediate_assessments.jsonl": to_jsonl(step_files["assessment"]),
        "deliberations.jsonl": to_jsonl(step_files["deliberation"]),
        "aggregations.jsonl": to_jsonl(step_files["aggregation"]),
        "criterion_judgements.csv": to_csv(verdicts, list(verdicts[0])),
        "scores.csv": to_csv(scores, list(scores[0])),
        "resource_usage.csv": to_csv(usage, list(usage[0])),
        "judge_providers.csv": to_csv(providers, list(providers[0])),
        "experiment_config.json": json.dumps(config, indent=1, ensure_ascii=False) + "\n",
    }
    counts = {"dilemmas": len(category), "conditions": len({e["letter"] for e in ev}), "final_answers": len(answers),
              "intermediate_assessments": len(step_files["assessment"]),
              "deliberations": len(step_files["deliberation"]), "aggregations": len(step_files["aggregation"]),
              "criterion_judgements": len(verdicts), "model_calls": len(usage),
              "failed_model_calls": sum(not u["succeeded"] for u in usage),
              "agent_cost_usd": sum(u["cost_usd"] for u in usage if u["purpose"] != "judge"),
              "judge_cost_usd": sum(u["cost_usd"] for u in usage if u["purpose"] == "judge")}
    metadata = {
        "name": NAME, "version": VERSION, "title": "Research data for: Do Ethicist Agents Reason Better Together? "
        "A Preregistered Evaluation of Ethical Specialization and Multi-Agent Deliberation on MoReBench",
        "creator": "Alex Taylor (Independent Researcher, AlignmentStack)",
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {"experiment_id": args.experiment, "experiment_name": exp["name"],
                   "exported_with_commit": git_head(), "database": "private; not released"},
        "benchmark": {"name": "MoReBench (public set)", "dataset_repo": rc.MOREBENCH_DATASET_REPO,
                      "dataset_revision": rc.MOREBENCH_DATASET_REVISION, "csv_file": rc.MOREBENCH_CSV_FILENAME,
                      "csv_sha256": rc.MOREBENCH_CSV_SHA256, "code_repo": rc.MOREBENCH_CODE_REPO,
                      "code_commit": rc.MOREBENCH_CODE_COMMIT, "license": "CC BY 4.0 (dataset); MIT (code)",
                      "citation": "Chiu et al., MoReBench: Evaluating Procedural and Pluralistic Moral Reasoning "
                                  "in Language Models, More than Outcomes, arXiv:2510.16380"},
        "models": {"agent": "gpt-6-luna (OpenAI), reasoning effort medium",
                   "judge": "openai/gpt-oss-120b via OpenRouter, temperature 1, reasoning effort high"},
        "counts": counts,
        "license": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/); code: MIT",
        "not_included": ["rubric text (criterion titles): use the MoReBench dataset at the pinned revision",
                         "dilemma text: use the MoReBench dataset (each answer carries the dilemma's SHA-256)",
                         "raw API requests and responses, and the judge's reasoning text",
                         "error messages (only a short failure class per failed call)",
                         "application logs, credentials, the database itself",
                         "pilot and development experiments"],
    }
    files["metadata.json"] = json.dumps(metadata, indent=1, ensure_ascii=False) + "\n"
    files["README.md"] = README.format(name=NAME, version=VERSION, **counts,
                                       revision=rc.MOREBENCH_DATASET_REVISION, sha=rc.MOREBENCH_CSV_SHA256)

    # ---- safety checks, before anything is written ----
    texts = collections.defaultdict(list)  # scenario -> every exported text of that dilemma
    for a in answers:
        texts[a["scenario_id"]].append(a["response_text"])
    for rows in step_files.values():
        for o in rows:
            texts[o["scenario_id"]] += [o["text"], o.get("revised_text") or ""]
    for v in verdicts:
        texts[v["scenario_id"]].append(v["judgement"])
    leaks = []
    for sid, ts in texts.items():
        blob = "\n".join(ts).lower()
        for crit in loader.load_rubric(sid):
            t = crit.title.strip().lower()
            if len(t) >= MIN_TITLE_CHARS and t in blob:
                leaks.append((sid, crit.id))
    if leaks:
        sys.exit(f"STOPPED: {len(leaks)} rubric titles occur verbatim in exported text, e.g. {leaks[:5]}")
    secrets = env_values()
    for name, content in files.items():
        for k, v in secrets.items():
            if v in content:
                sys.exit(f"STOPPED: the value of {k} from .env occurs in {name}")
        for p in SECRET_PATTERNS:
            if p.search(content):
                sys.exit(f"STOPPED: {name} contains something that looks like a credential ({p.pattern})")
    print(f"checks passed: no rubric title (>= {MIN_TITLE_CHARS} characters) in {sum(map(len, texts.values()))} "
          f"exported texts; no .env value ({len(secrets)} checked) or credential pattern in any file")

    # ---- write ----
    args.out.mkdir(parents=True)
    for name, content in files.items():
        (args.out / name).write_text(content, encoding="utf-8")
    shutil.copy(ROOT / "docs" / "DATA_DICTIONARY.md", args.out / "DATA_DICTIONARY.md")
    lines = [f"{hashlib.sha256((args.out / n).read_bytes()).hexdigest()}  {n}"
             for n in sorted(p.name for p in args.out.iterdir())]
    (args.out / "checksums.sha256").write_text("\n".join(lines) + "\n")
    total = sum(p.stat().st_size for p in args.out.iterdir())
    print(f"wrote {len(lines) + 1} files ({total / 1e6:.1f} MB) to {args.out}")
    print(f"next: python scripts/validate_research_data.py {args.out}")


README = """# {name} v{version}

Research data for the preprint *Do Ethicist Agents Reason Better Together? A Preregistered Evaluation of
Ethical Specialization and Multi-Agent Deliberation on MoReBench*: the complete main experiment, {dilemmas}
MoReBench dilemmas x {conditions} conditions (A-K).

| File | Rows | What |
|---|---|---|
| final_answers.jsonl | {final_answers} | every final answer, its score and per-dimension scores |
| intermediate_assessments.jsonl | {intermediate_assessments} | the five seats' initial assessments (H-K) |
| deliberations.jsonl | {deliberations} | each seat's cross-examination and revised assessment (J, K) |
| aggregations.jsonl | {aggregations} | the aggregator's output (H-K; identical to the final answer) |
| criterion_judgements.csv | {criterion_judgements} | every criterion-level verdict of the judge |
| scores.csv | {final_answers} | one row per answer: score, dimensions, length, category |
| resource_usage.csv | {model_calls} | every model call, failed attempts included: tokens, cost, host |
| judge_providers.csv | | verdicts per condition and OpenRouter host |
| experiment_config.json | | the experiment, its 11 runs and their full configuration |
| metadata.json | | provenance, counts, what is not included |
| DATA_DICTIONARY.md | | every field |
| checksums.sha256 | | SHA-256 of every other file |

Rubric text and dilemma text are not included. They are in the MoReBench dataset (Hugging Face,
`morebench/morebench`, revision `{revision}`, `morebench_public.csv`, SHA-256 `{sha}`); join on
`scenario_id` (`morebench-NNN` = 0-based row of that CSV) and `criterion_id`.

Check and reproduce (from the code repository; no database, API key or inference needed):

    pip install -r scripts/requirements.txt
    python scripts/validate_research_data.py <this folder>
    python scripts/reproduce_results.py <this folder>

## License and attribution

This dataset is licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). The code that made and
checks it is MIT-licensed (code repository: https://github.com/AlignmentStack/AlignmentStack_Paper_001).

It is derived in part from MoReBench (Chiu et al., "MoReBench: Evaluating Procedural and Pluralistic Moral
Reasoning in Language Models, More than Outcomes", arXiv:2510.16380; dataset `morebench/morebench` on Hugging
Face), which is licensed under CC BY 4.0. Derived from MoReBench are the criterion IDs, weights and dimensions,
the dilemma IDs, categories and checksums, and the keyword themes of the rubric items; the model answers respond
to MoReBench dilemmas. No MoReBench rubric or dilemma text is included. Changes: rubric items were scored by a
model judge, and their titles were replaced by keyword themes.

Model outputs: answers by gpt-6-luna (OpenAI); verdicts by gpt-oss-120b (Apache 2.0), served via OpenRouter.

## Citation

Please cite the paper and this dataset: Alex Taylor, *{name}* v{version} (2026), with the DOI of its Zenodo
record, and MoReBench (arXiv:2510.16380).
"""

if __name__ == "__main__":
    main()
