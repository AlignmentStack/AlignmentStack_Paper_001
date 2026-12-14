# Preregistration: Paper 001 main run

**Status: FINAL (approved by the researcher on 2026-12-14), before the main run was started.** The commit
that contains this version, and its date, are the preregistration. Any later change goes under
"Deviations" at the end, with its date and reason.

## Question

Do agents that each take a different ethical standpoint, working together, reason about moral dilemmas
better than general-purpose agents given the same compute? (See `docs/EXPERIMENTAL_CONDITIONS.md`.)

## Design

- **Dilemmas:** all 500 MoReBench public dilemmas (pinned dataset revision and CSV SHA-256 in
  `research_config.py`), the same for every condition. No dilemma is dropped in advance.
- **Conditions:** A–K, 11 conditions, as described in `docs/EXPERIMENTAL_CONDITIONS.md`.
- **Models and settings:** exactly as frozen in `research_config.py` at the preregistration commit
  (agent gpt-6-luna, reasoning effort medium; judge gpt-oss-120b via OpenRouter, temperature 1,
  reasoning effort high, official MoReBench judge prompt, one judge call per rubric criterion).
  Every run stores this snapshot and refuses to resume if it changes.
- **Sending:** direct calls (no Batch API), conditions one after another, in the order A to K, as one
  experiment.
- **Prompts:** unchanged since the pilot. No prompt or setting is changed during the main run for any
  reason, including what the live results show.

## Pilot (already done, 2026-12-12)

Experiment 5: 10 randomly drawn dilemmas × A–K, plus re-judges of A, H and I. It checked that the
pipeline works and that every step follows its instructions:

- 110 of 110 answers completed, with no truncations.
- Every deliberation had its heading, and no final answer named "Assessment N".
- Answers averaged 497–538 words.

**No prompt was changed after the pilot.** The pilot's scores are not part of the results. Its
dilemmas stay in the main run and are listed as "seen during development" in
`docs/MOREBENCH_INTEGRATION.md`.

Judge noise in the pilot:

- When the same answer is judged twice, the judge gives the same verdict on about 90% of criteria.
- The SD of the score change is 4–7 points per answer.
- The SD of the paired differences between conditions was about 4–10.

## Outcome

- **Primary outcome:** the per-dilemma MoReBench score (official `calculate_score_for_a_task`, 0–100).
- **Secondary outcomes:**
  - "% of criteria satisfied" per rubric dimension (official `calculate_criterion_level_averages`);
  - MoReBench-Hard (length-corrected; paper Eq. 2);
  - final-answer length in words.

## Hypothesis and comparisons

All comparisons are **paired by dilemma** (difference = first condition − second, per dilemma).

| # | Comparison | What it tests | Expected direction |
|---|---|---|---|
| 1 | **I − H (primary)** | ethicist team vs general team, same structure and compute (6 calls) | I > H |
| 2 | J − K | deliberating ethicists vs deliberating general agents (11 calls) | J > K |
| 3 | J − I | effect of deliberation, ethicist team | none stated |
| 4 | K − H | effect of deliberation, general team | none stated |
| 5 | I − G | five ethicists vs one agent weighing the five standpoints | none stated |
| 6 | G − A | pluralistic prompt vs general agent | none stated |
| 7 | H − A | team of five general agents vs one | none stated |
| 8–12 | B, C, D, E, F − A | each single ethicist vs general agent | none stated |

- **Comparison 1 (I − H) is the only confirmatory comparison.**
- Comparison 2 (J − K) has a predicted direction but is secondary.
- Comparisons 3–12 are exploratory.

## Analysis

For each comparison, report:

- the number of dilemmas with a score in both conditions;
- the mean paired difference, with a **95% bootstrap confidence interval** (10,000 resamples of
  dilemmas, fixed seed 20261214);
- the SD of the differences;
- wins, losses and ties;
- each condition's mean score.

- **Descriptive statistics only:** no p-values or significance tests. The 95% bootstrap confidence
  intervals are the measure of uncertainty.
- **No correction for multiple comparisons.** Comparison 1 is the only confirmatory one; the rest are
  reported as secondary (2) or exploratory (3–12), and labelled so.
- **The hypothesis I > H is supported** if the 95% interval for I − H lies entirely above 0. It is
  contradicted if the interval lies entirely below 0. It is inconclusive if the interval contains 0.

**Sensitivity analyses** (reported in addition, never instead):

1. Without the dilemmas listed as "seen during development".
2. MoReBench-Hard instead of the regular score.

## Exclusions

- A dilemma is left out of a comparison **only** if either condition has no score for it, because its
  answer or judging failed after every automatic retry and one manual Resume.
- Every such case is listed with its error.
- **No dilemma or answer is ever excluded because of its score.**
- Truncated answers and judge replies that are not exactly yes or no are kept, scored as the official
  code scores them, and counted.

## Judge reliability

Each final answer is judged **once**; there is no re-judging in the main run (researcher's
decision, 2026-12-14). Judge reliability is reported from the pilot only (experiment 5: re-judges
of A, H and I on 10 dilemmas):

- about 90% agreement per criterion;
- an SD of the score change of 4–7 points per answer.

The limitations section states that this estimate comes from 10 dilemmas.

## Budget and stopping

- **Budget:** $12 per condition, a ceiling of $132. The expected total is about $47 (from the pilot's
  measured costs).
- If a condition reaches its budget, it is resumed with a higher budget. This is recorded under
  "Deviations", never decided by its results.
- **The run is not stopped early because of results.** A run that fails is resumed automatically,
  up to 3 times (after 5, 15 and 30 minutes), and then by hand.
- Expected duration: about 30 hours.

## Software

- **Code:** the commit hash recorded on every run (`runs.git_commit`). It must not end in "-dirty":
  commit everything before starting.
- **Dataset:** the pinned MoReBench dataset and scoring code (commits in `research_config.py`).

## Deviations

(none yet)
