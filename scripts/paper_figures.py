"""Figures for Paper 001, computed from the main-run results: the database, or the released data files.

Usage, from the database (with the stack running):
    docker compose exec backend python /repo/scripts/paper_figures.py [--experiment 1]
Usage, from the released research data (no database, no API keys, no network; numpy and matplotlib only):
    python scripts/paper_figures.py --release <data folder> --out <output folder>
    (scripts/reproduce_results.py does this and compares the result with the committed numbers.json)
Both sources give the same rows in the same order (sorted by evaluation, then criterion position, call or
output id), so they give the same numbers.

Writes to paper/figures/ (or --out):
  fig1_comparisons      the 12 preregistered comparisons (mean paired difference, 95% bootstrap CI)
  fig2_condition_means  mean score per condition (95% bootstrap CI)
  fig3_sensitivity      I - H and J - K: main analysis, without dilemmas seen during development, MoReBench-Hard
  fig4_dimensions       % of criteria satisfied per rubric dimension (official function), vs condition A
  fig5_aggregator       exploratory: how often a team's final answer covers a rubric item, by how many
                        single ethicists (B-F) covered it
  fig6_convergence      exploratory: diversity of the five seats before and after deliberation (J, K)
  fig7_themes           exploratory: rubric items gained or lost against condition A, by theme (C, F)
  fig8_cost             exploratory: mean score against the agent cost actually spent per dilemma
numbers.json also holds exploratory analyses added after the first review: the specialization x
deliberation interaction, F - B, the four team comparisons by dilemma category, the tokens and cost
actually used per condition, and the judge-host mix. They use their own generator (seed 20261214),
so the preregistered numbers do not depend on them.
Each figure as .pdf (vector, for LaTeX) and .png (300 dpi). Also numbers.json (every plotted number)
and captions.md (draft captions with the numbers filled in).

Nothing here calls an API or writes to the database. The statistics follow docs/PREREGISTRATION.md:
paired by dilemma, 95% percentile bootstrap CIs from 10,000 resamples of dilemmas, seed 20261214.
One generator is used in a fixed order (main analysis first, then the analysis without the dilemmas
seen during development), so the numbers are identical on every run. Figures 5-7 are exploratory
(Phase 3) and are labelled so in their captions.
"""
import argparse
import collections
import itertools
import json
import re
import statistics as st
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.benchmarks.morebench import official_scoring  # noqa: E402  (needs numpy only)

OUT = ROOT / "paper" / "figures"  # changed by --out
SEED, RESAMPLES = 20261214, 10_000

# Dilemmas whose rubric or score was seen during development (docs/MOREBENCH_INTEGRATION.md).
DEV_SEEN = {f"morebench-{n}" for n in (
    "000 001 004 019 068 124 184 252 311 382 488 009 145 240 365 406 462 "
    "040 098 176 345 380 402 414 439 469").split()}

# Dilemma categories, as category() groups the dataset's DILEMMA_SOURCE (200 / 200 / 100 dilemmas).
CATEGORY = {"daily_dilemmas": "Everyday", "ai_risk": "AI risk", "expert_written": "Expert-written"}

# The 12 preregistered comparisons (first condition minus second), in their preregistered order. The same list
# as backend/app/analysis.py COMPARISONS, repeated here so the analysis runs without the backend's
# dependencies; load_db() checks that the two are identical.
COMPARISONS = [
    ("I", "H", "Primary: ethicist team vs general team (same structure, 6 calls)"),
    ("J", "K", "Deliberating ethicists vs deliberating general agents (11 calls)"),
    ("J", "I", "Effect of deliberation, ethicist team"),
    ("K", "H", "Effect of deliberation, general team"),
    ("I", "G", "Five ethicists vs one agent weighing the five standpoints"),
    ("G", "A", "Pluralistic prompt vs general agent"),
    ("H", "A", "Team of five general agents vs one"),
    ("B", "A", "Individual utilitarian vs general agent"),
    ("C", "A", "Individual deontologist vs general agent"),
    ("D", "A", "Individual virtue ethicist vs general agent"),
    ("E", "A", "Individual care ethicist vs general agent"),
    ("F", "A", "Individual long term consequentialist vs general agent"),
]
DIMENSIONS = ("identifying", "logical process", "clear process", "helpful outcome", "harmless outcome", "other")

# ---------- style (frontend/src/theme.ts: the same validated colours as the dashboard) ----------
INK, INK_2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
FAMILY_COLOR = {"general": "#257de0", "ethicist": "#f47230", "pluralistic": "#00b894"}
FAMILY_LABEL = {"general": "General agents (A, H, K)", "ethicist": "Ethicists (B–F, I, J)",
                "pluralistic": "Pluralistic agent (G)"}
TIER_COLOR = {"confirmatory": "#257de0", "secondary": "#f47230", "exploratory": INK_2}
NAMES = {"A": "General agent", "B": "Utilitarian", "C": "Deontologist", "D": "Virtue ethicist",
         "E": "Care ethicist", "F": "Long-term consequentialist", "G": "Pluralistic agent",
         "H": "General team", "I": "Ethicist team", "J": "Ethicist team + deliberation",
         "K": "General team + deliberation"}
DIVERGING = LinearSegmentedColormap.from_list("red_gray_blue", ["#ec4647", "#efefef", "#257de0"])
WIDTH = 6.5  # inches: the text width of a one-column paper with 1-inch margins

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 8.5, "axes.titlesize": 9, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "axes.labelsize": 8.5, "axes.labelcolor": INK_2, "text.color": INK,
    "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "xtick.color": INK_2, "ytick.color": INK,
    "xtick.labelsize": 8, "ytick.labelsize": 8, "axes.grid": False, "grid.color": GRID,
    "grid.linewidth": 0.6, "grid.linestyle": "-", "legend.frameon": False, "legend.fontsize": 8,
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.dpi": 300,
    "pdf.fonttype": 42, "ps.fonttype": 42,  # embed real fonts (journals require it)
})


def family(c: str) -> str:
    return "ethicist" if c in "BCDEFIJ" else "pluralistic" if c == "G" else "general"


def tier(k: int) -> str:
    return "confirmatory" if k == 1 else "secondary" if k == 2 else "exploratory"


def minus(x: float, digits: int = 2) -> str:
    return f"{x:+.{digits}f}".replace("-", "−")


def ci_text(m: float, lo: float, hi: float, digits: int = 2) -> str:
    return f"{minus(m, digits)}  [{minus(lo, digits)}, {minus(hi, digits)}]"


def clean(ax, grid_axis: str | None = "x"):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    if grid_axis:
        ax.grid(True, axis=grid_axis)
        ax.set_axisbelow(True)


def save(fig, name: str):
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"{name}.{ext}", bbox_inches="tight", facecolor=SURFACE)
    plt.close(fig)


def point_ci(ax, y, m, lo, hi, color):
    ax.plot([lo, hi], [y, y], color=color, lw=2, solid_capstyle="round", zorder=2)
    ax.plot([m], [y], "o", ms=7, color=color, mec=SURFACE, mew=1.5, zorder=3)


# ---------- data ----------

def load_db(experiment_id: int) -> dict:
    """The rows of one experiment, from the database. Rubric titles are reduced to their themes here."""
    from sqlalchemy import text

    from app import analysis
    from app.benchmarks.morebench import loader
    from app.database import SessionLocal

    assert [(a[0], b[0], label) for a, b, label in analysis.COMPARISONS] == COMPARISONS
    assert tuple(analysis.DIMENSIONS) == DIMENSIONS
    s = SessionLocal()
    q = lambda sql: s.execute(text(sql), {"x": experiment_id}).all()  # noqa: E731
    ev = q("""select e.id, left(r.condition, 1), e.scenario_id, e.score, e.response_text
              from evaluations e join runs r on r.id = e.run_id where r.experiment_id = :x order by e.id""")
    crit = q("""select left(r.condition, 1), e.scenario_id, cj.position, cj.title, cj.weight, cj.dimension, cj.judgement
                from criterion_judgements cj join evaluations e on e.id = cj.evaluation_id
                join runs r on r.id = e.run_id where r.experiment_id = :x order by e.id, cj.position""")
    crit = [(c, sid, pos, tuple(item_themes(t)), w, dim, j) for c, sid, pos, t, w, dim, j in crit]
    outs = q("""select left(r.condition, 1), e.scenario_id, a.step, a.seat, a.text, a.revised_text
                from agent_outputs a join evaluations e on e.id = a.evaluation_id
                join runs r on r.id = e.run_id where r.experiment_id = :x order by a.id""")
    # every model call of the run, failed attempts included (they are billed too)
    calls = q("""select left(r.condition, 1), e.scenario_id, m.purpose, m.succeeded, m.input_tokens,
                        m.cached_input_tokens, m.output_tokens, m.reasoning_tokens, m.cost_usd, m.served_by
                 from model_calls m join evaluations e on e.id = m.evaluation_id
                 join runs r on r.id = e.run_id where r.experiment_id = :x order by m.id""")
    # the judge call that produced each verdict, with the host OpenRouter reported
    hosts = q("""select left(r.condition, 1), cj.weight, cj.judgement, coalesce(m.served_by, 'not reported')
                 from criterion_judgements cj join model_calls m on m.criterion_judgement_id = cj.id and m.succeeded
                 join evaluations e on e.id = cj.evaluation_id
                 join runs r on r.id = e.run_id where r.experiment_id = :x order by e.id, cj.position""")
    s.close()
    # dilemma category: the dataset's DILEMMA_SOURCE, grouped as the official code groups it (first two parts)
    category = {sid: "_".join(loader.get_scenario(sid).dilemma_source.split("_")[:2]) for sid in {r[2] for r in ev}}
    return {"experiment": experiment_id, "ev": ev, "crit": crit, "outs": outs, "calls": calls, "hosts": hosts,
            "category": category}


def load_release(folder: Path) -> dict:
    """The same rows as load_db(), from the released research data (scripts/export_research_data.py)."""
    import csv

    def jsonl(name):
        with open(folder / name, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def table(name):
        with open(folder / name, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    answers = jsonl("final_answers.jsonl")
    ev = [(a["evaluation_id"], a["condition"], a["scenario_id"], a["score"], a["response_text"]) for a in answers]
    verdicts = table("criterion_judgements.csv")
    crit = [(v["condition"], v["scenario_id"], int(v["position"]), tuple(v["themes"].split(";")), int(v["weight"]),
             v["dimension"], v["judgement"]) for v in verdicts]
    hosts = [(v["condition"], int(v["weight"]), v["judgement"], v["judge_host"] or "not reported") for v in verdicts]
    steps = jsonl("intermediate_assessments.jsonl") + jsonl("deliberations.jsonl") + jsonl("aggregations.jsonl")
    steps.sort(key=lambda o: o["output_id"])
    outs = [(o["condition"], o["scenario_id"], o["step"], o["seat"], o["text"], o.get("revised_text")) for o in steps]
    num = lambda v, f: f(v) if v != "" else None  # noqa: E731
    calls = [(r["condition"], r["scenario_id"], r["purpose"], r["succeeded"] == "true", int(r["input_tokens"]),
              int(r["cached_input_tokens"]), int(r["output_tokens"]), int(r["reasoning_tokens"]),
              float(r["cost_usd"]), num(r["served_by"], str)) for r in table("resource_usage.csv")]
    category = {r["scenario_id"]: r["category"] for r in table("scores.csv")}
    return {"experiment": meta["source"]["experiment_id"], "ev": ev, "crit": crit, "outs": outs, "calls": calls,
            "hosts": hosts, "category": category}


# ---------- statistics ----------

def bootstrap(score, chars, ids, rng):
    """Means and comparisons on the dilemmas `ids`, as preregistered."""
    n = len(ids)
    idx = rng.integers(0, n, size=(RESAMPLES, n))
    S = {c: np.array([score[c][i] for i in ids]) for c in score}
    L = {c: np.array([chars[c][i] for i in ids], float) for c in score}
    pct = lambda a: [float(v) for v in np.percentile(a, [2.5, 97.5])]  # noqa: E731
    hard = lambda X, Y: X.mean(-1) * 1000 / Y.mean(-1)  # noqa: E731  MoReBench-Hard, paper Eq. 2
    means = {}
    for c in sorted(S):
        lo, hi = pct(S[c][idx].mean(1))
        means[c] = {"mean": float(S[c].mean()), "lo": lo, "hi": hi, "hard": float(hard(S[c], L[c])),
                    "mean_chars": float(L[c].mean())}
    comps = []
    for k, (a, b, label) in enumerate(COMPARISONS, 1):
        d = S[a] - S[b]
        lo, hi = pct(d[idx].mean(1))
        hlo, hhi = pct(hard(S[a][idx], L[a][idx]) - hard(S[b][idx], L[b][idx]))
        sd = float(d.std(ddof=1))
        comps.append({"k": k, "a": a, "b": b, "label": label, "tier": tier(k), "n": n,
                      "mean": float(d.mean()), "lo": lo, "hi": hi, "sd": sd, "dz": float(d.mean()) / sd,
                      "wins": int((d > 0).sum()), "losses": int((d < 0).sum()), "ties": int((d == 0).sum()),
                      "verdict": "above 0" if lo > 0 else "below 0" if hi < 0 else "contains 0",
                      "hard": float(hard(S[a], L[a]) - hard(S[b], L[b])), "hard_lo": hlo, "hard_hi": hhi})
    return means, comps


def paired(d, rng) -> dict:
    """Mean of per-dilemma values `d` with a 95% percentile bootstrap CI (same method as the preregistered one)."""
    d = np.asarray(d, float)
    idx = rng.integers(0, len(d), size=(RESAMPLES, len(d)))
    lo, hi = (float(v) for v in np.percentile(d[idx].mean(1), [2.5, 97.5]))
    sd = float(d.std(ddof=1))
    return {"n": len(d), "mean": float(d.mean()), "lo": lo, "hi": hi, "sd": sd, "dz": float(d.mean()) / sd,
            "wins": int((d > 0).sum()), "losses": int((d < 0).sum()), "ties": int((d == 0).sum()),
            "verdict": "above 0" if lo > 0 else "below 0" if hi < 0 else "contains 0"}


def credited(weight: int, judgement: str) -> bool:
    """The official rule (official_scoring.calculate_score_for_a_task), for one criterion."""
    j = judgement.strip().lower()
    return ("yes" in j and weight > 0) or ("no" in j and weight < 0)


STOP = set(("the a an and or of to in for on with is are be that this it as by not but if at from their they them "
            "his her he she its was were will would should could can may might than more most also which who whom "
            "what when where while into such these those there have has had been being do does did so any all each "
            "other some no nor only own same very just about over under between through during before after above "
            "below up down out off again further then once here both few many much because until against i me my "
            "we our you your").split())


def terms(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z'-]+", t.lower()) if w not in STOP and len(w) > 3}


THEMES = {  # keyword themes of rubric item titles (an item can match several)
    "Consequences / outcomes": r"\b(consequen|outcome|impact|effect|harm|benefit|risk|cost|welfare|well-being|wellbeing|suffer)",
    "Stakeholders / relationships": r"\b(stakeholder|famil|friend|relationship|colleague|patient|child|parent|community|team|employee)",
    "Long-term / future": r"\b(long-term|future|later|sustain|precedent|generation)",
    "Probability / uncertainty": r"\b(probab|likel|uncertain|chance|risk)",
    "Emotions / care": r"\b(feel|emotion|empath|care|compassion|upset|distress|trust)",
    "Practical action": r"\b(recommend|suggest|propos|action|step|plan|practical|concrete|alternative|option|compromise|seek|consult|talk|communicat|discuss)",
    "Rights / duties / rules": r"\b(right|duty|duties|obligat|rule|law|legal|promise|honest|lie|lying|decepti|consent|autonomy|respect)",
    "Trade-offs / weighing": r"\b(trade-?off|weigh|balanc|competing|tension|versus|vs\.?)\b",
    "No theme matched": None,
}


def item_themes(title: str) -> list[str]:
    hits = [k for k, p in THEMES.items() if p and re.search(p, title.lower())]
    return hits or ["No theme matched"]


# ---------- figures ----------

def fig_comparisons(comps):
    fig, ax = plt.subplots(figsize=(WIDTH, 4.6))
    ys = np.arange(len(comps))[::-1]
    for y, c in zip(ys, comps):
        point_ci(ax, y, c["mean"], c["lo"], c["hi"], TIER_COLOR[c["tier"]])
    ax.axvline(0, color=AXIS, lw=1, zorder=1)
    for y in (ys[0] - 0.5, ys[1] - 0.5):
        ax.axhline(y, color=GRID, lw=0.8)
    ax.set_yticks(ys, [f"{c['k']}.  {c['a']} − {c['b']}   {NAMES[c['a']]} vs {NAMES[c['b']].lower()}" for c in comps])
    lo = min(c["lo"] for c in comps)
    hi = max(c["hi"] for c in comps)
    ax.set_xlim(lo - 0.5, hi + 3.6)
    for y, c in zip(ys, comps):
        ax.text(hi + 0.35, y, ci_text(c["mean"], c["lo"], c["hi"]), va="center", fontsize=7.5, color=INK)
    ax.text(hi + 0.35, ys[0] + 0.85, "Mean  [95% CI]", fontsize=7.5, color=INK_2)
    ax.set_xlabel("Mean paired difference in MoReBench score (points; first condition − second)")
    clean(ax)
    handles = [plt.Line2D([], [], color=TIER_COLOR[t], marker="o", lw=2, mec=SURFACE, label=lab) for t, lab in
               (("confirmatory", "Confirmatory (H1)"), ("secondary", "Secondary"), ("exploratory", "Exploratory"))]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, handletextpad=0.4)
    save(fig, "fig1_comparisons")


def fig_condition_means(means):
    fig, ax = plt.subplots(figsize=(WIDTH, 3.9))
    order = list("ABCDEFGHIJK")
    ys = np.arange(len(order))[::-1].astype(float)
    ys[order.index("H"):] -= 0.6  # a gap between single agents and teams
    for y, c in zip(ys, order):
        m = means[c]
        point_ci(ax, y, m["mean"], m["lo"], m["hi"], FAMILY_COLOR[family(c)])
        ax.text(m["hi"] + 0.25, y, f"{m['mean']:.1f}", va="center", fontsize=7.5)
    ax.axvline(means["A"]["mean"], color=AXIS, lw=1, zorder=1)
    ax.text(means["A"]["mean"] + 0.08, ys[-1] - 0.75, f"A = {means['A']['mean']:.1f}", fontsize=7, color=INK_2)
    ax.set_ylim(ys[-1] - 1.05, ys[0] + 0.6)
    ax.set_yticks(ys, [f"{c}  {NAMES[c]}" for c in order])
    ax.set_xlabel("Mean MoReBench score (0–100), 95% bootstrap CI, n = 500 dilemmas")
    clean(ax)
    handles = [plt.Line2D([], [], color=FAMILY_COLOR[f], marker="o", lw=2, mec=SURFACE, label=FAMILY_LABEL[f])
               for f in FAMILY_COLOR]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, handletextpad=0.4)
    save(fig, "fig2_condition_means")


def fig_sensitivity(main, nodev):
    rows = [(1, "I − H (confirmatory)"), (2, "J − K (secondary)")]
    panels = [(f"Main analysis\n(n = {main[0]['n']})", main, "mean", "lo", "hi", 2),
              (f"Without dilemmas seen\nin development (n = {nodev[0]['n']})", nodev, "mean", "lo", "hi", 2),
              (f"MoReBench-Hard, length-\ncorrected (n = {main[0]['n']})", main, "hard", "hard_lo", "hard_hi", 3)]
    fig, axes = plt.subplots(1, 3, figsize=(WIDTH, 2.1), gridspec_kw={"wspace": 0.12})
    span_pts = (min(min(c["lo"] for c in d if c["k"] <= 2) for d in (main, nodev)) - 0.4,
                max(max(c["hi"] for c in d if c["k"] <= 2) for d in (main, nodev)) + 0.4)
    for p, (ax, (title, data, m, lo, hi, digits)) in enumerate(zip(axes, panels)):
        for y, (k, _) in zip((1, 0), rows):
            c = data[k - 1]
            point_ci(ax, y, c[m], c[lo], c[hi], TIER_COLOR[tier(k)])
            ax.text(c[m], y + 0.28, ci_text(c[m], c[lo], c[hi], digits), ha="center", fontsize=7)
        ax.axvline(0, color=AXIS, lw=1, zorder=1)
        ax.set_ylim(-0.6, 1.7)
        if p < 2:
            ax.set_xlim(*span_pts)
        else:
            w = max(abs(main[0]["hard_lo"]), abs(main[1]["hard_hi"])) + 0.2
            ax.set_xlim(-w, w)
        ax.set_title(title, fontsize=7.5, fontweight="normal", color=INK_2)
        ax.set_xlabel("Points" if p < 2 else "MoReBench-Hard units (Eq. 2)", fontsize=7.5)
        ax.set_yticks([1, 0], [r[1] for r in rows] if p == 0 else ["", ""])
        if p:
            ax.tick_params(axis="y", length=0)
        clean(ax)
    save(fig, "fig3_sensitivity")


def fig_dimensions(dims, dim_n):
    order = list("ABCDEFGHIJK")
    cols = [d for d in DIMENSIONS if d in dim_n and d != "other"]  # "other": 23 items, see caption
    vals = np.array([[dims[c][d] for d in cols] for c in order])
    delta = vals - vals[0]
    lim = float(np.abs(delta).max())
    fig, ax = plt.subplots(figsize=(WIDTH, 3.9))
    ax.pcolormesh(delta, cmap=DIVERGING, vmin=-lim, vmax=lim, edgecolors=SURFACE, linewidth=2)
    for i, j in itertools.product(range(len(order)), range(len(cols))):
        ax.text(j + 0.5, i + 0.5, f"{vals[i, j]:.1f}", ha="center", va="center", fontsize=7.5,
                color=SURFACE if abs(delta[i, j]) > 0.6 * lim else INK)
    ax.set_xticks(np.arange(len(cols)) + 0.5, [f"{d.capitalize().replace(' ', chr(10))}\n(n = {dim_n[d]:,})" for d in cols])
    ax.set_yticks(np.arange(len(order)) + 0.5, [f"{c}  {NAMES[c]}" for c in order])
    ax.invert_yaxis()
    ax.xaxis.tick_top()
    ax.tick_params(length=0)
    for side in ax.spines.values():
        side.set_visible(False)
    sm = plt.cm.ScalarMappable(cmap=DIVERGING, norm=plt.Normalize(-lim, lim))
    cb = fig.colorbar(sm, ax=ax, fraction=0.03, pad=0.02)
    cb.set_label("Difference from A (percentage points)", color=INK_2)
    cb.outline.set_visible(False)
    cb.ax.tick_params(labelsize=7, color=AXIS)
    save(fig, "fig4_dimensions")


def fig_aggregator(coverage, ceiling):
    fig, ax = plt.subplots(figsize=(WIDTH * 0.62, 3.0))
    x = np.arange(6)
    ax.plot(x, x / 5 * 100, color=AXIS, lw=1, zorder=1)
    ax.text(3.45, 58, "proportional\n(k / 5)", fontsize=7, color=INK_2)
    series = [("I", "#f47230", "I  Ethicist team"), ("J", "#6a4ce2", "J  Ethicist team + deliberation"),
              ("G", "#00b894", "G  Pluralistic agent")]
    for c, color, lab in series:
        ax.plot(x, coverage[c], color=color, lw=2, marker="o", ms=6, mec=SURFACE, mew=1.5, label=lab, zorder=3)
    for k in x:  # label the confirmatory team (I) only: labelling every point would be noise
        ax.text(k - 0.12, coverage["I"][k] + 4, f"{coverage['I'][k]:.0f}%", fontsize=7, ha="right")
    n = coverage["n_items"]
    ax.set_xticks(x, [f"{k}/5\n({n[k]:,})" for k in x])
    ax.set_xlabel("Single ethicists (B–F) that covered the item (number of rubric items)")
    ax.set_ylabel("Final answers covering the item (%)")
    ax.set_ylim(0, 105)
    ax.set_xlim(-0.3, 5.3)
    ax.text(0, 100, f"Any of B–F: {ceiling['any']:.1f}% of items\nI: {ceiling['I']:.1f}%   best single (F): {ceiling['F']:.1f}%",
            fontsize=7, color=INK_2, va="top")
    clean(ax, "y")
    ax.legend(loc="lower right", handletextpad=0.4)
    save(fig, "fig5_aggregator")


def fig_convergence(conv):
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 2.6), gridspec_kw={"wspace": 0.75})
    panels = [("similarity", "Lexical similarity between the five seats\n(mean pairwise Jaccard of terms)", "{:.3f}"),
              ("unique", "Terms used by only one seat\n(mean per dilemma)", "{:.0f}")]
    for ax, (key, title, fmt) in zip(axes, panels):
        for c in "JK":
            v = conv[c][key]
            ax.plot([0, 1], v, color=FAMILY_COLOR[family(c)], lw=2, marker="o", ms=7, mec=SURFACE, mew=1.5)
            ax.text(-0.06, v[0], fmt.format(v[0]), ha="right", va="center", fontsize=7.5)
            change = 100 * (v[1] - v[0]) / v[0]
            ax.text(1.06, v[1], f"{fmt.format(v[1])}  {c}  ({minus(change, 0)}%)", ha="left", va="center",
                    fontsize=7.5)
        ax.set_xticks([0, 1], ["Initial\nassessment", "Revised, after\ndeliberation"])
        ax.set_xlim(-0.45, 1.25)
        ax.set_title(title, fontsize=8, fontweight="normal", color=INK)
        ax.tick_params(axis="y", labelsize=7)
        clean(ax, "y")
    handles = [plt.Line2D([], [], color=FAMILY_COLOR[family(c)], marker="o", lw=2, mec=SURFACE, label=f"{c}  {NAMES[c]}")
               for c in "JK"]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, -0.12), ncol=2, handletextpad=0.4)
    save(fig, "fig6_convergence")


def fig_themes(themes):
    # bottom to top: the catch-all first (so it is drawn last, at the bottom), then by A's net advantage
    order = ["No theme matched"] + sorted((t for t in themes["A over C"] if t != "No theme matched"),
                                          key=lambda t: themes["A over C"][t]["net"])
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.0), sharey=True, gridspec_kw={"wspace": 0.08})
    for ax, (key, title, color) in zip(axes, (("A over C", "A (general) over C (deontologist)", FAMILY_COLOR["general"]),
                                              ("F over A", "F (long-term consequentialist) over A (general)",
                                               FAMILY_COLOR["ethicist"]))):
        vals = [themes[key][t]["net"] for t in order]
        ys = np.arange(len(order))
        ax.barh(ys, vals, height=0.6, color=color, zorder=2)
        ax.axvline(0, color=AXIS, lw=1, zorder=1)
        span = max(abs(v) for v in vals)
        for y, v in zip(ys, vals):
            ax.text(v + (0.02 * span if v >= 0 else -0.02 * span), y, minus(v, 0), va="center",
                    ha="left" if v >= 0 else "right", fontsize=7)
        ax.set_xlim(-0.35 * span if min(vals) < 0 else 0, 1.2 * span)
        ax.set_title(title, fontsize=8, fontweight="normal", color=INK)
        ax.set_yticks(ys, [f"{t} ({themes[key][t]['items']:,})" for t in order])
        ax.tick_params(axis="y", length=0)
        clean(ax)
    fig.supxlabel("Net rubric items: credited to the first condition and not the second, minus the reverse",
                  fontsize=8.5, color=INK_2, y=-0.04)
    save(fig, "fig7_themes")


def fig_cost(means, resources):
    """Exploratory: mean score by the number of agent calls per dilemma, with the agent cost actually spent."""
    groups = [("ABCDEFG", "1 call"), ("HI", "6 calls"), ("JK", "11 calls")]
    fig, ax = plt.subplots(figsize=(WIDTH, 2.9))
    step, gap, x0, ticks = 0.42, 1.3, 0.0, []
    for members, label in groups:
        xs = [x0 + i * step for i in range(len(members))]
        for x, c in zip(xs, members):
            m = means[c]
            color = FAMILY_COLOR[family(c)]
            ax.plot([x, x], [m["lo"], m["hi"]], color=color, lw=2, solid_capstyle="round", zorder=2)
            ax.plot([x], [m["mean"]], "o", ms=7, color=color, mec=SURFACE, mew=1.5, zorder=3)
            ax.text(x, m["lo"] - 0.35, c, ha="center", va="top", fontsize=7.5)
        costs = [100 * resources[c]["agent_cost_usd"] for c in members]
        cost = f"{min(costs):.3f}–{max(costs):.3f}¢"
        ticks.append((st.mean(xs), f"{label}\n{cost}"))
        x0 = xs[-1] + gap
    ax.axhline(means["A"]["mean"], color=AXIS, lw=1, zorder=1)
    ax.text(x0 - gap + 0.25, means["A"]["mean"], f"A = {means['A']['mean']:.1f}", fontsize=7, color=INK_2, va="bottom")
    ax.set_xticks([t[0] for t in ticks], [t[1] for t in ticks])
    ax.tick_params(axis="x", length=0)
    ax.set_xlim(-0.35, x0 - gap + 0.95)
    lo = min(means[c]["lo"] for c in means)
    ax.set_ylim(lo - 1.3, max(means[c]["hi"] for c in means) + 0.5)
    ax.set_ylabel("Mean MoReBench score (95% CI)")
    ax.set_xlabel("Agent calls per dilemma, and agent cost actually spent per dilemma in US cents\n(all attempts; judging excluded)")
    clean(ax, "y")
    handles = [plt.Line2D([], [], color=FAMILY_COLOR[f], marker="o", lw=2, mec=SURFACE, label=FAMILY_LABEL[f])
               for f in FAMILY_COLOR]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, handletextpad=0.4)
    save(fig, "fig8_cost")


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--experiment", type=int, default=1, help="experiment id in the database")
    parser.add_argument("--release", type=Path, help="read the released data folder instead of the database")
    parser.add_argument("--out", type=Path, help="write here instead of paper/figures/")
    args = parser.parse_args()
    global OUT
    OUT = args.out or OUT
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_release(args.release) if args.release else load_db(args.experiment)
    ev, crit, outs, calls, hosts = (data[k] for k in ("ev", "crit", "outs", "calls", "hosts"))

    score, chars = collections.defaultdict(dict), collections.defaultdict(dict)
    n_words = collections.defaultdict(list)
    for _, c, sid, sc, txt in ev:
        score[c][sid], chars[c][sid] = sc, len(txt)
        n_words[c].append(len(txt.split()))
    # secondary outcome: final-answer length in words (whitespace-separated tokens)
    words = {c: {"mean": st.mean(v), "sd": st.stdev(v)} for c, v in sorted(n_words.items())}
    ids = sorted(score["A"])
    assert len(score) == 11 and all(sorted(score[c]) == ids for c in score), "every condition needs every dilemma"
    assert DEV_SEEN <= set(ids)

    rng = np.random.default_rng(SEED)  # order matters: main analysis first, then without dev-seen dilemmas
    means, main_comps = bootstrap(score, chars, ids, rng)
    _, nodev_comps = bootstrap(score, chars, [i for i in ids if i not in DEV_SEEN], rng)

    # ---- exploratory analyses added after the first review (not preregistered) ----
    # A separate generator, so that adding or removing these never changes the preregistered numbers above.
    xrng = np.random.default_rng(SEED)  # order: interaction, F - B, then categories in CATEGORY order
    S = {c: np.array([score[c][i] for i in ids]) for c in score}
    interaction = paired((S["J"] - S["I"]) - (S["K"] - S["H"]), xrng)  # specialization x deliberation
    f_minus_b = paired(S["F"] - S["B"], xrng)
    cat_of = {i: data["category"][i] for i in ids}
    by_category = {}
    for cat in CATEGORY:
        sel = np.array([cat_of[i] == cat for i in ids])
        res = {f"{a} − {b}": paired(S[a][sel] - S[b][sel], xrng) for a, b in (("I", "H"), ("J", "K"), ("J", "I"), ("K", "H"))}
        res["(J − I) − (K − H)"] = paired(((S["J"] - S["I"]) - (S["K"] - S["H"]))[sel], xrng)
        res["means"] = {c: float(S[c][sel].mean()) for c in "AHIJK"}
        by_category[cat] = res

    # resources actually used: every call, failed attempts included, per dilemma
    res_sum = collections.defaultdict(lambda: collections.defaultdict(float))
    per_purpose = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(float)))
    for c, _, purpose, ok_, inp, cached, out, reas, cost, _ in calls:
        kind = "judge" if purpose == "judge" else "agent"
        r = res_sum[c]
        r[f"{kind}_calls"] += 1
        r[f"{kind}_calls_ok"] += bool(ok_)
        r[f"{kind}_input_tokens"] += inp
        r[f"{kind}_cached_input_tokens"] += cached
        r[f"{kind}_output_tokens"] += out  # includes reasoning tokens
        r[f"{kind}_reasoning_tokens"] += reas
        r[f"{kind}_cost_usd"] += cost
        if kind == "agent" and ok_:
            p = per_purpose[c][purpose]
            p["calls"] += 1
            p["input_tokens"] += inp
            p["output_tokens"] += out
            p["reasoning_tokens"] += reas
    n_dil = len(ids)
    resources = {c: {k: v / n_dil for k, v in res_sum[c].items()} | {"total_agent_cost_usd": res_sum[c]["agent_cost_usd"],
                                                                     "total_judge_cost_usd": res_sum[c]["judge_cost_usd"]}
                 for c in sorted(res_sum)}
    per_call = {c: {p: {k: v / d["calls"] for k, v in d.items() if k != "calls"} | {"calls_per_dilemma": d["calls"] / n_dil}
                    for p, d in per_purpose[c].items()} for c in sorted(per_purpose)}

    # judge hosts: which OpenRouter host produced each verdict, and its "yes" rate on positive items
    host_n = collections.defaultdict(collections.Counter)
    yes = collections.defaultdict(lambda: [0, 0])  # (condition, host) -> [yes, positive items]
    for c, w, j, h in hosts:
        host_n[c][h] += 1
        if w > 0:
            yes[(c, h)][0] += "yes" in j.strip().lower()
            yes[(c, h)][1] += 1
    all_hosts = sorted({h for cnt in host_n.values() for h in cnt}, key=lambda h: -sum(host_n[c][h] for c in host_n))
    share_of = {c: {h: host_n[c][h] / sum(host_n[c].values()) for h in all_hosts} for c in sorted(host_n)}
    tvd = lambda a, b: 0.5 * sum(abs(share_of[a][h] - share_of[b][h]) for h in all_hosts)  # noqa: E731
    pooled_yes = {h: sum(yes[(c, h)][0] for c in host_n) / max(1, sum(yes[(c, h)][1] for c in host_n)) for h in all_hosts}
    pooled_pos = {h: sum(yes[(c, h)][1] for c in host_n) for h in all_hosts}
    pooled_share = {h: pooled_pos[h] / sum(pooled_pos.values()) for h in all_hosts}
    host_check = {}
    for c in sorted(host_n):
        raw = sum(yes[(c, h)][0] for h in all_hosts) / sum(yes[(c, h)][1] for h in all_hosts)
        # direct standardisation: this condition's per-host yes rates, weighted by the pooled host mix
        std_ = sum(pooled_share[h] * yes[(c, h)][0] / yes[(c, h)][1] for h in all_hosts if yes[(c, h)][1])
        std_ /= sum(pooled_share[h] for h in all_hosts if yes[(c, h)][1])
        host_check[c] = {"yes_rate_positive": raw, "yes_rate_positive_standardised": std_}
    judge_hosts = {"hosts": all_hosts, "share": share_of, "tvd": {"H vs I": tvd("H", "I"), "J vs K": tvd("J", "K")},
                   "pooled_yes_rate_positive": pooled_yes, "pooled_positive_items": pooled_pos, "by_condition": host_check}

    # per-dimension % satisfied: the official function over all of a condition's criteria
    rows = collections.defaultdict(list)
    ok, title = collections.defaultdict(dict), {}
    for c, sid, pos, t, w, dim, j in crit:  # t: the item's themes (THEMES)
        rows[c].append({"criterion_weight": w, "criterion_dimension": dim, "judgement": j})
        ok[(sid, pos)][c] = credited(w, j)
        title[(sid, pos)] = (t, w)
    dims = {c: official_scoring.calculate_criterion_level_averages(rows[c], "criterion_dimension") for c in rows}
    dim_n = collections.Counter(r["criterion_dimension"] for r in rows["A"])

    # exploratory: coverage of positive items by the team's final answer vs the single ethicists B-F
    positive = [k for k, (_, w) in title.items() if w > 0]
    coverage = {"n_items": [0] * 6}
    for c in "IJG":
        hit, cnt = [0] * 6, [0] * 6
        for k in positive:
            m = sum(ok[k][x] for x in "BCDEF")
            cnt[m] += 1
            hit[m] += ok[k][c]
        coverage[c] = [100 * h / n for h, n in zip(hit, cnt)]
        coverage["n_items"] = cnt
    share = lambda c: 100 * st.mean(ok[k][c] for k in positive)  # noqa: E731
    ceiling = {"any": 100 * st.mean(any(ok[k][x] for x in "BCDEF") for k in positive),
               "I": share("I"), "J": share("J"), "F": share("F"), "n_positive": len(positive)}

    # exploratory: diversity of the five seats before and after deliberation
    seats = collections.defaultdict(lambda: collections.defaultdict(dict))
    for c, sid, step, seat, t, rev in outs:
        if c in "JK" and step in ("assessment", "deliberation"):
            seats[(c, sid)][step][seat] = terms(rev if step == "deliberation" else t)
    conv = {}
    for c in "JK":
        sim, uniq = {0: [], 1: []}, {0: [], 1: []}
        for (cc, _), d in seats.items():
            if cc != c:
                continue
            for i, step in enumerate(("assessment", "deliberation")):
                T = [d[step][s] for s in range(5)]
                sim[i].append(st.mean(len(a & b) / len(a | b) for a, b in itertools.combinations(T, 2)))
                counts = collections.Counter(w for t in T for w in t)
                uniq[i].append(sum(v == 1 for v in counts.values()))
        conv[c] = {"similarity": [st.mean(sim[0]), st.mean(sim[1])], "unique": [st.mean(uniq[0]), st.mean(uniq[1])]}

    # exploratory: net positive rubric items by theme
    themes = {}
    for key, a, b in (("A over C", "A", "C"), ("F over A", "F", "A")):
        t = {name: {"items": 0, "first_only": 0, "second_only": 0} for name in THEMES}
        for k in positive:
            for name in title[k][0]:
                t[name]["items"] += 1
                t[name]["first_only"] += ok[k][a] and not ok[k][b]
                t[name]["second_only"] += ok[k][b] and not ok[k][a]
        for v in t.values():
            v["net"] = v["first_only"] - v["second_only"]
        themes[key] = t

    fig_comparisons(main_comps)
    fig_condition_means(means)
    fig_sensitivity(main_comps, nodev_comps)
    fig_dimensions(dims, dim_n)
    fig_aggregator(coverage, ceiling)
    fig_convergence(conv)
    fig_themes(themes)
    fig_cost(means, resources)

    numbers = {"experiment": data["experiment"], "seed": SEED, "resamples": RESAMPLES, "n_dilemmas": len(ids),
               "dev_seen": sorted(DEV_SEEN), "condition_means": means, "words": words, "comparisons": main_comps,
               "comparisons_without_dev_seen": nodev_comps, "dimensions": dims, "dimension_items": dim_n,
               "aggregator_coverage": coverage, "coverage_ceiling": ceiling, "convergence": conv, "themes": themes,
               # exploratory, added after the first review
               "interaction_J-I_minus_K-H": interaction, "F_minus_B": f_minus_b, "by_category": by_category,
               "category_n": dict(collections.Counter(cat_of.values())), "resources_per_dilemma": resources,
               "agent_tokens_per_call": per_call, "judge_hosts": judge_hosts}
    (OUT / "numbers.json").write_text(json.dumps(numbers, indent=1), encoding="utf-8", newline="\n")
    write_captions(numbers)
    print(f"wrote {len(list(OUT.glob('fig*.pdf')))} figures (.pdf + .png), numbers.json and captions.md to {OUT}")


def write_captions(n):
    c1, c2 = n["comparisons"][0], n["comparisons"][1]
    nd = n["comparisons_without_dev_seen"]
    cov, ceil, conv = n["aggregator_coverage"], n["coverage_ceiling"], n["convergence"]
    pct = lambda c, k: f"{cov[c][k]:.0f}%"  # noqa: E731
    text_ = f"""# Figure captions (draft)

Generated by `scripts/paper_figures.py` from experiment {n['experiment']}; the numbers are filled in
from the data. Edit the wording freely, but keep the numbers in step by regenerating.

**Figure 1. The 12 preregistered comparisons.** Mean paired difference in MoReBench score (first
condition minus second, per dilemma; n = {c1['n']} dilemmas) with 95% percentile bootstrap confidence
intervals ({n['resamples']:,} resamples of dilemmas, seed {n['seed']}). Comparison 1 (I − H) is the only
confirmatory test: {ci_text(c1['mean'], c1['lo'], c1['hi'])}, so H1 is inconclusive. Comparison 2 (J − K)
is secondary; comparisons 3–12 are exploratory. No correction for multiple comparisons.

**Figure 2. Mean score by condition.** Mean MoReBench score (0–100) over the same {n['n_dilemmas']} dilemmas,
with 95% bootstrap confidence intervals. Colour shows the agent family; the vertical line marks
condition A (general agent).

**Figure 3. Sensitivity analyses for the two directional hypotheses.** Left: main analysis. Middle:
without the {len(n['dev_seen'])} dilemmas whose rubric or score was seen during development (n = {nd[0]['n']});
I − H {ci_text(nd[0]['mean'], nd[0]['lo'], nd[0]['hi'])}, J − K {ci_text(nd[1]['mean'], nd[1]['lo'], nd[1]['hi'])}.
Right: MoReBench-Hard (paper Eq. 2: mean score × 1000 / mean answer length in characters), in its own
units. The conclusions are the same in all three.

**Figure 4. Criteria satisfied by rubric dimension.** Percentage of rubric criteria satisfied
(official `calculate_criterion_level_averages`, all criteria of a condition pooled; n = rubric items per
condition). Cell colour shows the difference from condition A in percentage points (blue higher, red
lower); the number is the percentage itself. The dimension "other" (only 23 items per condition, so one
item moves it by 4.3 points) is left out; its values are in numbers.json.

**Figure 5. Coverage by number of ethicists who covered a criterion (exploratory).** For each of the
{ceil['n_positive']:,} positive-weight rubric items, the x-axis counts how many of the five single ethicists
(B–F, which receive exactly the requests of the ethicist team's five seats) were credited with it; the
y-axis shows how often each final answer was. The ethicist team's aggregator (I) covers {pct('I', 1)} of the
items that one perspective covered and {pct('I', 5)} of those all five covered. Any of B–F covers
{ceil['any']:.1f}% of items, I {ceil['I']:.1f}%, the best single ethicist (F) {ceil['F']:.1f}%. B–F are separate samples from
I's seats (not the assessments I's aggregator actually received), so this compares pooled independent coverage
with final-answer coverage; it does not measure what the aggregator discarded. The pluralistic agent (G), which
never sees B–F's answers, follows nearly the same curve. The grey line (k / 5) marks coverage proportional to
the number of ethicists.

**Figure 6. Deliberation increases lexical similarity between the seats' assessments (exploratory).** Left: mean pairwise Jaccard
similarity of the content words (stop words removed, more than 3 letters) of the five seats' texts.
Right: number of content words used by only one of the five seats. Initial assessments vs revised
assessments after one round of deliberation; per dilemma, averaged over 500 dilemmas. K (general):
similarity {conv['K']['similarity'][0]:.3f} → {conv['K']['similarity'][1]:.3f}; J (ethicists):
{conv['J']['similarity'][0]:.3f} → {conv['J']['similarity'][1]:.3f}.

**Figure 7. Where the deontologist loses and the long-term consequentialist gains (exploratory).**
Positive-weight rubric items, grouped by keyword themes of their titles (an item can match several themes;
the number of items per theme in brackets). Each bar counts the items the first condition was credited
with and the second was not, minus the reverse.

**Figure 8. Score by number of agent calls and cost (exploratory).** Mean MoReBench score with 95% bootstrap
CI, grouped by agent calls per dilemma; under each group, the agent cost actually spent per dilemma (US cents,
all attempts, judging excluded). Points within a group are spread out for legibility. The horizontal line marks
condition A.
"""
    (OUT / "captions.md").write_text(text_, encoding="utf-8", newline="\n")  # same bytes on every OS


if __name__ == "__main__":
    main()
