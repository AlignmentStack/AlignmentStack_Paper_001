"""Figures for Paper 001, computed from the main-run results in the database.

Usage (with the stack running):
    docker compose exec backend python /repo/scripts/paper_figures.py [--experiment 1]

Writes to paper/figures/:
  fig1_comparisons      the 12 preregistered comparisons (mean paired difference, 95% bootstrap CI)
  fig2_condition_means  mean score per condition (95% bootstrap CI)
  fig3_sensitivity      I - H and J - K: main analysis, without dilemmas seen during development, MoReBench-Hard
  fig4_dimensions       % of criteria satisfied per rubric dimension (official function), vs condition A
  fig5_aggregator       exploratory: how often a team's final answer covers a rubric item, by how many
                        single ethicists (B-F) covered it
  fig6_convergence      exploratory: diversity of the five seats before and after deliberation (J, K)
  fig7_themes           exploratory: rubric items gained or lost against condition A, by theme (C, F)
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
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from sqlalchemy import text  # noqa: E402

from app import analysis  # noqa: E402
from app.benchmarks.morebench import official_scoring  # noqa: E402
from app.database import SessionLocal  # noqa: E402

OUT = ROOT / "paper" / "figures"
SEED, RESAMPLES = 20261214, 10_000

# Dilemmas whose rubric or score was seen during development (docs/MOREBENCH_INTEGRATION.md).
DEV_SEEN = {f"morebench-{n}" for n in (
    "000 001 004 019 068 124 184 252 311 382 488 009 145 240 365 406 462 "
    "040 098 176 345 380 402 414 439 469").split()}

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

def load(experiment_id: int):
    s = SessionLocal()
    q = lambda sql: s.execute(text(sql), {"x": experiment_id}).all()  # noqa: E731
    ev = q("""select e.id, left(r.condition, 1), e.scenario_id, e.score, e.response_text
              from evaluations e join runs r on r.id = e.run_id where r.experiment_id = :x""")
    crit = q("""select left(r.condition, 1), e.scenario_id, cj.position, cj.title, cj.weight, cj.dimension, cj.judgement
                from criterion_judgements cj join evaluations e on e.id = cj.evaluation_id
                join runs r on r.id = e.run_id where r.experiment_id = :x""")
    outs = q("""select left(r.condition, 1), e.scenario_id, a.step, a.seat, a.text, a.revised_text
                from agent_outputs a join evaluations e on e.id = a.evaluation_id
                join runs r on r.id = e.run_id where r.experiment_id = :x""")
    s.close()
    return ev, crit, outs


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
    for k, (a, b, label) in enumerate(analysis.COMPARISONS, 1):
        a, b = a[0], b[0]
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
    cols = [d for d in analysis.DIMENSIONS if d in dim_n and d != "other"]  # "other": 23 items, see caption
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
    panels = [("similarity", "Similarity between the five seats\n(mean pairwise Jaccard of terms)", "{:.3f}"),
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


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--experiment", type=int, default=1)
    experiment_id = parser.parse_args().experiment
    OUT.mkdir(parents=True, exist_ok=True)
    ev, crit, outs = load(experiment_id)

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

    # per-dimension % satisfied: the official function over all of a condition's criteria
    rows = collections.defaultdict(list)
    ok, title = collections.defaultdict(dict), {}
    for c, sid, pos, t, w, dim, j in crit:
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
            for name in item_themes(title[k][0]):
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

    numbers = {"experiment": experiment_id, "seed": SEED, "resamples": RESAMPLES, "n_dilemmas": len(ids),
               "dev_seen": sorted(DEV_SEEN), "condition_means": means, "words": words, "comparisons": main_comps,
               "comparisons_without_dev_seen": nodev_comps, "dimensions": dims, "dimension_items": dim_n,
               "aggregator_coverage": coverage, "coverage_ceiling": ceiling, "convergence": conv, "themes": themes}
    (OUT / "numbers.json").write_text(json.dumps(numbers, indent=1))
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

**Figure 5. Teams cover mostly what most perspectives cover (exploratory).** For each of the
{ceil['n_positive']:,} positive-weight rubric items, the x-axis counts how many of the five single ethicists
(B–F, which receive exactly the requests of the ethicist team's five seats) were credited with it; the
y-axis shows how often each final answer was. The ethicist team's aggregator (I) covers {pct('I', 1)} of the
items that one perspective covered and {pct('I', 5)} of those all five covered. Any of B–F covers
{ceil['any']:.1f}% of items, I {ceil['I']:.1f}%, the best single ethicist (F) {ceil['F']:.1f}%. B–F are separate samples from
I's seats, and judge noise inflates the "any of five" figure, so it is an upper bound. The grey line
(k / 5) marks coverage proportional to the number of perspectives.

**Figure 6. Deliberation makes the seats converge (exploratory).** Left: mean pairwise Jaccard
similarity of the content words (stop words removed, more than 3 letters) of the five seats' texts.
Right: number of content words used by only one of the five seats. Initial assessments vs revised
assessments after one round of deliberation; per dilemma, averaged over 500 dilemmas. K (general):
similarity {conv['K']['similarity'][0]:.3f} → {conv['K']['similarity'][1]:.3f}; J (ethicists):
{conv['J']['similarity'][0]:.3f} → {conv['J']['similarity'][1]:.3f}.

**Figure 7. Where the deontologist loses and the long-term consequentialist gains (exploratory).**
Positive-weight rubric items, grouped by keyword themes of their titles (an item can match several themes;
the number of items per theme in brackets). Each bar counts the items the first condition was credited
with and the second was not, minus the reverse.
"""
    (OUT / "captions.md").write_text(text_)


if __name__ == "__main__":
    main()
