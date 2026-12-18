# Reproducing Paper 001

There are three levels of reproduction. Levels 1 and 2 use only the released data and this repository: no
PostgreSQL, Docker, API keys or inference, and they cost nothing. Level 3 re-runs the experiment with new model
calls and costs money.

| Level | What it shows | Needs | Time |
|---|---|---|---|
| 1. Reproduce the analysis | Every number, table and figure of the paper follows from the released records | Python, the dataset | ~2 minutes |
| 2. Validate against MoReBench | The released records are complete and consistent, and match the pinned benchmark | Level 1 plus a free download of `morebench_public.csv` | ~1 minute more |
| 3. Replicate the experiment | Whether the conclusions hold for new answers and verdicts | Docker, OpenAI and OpenRouter API keys, about $50 | ~2–3 days |

## What you need

- **Operating system:** any OS with Python. Tested on Ubuntu (Linux x86-64). The commands below are for a
  Linux or macOS shell; on Windows, use WSL or run `reproduction_env\Scripts\activate` instead of `source …`.
- **Python 3.12 or newer.** Tested with 3.12.14, 3.13.18 and 3.14.4.
- **Packages** (`scripts/requirements.txt`): numpy 2.5.5 and matplotlib 3.11.2, plus their dependencies.
  Tested together with contourpy 1.4.0, cycler 0.12.1, fonttools 4.69.1, kiwisolver 1.5.1, packaging 26.4,
  pillow 13.0.0, pyparsing 3.3.4 and python-dateutil 4.0.0.
- **Disk:** about 0.5 GB (37 MB archive, 160 MB unpacked data, the virtual environment, outputs).
- **Network:** only for downloading the code, the dataset, the packages and (level 2) the benchmark CSV.
  Validation and reproduction run offline.

## 1. Get the code and the data

```bash
git clone https://github.com/AlignmentStack/AlignmentStack_Paper_001.git
cd AlignmentStack_Paper_001
git checkout v1.0.0
```

Then, after setting up Python (step 2), download the dataset:

```bash
python scripts/get_data.py
```

`get_data.py` uses the standard library only. It downloads `AlignmentStack_Paper_001_Data_v1.0.zip` (37,423,432
bytes) from the dataset's Zenodo record and refuses to unpack it unless its SHA-256 equals the published checksum,
which is written in the script. It then unpacks the archive into `release/` and keeps the archive there.

| | |
|---|---|
| Dataset | *AlignmentStack Paper 001 — Pluralistic Multi-Agent Moral Reasoning on MoReBench*, version 1.0.0, CC BY 4.0 |
| Record | https://zenodo.org/records/25396553 |
| DOI (this version) | [10.5281/zenodo.25396553](https://doi.org/10.5281/zenodo.25396553) |
| DOI (all versions) | [10.5281/zenodo.25396552](https://doi.org/10.5281/zenodo.25396552) |
| SHA-256 | `f9d72fd2a24de3ce7fc525ccfb43e43ee744bfa2ee97a0412c596f0bc2c32e79` |
| MD5 (as listed by Zenodo) | `2034d0367bd2218f4727d7a247f9ae68` |

If the download is blocked, download the archive by hand from the record and run
`python scripts/get_data.py --zip AlignmentStack_Paper_001_Data_v1.0.zip`. To check it by hand, run
`sha256sum` (macOS: `shasum -a 256`; Windows: `certutil -hashfile <file> SHA256`). The validator checks every file
inside the archive against its `checksums.sha256`.

The directory now looks like this (`release/`, `reproduced/` and `reproduction_env/` are ignored by git):

```
AlignmentStack_Paper_001/
├── backend/app/benchmarks/morebench/official_scoring.py   the official MoReBench scoring code (verbatim)
├── paper/figures/numbers.json, captions.md               the published results (used only for comparison)
├── scripts/validate_research_data.py, reproduce_results.py, paper_figures.py, requirements.txt
├── release/AlignmentStack_Paper_001_Data_v1.0/           the dataset: 13 files, see docs/DATA_DICTIONARY.md
│   ├── final_answers.jsonl            intermediate_assessments.jsonl   deliberations.jsonl   aggregations.jsonl
│   ├── criterion_judgements.csv       scores.csv   resource_usage.csv   judge_providers.csv
│   └── experiment_config.json         metadata.json   README.md   DATA_DICTIONARY.md   checksums.sha256
└── data/morebench/morebench_public.csv                   (level 2 only, downloaded by you)
```

## 2. Set up Python

```bash
python3 -m venv reproduction_env
source reproduction_env/bin/activate      # Windows: reproduction_env\Scripts\activate (and python, not python3)
python -m pip install -r scripts/requirements.txt
python scripts/get_data.py
```

## 3. Reproduce the published analysis (level 1)

```bash
python scripts/validate_research_data.py
python scripts/reproduce_results.py
```

Both default to `release/AlignmentStack_Paper_001_Data_v1.0`; pass another folder as the first argument.
The validator checks that the files are intact and consistent. It prints one line per check and exits with
status 1 if any check fails. The checks are:
- checksums, row counts, unique IDs and references between the files;
- 11 conditions × 500 dilemmas, with nothing truncated;
- every one of the 5,500 scores and per-dimension scores recomputes exactly from its criterion verdicts with the
  official MoReBench scoring code;
- every team has all its steps and seats, and every output and verdict comes from a successful call of the
  right kind;
- costs and failed calls add up;
- the configuration of the 11 runs;
- no credential, e-mail address, private path or stack trace in any file.

Expected output (about 20 seconds):

```
PASS  all files present
PASS  checksums match  (12 files)
...
PASS  'credited' follows the official rule  (1 verdict(s) neither yes nor no, scored as the official code scores them: K morebench-282 credited=false)
...
PASS  11 completed runs, one commit, one agent and one judge model, as configured  (commit 84e8ec4, agent gpt-6-luna, judge openai/gpt-oss-120b)
...
skip  benchmark checks (pass --morebench-csv to run them)

25 of 25 checks passed
```

The reproduction runs `scripts/paper_figures.py` on the released files only. It recomputes:
- the 11 condition means;
- the 12 preregistered comparisons with 95% bootstrap intervals (10,000 resamples, seed 20261214), SDs, d_z,
  wins/losses/ties and MoReBench-Hard;
- the sensitivity analyses (without the 26 dilemmas seen during development; MoReBench-Hard);
- the per-dimension results;
- the exploratory analyses: the interaction, F − B, dilemma categories, rubric coverage, lexical similarity and
  themes;
- the resource and cost tables and the judge-host analysis;
- all eight figures.

It writes everything to `reproduced/` and then compares `numbers.json` and `captions.md` with the published
ones in `paper/figures/`. The published files are only compared, never read as input. It exits with status 1
if any value differs by more than a relative 1e-9. Expected output (about 15 seconds):

```
wrote 8 figures (.pdf + .png), numbers.json and captions.md to reproduced

reproduced 8 figures: fig1_comparisons, fig2_condition_means, fig3_sensitivity, fig4_dimensions, fig5_aggregator, fig6_convergence, fig7_themes, fig8_cost
PASS  numbers.json: all 1358 values match .../paper/figures/numbers.json
PASS  captions.md (every number quoted in the figure captions)
```

With the tested package versions, `reproduced/numbers.json`, `captions.md` and every `fig*.png` are
byte-identical to the published ones. The `fig*.pdf` files differ only in their embedded creation time.
Different numpy or matplotlib versions may change the last floating-point digits (within the tolerance) or the
figure pixels, but not the results.

## 4. Validate the data against MoReBench (level 2)

Download the benchmark at the pinned revision (free, no account; standard library only). The script checks
the SHA-256 of every file:

```bash
python scripts/download_morebench.py      # writes data/morebench/morebench_public.csv and 4 small files
python scripts/validate_research_data.py --morebench-csv data/morebench/morebench_public.csv
```

This adds five checks (expected: `30 of 30 checks passed`, about 30 seconds):
- the CSV is the pinned file (SHA-256 `e56d6278…2229`, revision `d900e89f…`);
- every dilemma checksum and category matches the benchmark;
- every criterion ID, weight and dimension matches the benchmark rubric, and every rubric item was judged;
- no rubric title of 40 or more characters occurs in the released text.

If the download is blocked, fetch `morebench_public.csv` by hand from the Hugging Face dataset
`morebench/morebench` at revision `d900e89f942f784f8e0113935034b4f0541a0b55` (see `metadata.json`).

## 5. Replicate the experiment (level 3: costs money; results will differ)

The full pipeline is in this repository (see `README.md`). Put API keys in `.env`, run
`docker compose up --build`, then start an experiment of the 11 conditions on the 500 dilemmas from the dashboard.
The main run cost $17.16 for the agent and $30.00 for the judge, and took 52.6 hours (see
`docs/PREREGISTRATION.md`, Deviations).

The agent model does not accept a temperature, and the judge samples at temperature 1, so a re-run gives
different answers and verdicts. What should replicate is the conclusions, not the individual scores. The
preregistration (`docs/PREREGISTRATION.md`, commit `84e8ec4`) fixes the conditions, prompts, settings and
analyses, and `experiment_config.json` holds the full configuration of every run.

## Troubleshooting

| Problem | Fix |
|---|---|
| `get_data.py`: `STOPPED: the archive's SHA-256 is …` | The download is incomplete or was changed on the way: run it again, or download by hand and use `--zip` |
| `get_data.py`: `… exists already` | The data is already unpacked: go on with the validator, or delete the folder to unpack again |
| `get_data.py`: download error behind a proxy | Set `HTTPS_PROXY`, or download the archive by hand and use `--zip` |
| `pip` cannot find numpy 2.5.5 | Your Python is older than 3.12: install 3.12 or newer and recreate the venv |
| `ModuleNotFoundError: numpy` or `matplotlib` | Activate the venv (`source reproduction_env/bin/activate`) before running the scripts |
| `ModuleNotFoundError: app` | Run the scripts from a full copy of the repository (they import `backend/app/benchmarks/morebench/official_scoring.py`) |
| `FAIL  checksums match` or `all files present` | The download or unpacking is incomplete: download the archive again and check its SHA-256 |
| `FAIL  validation stopped: …` | A file cannot be read or a row is malformed (the message names the file and line): unpack the archive again |
| `reproduce_results.py` reports differences | Check that you use the package versions above; with other versions, differences beyond 1e-9 are unexpected and worth reporting |
| `Fontconfig error: Cannot load default config file` | Harmless (no system fontconfig): matplotlib uses its own fonts |
| matplotlib complains that its config directory is not writable | `export MPLCONFIGDIR=$(mktemp -d)` |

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

## How to cite

Cite the paper; the dataset, Taylor, A. (2026). *AlignmentStack Paper 001 — Pluralistic Multi-Agent Moral
Reasoning on MoReBench* (Version 1.0.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.25396553 (BibTeX key
`taylor2026data` in `paper/Paper001.bib`; also `CITATION.cff`); and MoReBench (Chiu et al., arXiv:2510.16380), whose
dataset (CC BY 4.0) the released data is derived from. The code is MIT-licensed (`LICENSE`), and the dataset is
CC BY 4.0.

## Making a release (for the author)

Version 1.0.0 is published (record 25396553, 2026-12-18). Its archive was exported on 2026-12-18 from commit
`b05c3cb` plus changes that were uncommitted at the time and are part of release `v1.0.0`. They affected only the
dataset's `README.md` (attribution and citation), `metadata.json` (creator, MoReBench license and citation) and
`DATA_DICTIONARY.md` (the `cost_usd` description), never the data files (see `docs/REPRODUCTION_REPORT.md`). For a new version, use Zenodo's "New version" on the record, so that the
all-versions DOI stays the same.

The archive records the commit it was exported with, and the repository records the archive's checksum, so
publishing takes two commits:

1. Commit the code. Then export, check and zip (commands below).
2. On Zenodo, create a new upload with `AlignmentStack_Paper_001_Data_v1.0.zip` and the metadata in
   `release/zenodo_metadata.json`, then publish it. Note the record number (`zenodo.org/records/<number>`;
   DOI `10.5281/zenodo.<number>`).
3. Set `ZENODO_RECORD` and `ARCHIVE_SHA256` (from `release/AlignmentStack_Paper_001_Data_v1.0.zip.sha256`) in
   `scripts/get_data.py`, and put the DOI in `README.md` and `paper/main.tex`. Commit, tag `v1.0.0` and push.
4. The workflow `Reproduce the paper` then downloads the published archive and reproduces the paper on Linux,
   Windows and macOS. Make the GitHub release `v1.0.0` once it passes.

Export, check and zip, with the database running:

```bash
mkdir -p release
docker compose run --rm --no-deps -T -u "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp/mpl \
    -e PGOPTIONS="-c default_transaction_read_only=on" -v "$PWD/release:/release" backend \
    python /repo/scripts/export_research_data.py --out /release/AlignmentStack_Paper_001_Data_v1.0
python scripts/validate_research_data.py release/AlignmentStack_Paper_001_Data_v1.0 \
    --morebench-csv data/morebench/morebench_public.csv
python scripts/reproduce_results.py release/AlignmentStack_Paper_001_Data_v1.0
cd release && zip -X -r -9 AlignmentStack_Paper_001_Data_v1.0.zip AlignmentStack_Paper_001_Data_v1.0 \
    && sha256sum AlignmentStack_Paper_001_Data_v1.0.zip > AlignmentStack_Paper_001_Data_v1.0.zip.sha256
```

`PGOPTIONS` makes the export's database session read-only. The export stops without writing anything if a
rubric title or a credential would end up in the files. It refuses to write into an existing folder: move the
old one away first. The data files are deterministic, so re-exporting the same database gives byte-identical
data files; only `metadata.json` (export time, commit) and the copied documentation change. The last
verification is recorded in `docs/REPRODUCTION_REPORT.md`.
