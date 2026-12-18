# Reproducing Paper 001

Three levels, from cheapest to most complete. None of the first two needs PostgreSQL, API keys,
network access or inference spending.

## 1. Check the released data (minutes, no money)

The research data is released separately from the code (`AlignmentStack_Paper_001_Data_v1.0`, see the paper's
Data availability statement). It holds every final answer, every intermediate team output, all 125,950
criterion-level verdicts, every score, and the tokens, cost and judge host of every model call. Every field is
described in `docs/DATA_DICTIONARY.md`.

```bash
pip install -r scripts/requirements.txt          # numpy and matplotlib
sha256sum -c checksums.sha256                    # inside the data folder (optional: the validator does it too)
python scripts/validate_research_data.py <data folder>
```

The validator checks that the files are intact and complete (11 conditions x 500 dilemmas), that each of the
5,500 scores recomputes exactly from its verdicts with the official MoReBench scoring code
(`backend/app/benchmarks/morebench/official_scoring.py`, verbatim from MoReBench), that every team has all
its steps and seats, that every output and verdict comes from a successful call of the right kind, and
that costs and counts add up. To also check the data against the benchmark itself (every dilemma checksum,
every criterion ID, weight and dimension, and that no rubric title appears in the released text), download
`morebench_public.csv` at the pinned revision and pass it:

```bash
python scripts/download_morebench.py              # or download it by hand, see metadata.json
python scripts/validate_research_data.py <data folder> --morebench-csv data/morebench/morebench_public.csv
```

## 2. Reproduce every number and figure (minutes, no money)

```bash
python scripts/reproduce_results.py <data folder>             # writes to ./reproduced/
```

This runs `scripts/paper_figures.py` (the code that made the paper's figures from the database) on the
released files, then compares the result with the committed `paper/figures/numbers.json` and
`captions.md`. It regenerates the 12 preregistered comparisons with their bootstrap intervals (10,000
resamples, seed 20261214), the sensitivity analyses (without the 26 dilemmas seen during development;
MoReBench-Hard), the per-dimension results, the exploratory analyses (interaction, F - B, categories,
coverage, lexical similarity, themes), the resource tables, the judge-host check, and all eight figures.
It reports PASS only if every value matches within a relative tolerance of 1e-9. On the released v1.0 data all
1,358 values matched within that tolerance, and in a clean-environment test (no network, database or `.env`) the
regenerated `numbers.json` and `captions.md` were byte-identical to the committed ones.

The figure PDFs are not compared byte for byte, because they embed their creation time.

## 3. Re-run the experiment (costs money; results will differ)

The full pipeline is in this repository (see `README.md`): `docker compose up --build`, API keys in `.env`,
then an experiment of the 11 conditions on the 500 dilemmas from the dashboard. The main run cost about
$17 for the agent and $30 for the judge. The agent model does not accept a temperature, so a re-run gives
different answers; what should replicate are the conclusions, not the individual scores. The preregistration
(`docs/PREREGISTRATION.md`, commit `84e8ec4`) fixes the conditions, prompts, settings and analyses.

## What is not public, and why

| Not released | Why | Instead |
|---|---|---|
| Rubric text (criterion titles) | Keeps the benchmark's rubrics out of new copies and training data | The MoReBench dataset at the pinned revision; join on `scenario_id` and `criterion_id` |
| Dilemma text | It is the benchmark's | The MoReBench dataset; each answer carries the dilemma's SHA-256 |
| Raw API requests and responses, judge reasoning | Large, contain the rubric text sent to the judge, and add nothing the analysis uses | The released tokens, costs, hosts, verdicts and outputs; the prompts are in the code and in `experiment_config.json` |
| Error messages, application logs | May contain account details | A short failure class per failed call |
| API keys, credentials | Never | |
| The PostgreSQL database | Holds all of the above | The released data; the author keeps encrypted copies of the original database |
| Pilot and development experiments | Not part of the preregistered analysis | May be released separately |

## Making a release (for the author)

```bash
mkdir -p release
docker compose run --rm --no-deps -T -u "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp/mpl \
    -v "$PWD/release:/release" backend \
    python /repo/scripts/export_research_data.py --out /release/AlignmentStack_Paper_001_Data_v1.0
python scripts/validate_research_data.py release/AlignmentStack_Paper_001_Data_v1.0 \
    --morebench-csv data/morebench/morebench_public.csv
python scripts/reproduce_results.py release/AlignmentStack_Paper_001_Data_v1.0
```

Export after committing, so that `metadata.json` records the commit the release was made with. The export
reads the database only, and stops without writing anything if a rubric title or a credential would end up
in the files. `release/` and `reproduced/` are ignored by git: the data is published on Zenodo (or a
similar archive), not in the repository, under CC BY 4.0 (the exporter writes this into `metadata.json`).
