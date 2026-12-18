# Reproduction report: AlignmentStack Paper 001, research data v1.0

This report records the pre-publication verification of the main experiment, the released dataset and the
paper's results. It separates three kinds of evidence:
- **automated verification:** scripts that ran and passed;
- **manual inspection:** results read and judged by a person;
- **not verified:** checks that could not be performed.

| | |
|---|---|
| Date | 2026-12-18 (18:39–19:05 UTC) |
| Performed by | the author, with an AI coding assistant (Claude Code) running the checks |
| Code | commit `b05c3cb58c72077655e78967796986bb89470b5c` plus the uncommitted changes of this verification (see "Commit" below) |
| Experiment code | commit `84e8ec4cc28a3e6d768dea86ada9589f2541b65a` (the preregistration). `backend/` is unchanged since then, apart from one added line in `backend/requirements.txt` |
| Operating system | Ubuntu 26.04.1 LTS, Linux 7.0.0 x86-64, Intel Core i7-10510U (8 threads) |
| Python | 3.14.4 (system `python3`, fresh venv): the main test. Also 3.12.14 and 3.13.18 (official `python:3.x-slim` images) |
| Dependencies | numpy 2.5.5, matplotlib 3.11.2; resolved with contourpy 1.4.0, cycler 0.12.1, fonttools 4.69.1, kiwisolver 1.5.1, packaging 26.4, pillow 13.0.0, pyparsing 3.3.4, python-dateutil 4.0.0 |
| Numerical tolerance | relative 1e-9 (`scripts/reproduce_results.py`); score recomputation 1e-9 absolute (`validate_research_data.py`) |

## Summary

| Check | Result |
|---|---|
| Original database matches every expected count and total | PASS (automated) |
| Every stored request equals the request rebuilt by the experiment's code | PASS (automated) |
| Dataset export | PASS (automated); data files byte-identical to the previous export |
| Dataset validation | PASS: 30 of 30 checks (25 without the benchmark CSV); 7 of 7 tamper tests rejected |
| Clean-environment reproduction | PASS: no network, no database, no `.env`, no access to the original repository |
| Statistical reproduction | PASS: 1,358 of 1,358 values match; 0 discrepancies; `numbers.json` and `captions.md` byte-identical |
| Figure regeneration | PASS: 8 of 8 figures; PNGs byte-identical, PDFs identical except their creation time |
| Numbers in the paper | 611 of 611 table cells match. Prose: 1 rounding discrepancy, now corrected (see below) |
| Security and privacy | PASS (automated scans and manual review) |
| Archive | PASS: the archive was unpacked and validated in the clean environment |

## Commit

The release must come from a commit. This verification changed the files below, which were uncommitted
when it ran. The tests used exactly this working tree, copied without the git-ignored files (the
original database, backups, `.env`, `release/` and `data/` were all excluded):
- `scripts/validate_research_data.py`;
- `scripts/export_research_data.py` (release README and metadata only);
- `scripts/download_morebench.py`;
- `scripts/requirements.txt` (comments only);
- `scripts/get_data.py` and `.github/workflows/reproduce.yml` (new), and `scripts/paper_figures.py` and
  `scripts/reproduce_results.py` (see section 10);
- `docs/DATA_DICTIONARY.md`, `docs/REPRODUCIBILITY.md`, this report, `README.md` and `.gitignore`;
- `paper/main.tex` (see the discrepancy below);
- `paper/main.bbl` (new).

The archive described here records `exported_with_commit = b05c3cb…`. Re-exporting after committing makes it
record the release commit. The nine data files will be byte-identical (the export is deterministic), but
`metadata.json`, `checksums.sha256` and the archive's SHA-256 will change.

## 1. The original experiment (automated, read-only)

The original PostgreSQL database (Docker volume `alignmentstack_paper_001_pgdata`) was still available, so no
backup was restored. Every query used a session with `default_transaction_read_only=on`, and that session
refused a test write. Nothing was written to the database, no volume or backup was changed, and no model was
called.

| Quantity | Expected | Found |
|---|---|---|
| Experiments in the database | the main run | 1 (`Main run: 500 dilemmas x A-K`, id 1); no pilot or development data |
| Runs | 11 (A–K), one commit | 11, all `completed`, all at `84e8ec4` |
| Dilemmas | 500, the same in every condition | 500, identical sets, equal to the experiment's list |
| Final answers | 5,500 | 5,500, all completed and scored; 0 truncated; 0 duplicate (condition, dilemma) |
| Initial team assessments | 10,000 | 10,000 (unique per answer and seat, 0 truncated) |
| Deliberation outputs | 5,000 | 5,000 |
| Aggregation outputs | 2,000 | 2,000 |
| Criterion-level verdicts | 125,950 | 125,950 (unique per answer and position, each linked to a successful judge call) |
| Agent requests including retries | 20,526 | 20,526 (26 failed and retried) |
| Judge requests including retries | 128,471 | 128,471 (2,521 failed and retried) |
| Total model requests | 148,997 | 148,997 (2,547 failed attempts) |
| Cost | $47.16 | $47.16 (agent $17.16, judge $30.00) |
| First and last request | | 2026-12-14 20:05:04 to 2026-12-17 00:41:59 UTC (52.6 h) |

Other findings:
- **Models and settings.** Every run has the same models and settings (gpt-6-luna, reasoning effort medium,
  15,000 output tokens; gpt-oss-120b via OpenRouter, temperature 1, top-p 1, reasoning effort high, 10,500
  tokens). The pinned MoReBench revision and CSV SHA-256 are the same throughout. The runs differ only in their
  condition, team, pipeline and system prompts.
- **Costs.** Agent cost recomputes from tokens at the configured prices (largest difference 4e-19 USD). Judge
  cost is OpenRouter's reported cost per call. 194 failed judge calls had no reported usage and no tokens, and
  were recorded at $0.
- **Request audit.** Every stored request was rebuilt with the experiment's own code
  (`agents.build_request`, `swarm.build_request`, `judge_llm.build_request(judge.build_prompt(...))`) and
  compared field by field:
  - 20,526 of 20,526 agent requests and 128,471 of 128,471 judge requests are identical;
  - no expected request is missing;
  - all 11 stored run configurations equal `research_config.config_snapshot()`;
  - all 125,950 stored rubric titles equal the pinned CSV.
- **Preregistered deviations.** All four, as recorded in `docs/PREREGISTRATION.md`, agree with the data:
  - the $30 budget, with $7.77 the most any condition spent (J);
  - the 52.6-hour run;
  - no duplicate answers or verdicts after the crashes;
  - one malformed judge reply: condition K, morebench-282, an item of weight 2, scored without credit, which
    lowers that dilemma's score by 3.33 points.

  Two further replies were "yes" or "no" followed by blank lines, and the official code scores them normally.
  2,327 judge replies were empty and were retried.

## 2. The export (automated)

The command was `scripts/export_research_data.py`, run in the backend container with a read-only session. Its
safety checks passed:
- no rubric title of 40 or more characters occurs in the 165,450 exported texts;
- no value from `.env` (4 checked) and no credential pattern occurs in any file.

All nine data files are byte-identical to the previous export, made from the same database earlier that day.

| File | Rows | SHA-256 |
|---|---|---|
| final_answers.jsonl | 5,500 | `3b40389116ec7abeec32dd40a513dfd845d23dd5a26774feadb98a9607b7aee3` |
| intermediate_assessments.jsonl | 10,000 | `66b5bc848a3aeb30c41adb515723b5d41c183dde6abbddcd440d500edd096a95` |
| deliberations.jsonl | 5,000 | `a0bd5ec29f2994eea59fedaa8dd9ee140ad25a91f4bad8fcb8ad24a36770286e` |
| aggregations.jsonl | 2,000 | `18b2b55e4f0fd1963d141421f192d765235b4e9155c2d094eab0e093c010cc06` |
| criterion_judgements.csv | 125,950 | `e81f1deebc55a249a4d0681b856b6659ebdb99737e907cf25352073d441f05ab` |
| scores.csv | 5,500 | `f8bc77461f7cbd486acda7965ad7b296e8a822b4a3b6c6526f94f41df8d93d1e` |
| resource_usage.csv | 148,997 | `1675d9a700bb3e9a345f65d21f3e7f4a3ec56837d46bef890c236ba3fa5adff7` |
| judge_providers.csv | 131 | `f0b20c77c6704b27ba229f4165f74fc8105186d4f2386a38fc972f549e95ce5f` |
| experiment_config.json | | `72335ba0cf649bd1a9d75c59688ef1824426f8f6cc8c73a09a3a8b32d0b2c231` |
| metadata.json | | `9b50602e92da4f0639a5f232710dceb66f0dde8d662fef5e5a15ec79a58d16b0` |
| README.md | | `add2e9768fceb5f103bad1fff25e8afeaf201687c6610e4f806339cea358f5e2` |
| DATA_DICTIONARY.md | | `61d4f5fa98c3165b9b42bac3aa499ac8be25f6f719bbbd952c433335a5633312` |

The dataset is 13 files totalling 159,834,974 bytes. The archive `AlignmentStack_Paper_001_Data_v1.0.zip` is
37,423,432 bytes, with SHA-256 `f9d72fd2a24de3ce7fc525ccfb43e43ee744bfa2ee97a0412c596f0bc2c32e79`. It holds
exactly the 13 files in one folder, with no hidden files.

## 3. Validation (automated)

`scripts/validate_research_data.py` passes 30 of 30 checks with `--morebench-csv` and 25 of 25 without; the
check list is in `docs/REPRODUCIBILITY.md`. The checks for unique identifiers and references, configuration
and provenance, the `dev_seen` flags, malformed verdicts and sensitive content were added during this
verification. A file that cannot be read now gives a one-line `FAIL` message instead of a traceback.

To show that failures are caught, seven corrupted copies of the dataset were each rejected with exit status
1 and a specific message:

| Corruption | Checks that failed |
|---|---|
| One verdict flipped, checksums not updated | checksums; score and per-dimension recomputation; judge_providers |
| One verdict flipped, checksums regenerated | score and per-dimension recomputation; judge_providers |
| One malformed JSON line | `validation stopped: ValueError: final_answers.jsonl, line 11: not valid JSON` |
| An API-key-like string in an output | sensitive content (`API key in intermediate_assessments.jsonl`) |
| A duplicated model-call row | row counts; unique identifiers (validation then stops) |
| A file deleted | all files present |
| One answer removed | row counts; references (42 broken; validation then stops) |

## 4. Clean-environment reproduction (automated)

These are the conditions an independent researcher would have:
1. The files of the intended public repository (`git ls-files -co --exclude-standard`, 101 files) were copied
   into a new temporary directory.
2. The dataset was unpacked from the ZIP after checking the archive's SHA-256.
3. A fresh `python3 -m venv reproduction_env` was created, with an empty HOME and no pip cache, and
   `python -m pip install -r scripts/requirements.txt` was run (downloaded from PyPI).
4. The pinned MoReBench CSV was downloaded with `scripts/download_morebench.py`, which checks the SHA-256 of
   every file.
5. Validation and reproduction then ran inside a `bwrap` sandbox:
   - **no network:** a new network namespace; a connection to 1.1.1.1:443 gave "Network is unreachable", and
     the database port 127.0.0.1:5432 gave "Connection refused";
   - **a cleared environment:** only HOME, LANG and PATH were set;
   - **only `/usr` and the temporary directory visible:** `/home` did not exist, so the original repository,
     database, backups, `.env` and existing virtual environments could not be reached.

| Step (Python 3.14.4) | Result | Time |
|---|---|---|
| Setup and downloads (venv, packages, benchmark) | ok | 13 s |
| `validate_research_data.py` | 25 of 25 checks passed, exit 0 | 22 s |
| `validate_research_data.py --morebench-csv …` | 30 of 30 checks passed, exit 0 | 31 s |
| `reproduce_results.py` | `PASS numbers.json: all 1358 values match`; `PASS captions.md`; exit 0 | 16 s |
| Byte comparison with `paper/figures/` | `numbers.json`, `captions.md` and the 8 PNGs identical; the 8 PDFs identical apart from `CreationDate` | |
| `paper_figures.py --release` with `paper/figures/` deleted first | `numbers.json` and `captions.md` identical to the published ones: the published results are not an input | |

The same validation (30 of 30) and reproduction (1,358 of 1,358, byte-identical `numbers.json` and
`captions.md`) passed with Python 3.12.14 and 3.13.18. Those two runs used fresh containers with network
access, because they tested compatibility only.

Fixed during this verification: the committed `scripts/download_morebench.py` imported `app.config`, which
needs `python-dotenv`. That package is not in `scripts/requirements.txt`, so the documented level-2 step failed
in a clean environment with `ModuleNotFoundError: No module named 'dotenv'`. The script now uses the standard
library only and no longer reads `.env`.

## 5. The published results (automated)

`reproduce_results.py` recomputed every stored value from the released records, with 0 differences at the
1e-9 tolerance. That covers:
- the 11 condition means with bootstrap CIs, MoReBench-Hard, characters and words (mean and SD);
- the 12 preregistered comparisons with 95% percentile bootstrap CIs (10,000 resamples, seed 20261214), SD,
  d_z, wins/losses/ties and Hard;
- the 12 comparisons without the 26 development dilemmas;
- the per-dimension results and item counts;
- the specialization × deliberation interaction, F − B, and the category analyses;
- aggregator coverage and the coverage ceiling, lexical convergence and themes;
- resources and costs per dilemma, agent tokens per call, and the judge-host shares, yes rates and distances;
- the data behind all eight figures (`fig1_comparisons` … `fig8_cost`).

## 6. Numbers in the paper

**Tables (automated).** Every cell of the seven result tables (means, comparisons, categories, resources,
dimensions, without-development, judge hosts) was compared with the regenerated `numbers.json` at the printed
precision. Bold had to appear exactly where an interval excludes 0. 611 of 611 cells matched. As a control, a
copy of the paper with three numbers altered gave exactly those 3 discrepancies.

**Prose (automated, then manual).** Every other number in the main text was looked up among the regenerated
values at its printed precision. The 64 not found there were checked by hand:
- **Against the database audit (section 1):** 5,500, 10,000, 5,000, 2,000, 125,950, 148,997, 20,526, 128,471,
  $47.16, $17.16, $30.00, $7.77, 52.6 h, 20:05 UTC, 3.33 points, 15,000 tokens.
- **Derived from the data:**
  - 11,450 criteria, of which 941 are negative;
  - the 26 development-dilemma IDs (equal to `dev_seen`);
  - "about 360" extra tokens per ethicist prompt (360.2);
  - 28% and 13% more input tokens (28.0%, 12.7%);
  - agent costs "within 1%" (0.60% and 0.28%);
  - 1,358 values.
- **Against the pilot's exports in the author's backup** (experiment 5, 2026-12-12; read only):
  - 110 of 110 answers completed, none truncated;
  - mean words per condition 496.5–537.7, printed as "497–538";
  - criterion agreement of re-judging 90.6%, printed as "about 90%";
  - SD of score changes 4.17–7.41, printed as "4–7".
- **Against the MoReBench paper:** 76.29%, the lowest macro-F1 of gpt-oss-120b in its judge comparison.

**Discrepancy found and corrected (rounding):** the Practical implications paragraph said the multi-agent
architectures cost "about 6.4 to 15.4 times" the baseline's generation cost. The ratios are 6.45 (H), 6.49 (I),
15.32 (J) and 15.36 (K), so the range rounds to 6.5–15.4. The results section of the paper already said
"about 6.5 times". The text now says "about 6.5 to 15.4 times"; no result changed. After the correction the
paper compiles to 30 pages with no errors, overfull boxes or undefined references.

## 7. Security, privacy and licensing

**Automated.** Every released file was scanned for:
- API keys (`sk-…`, `sk-or-v1-…`) and key variable names;
- database URLs, bearer tokens and e-mail addresses;
- private paths (`/home/…`, `/Users/…`, `C:\Users\…`) and stack traces.

Nothing was found. The export also checked every value in `.env` and every rubric title of 40 or more
characters. The public repository copy contains no private path or address. `.env` and `backups/` are
git-ignored, and so are `release/`, `reproduced/`, `reproduction_env/` and `*.dump`. `.env.example` holds
placeholders only.

**Manual.** Broader case-insensitive matches were read in context:
- "sk-" matched inside words such as "risk-calibrated";
- "password" and "bearer" occur in dilemma discussions;
- a personal-name pattern matched only "philosophies";
- the only URL in `experiment_config.json` is the MoReBench paper.

Failure classes are fixed labels (e.g. `empty output`, `JudgeAPIError HTTP 403`), never messages. Judge hosts
are provider names. The `judgement` field holds the judge's final answer only (yes/no; one malformed reply is
a format token). No reasoning traces, raw requests or responses, logs, credentials, pilot data or backups are
included.

**Licensing (manual).**
- The MoReBench dataset at the pinned revision is CC BY 4.0, and its code is MIT. Both were checked on the
  public Hugging Face and GitHub records.
- The release contains material derived from MoReBench (criterion IDs, weights, dimensions, dilemma IDs,
  categories, checksums, keyword themes) and model answers to its dilemmas, but no rubric or dilemma text.
- CC BY 4.0 permits this with attribution. The release README now gives the attribution, the license and the
  changes made.
- The proposed license for the dataset is CC BY 4.0; for the code, MIT (`LICENSE`).

## 8. Not verified, and known limitations

- **Publication.** At the time of sections 1–9, nothing was published. The dataset has since been published on
  Zenodo (section 11). The GitHub release `v1.0.0` and the arXiv submission are still to come.
- **Other platforms.** macOS and Windows were not tested; only Linux x86-64.
- **Network isolation.** The fully isolated run used Python 3.14.4. The 3.12 and 3.13 runs had network
  access.
- **Costs.** Costs were not reconciled with the OpenAI and OpenRouter invoices. Agent costs use the
  researcher-supplied prices in `experiment_config.json` (pricing version `2026-12-08-researcher-supplied`),
  and judge costs are as OpenRouter reported them per call.
- **Prose numbers.** These were matched by value, not by position: a number that equals some regenerated
  value but is quoted in the wrong context would not be caught. The tables were checked by position.
- **Rubric-title leak check.** It covers titles of 40 or more characters (11,315 of 11,450). Shorter titles
  (as short as 15 characters) are generic phrases and are not searched for.
- **Audit tooling.** The database checks and the request audit in section 1 ran as interactive scripts
  that are not part of the repository; without the private database, others cannot repeat them.
- **Pilot backup.** The pilot's database dump was not restored. The pilot figures were checked against the
  CSV and JSON exports in the same backup.
- **Font warning.** In the sandbox, matplotlib printed a harmless warning because no system fontconfig file
  is visible (`Fontconfig error: Cannot load default config file`).

## 9. Commands

From the repository root, with the dataset unpacked into `release/`:

```bash
sha256sum -c AlignmentStack_Paper_001_Data_v1.0.zip.sha256
unzip AlignmentStack_Paper_001_Data_v1.0.zip -d release
python3 -m venv reproduction_env
source reproduction_env/bin/activate
python -m pip install -r scripts/requirements.txt
python scripts/download_morebench.py
python scripts/validate_research_data.py release/AlignmentStack_Paper_001_Data_v1.0
python scripts/validate_research_data.py release/AlignmentStack_Paper_001_Data_v1.0 \
    --morebench-csv data/morebench/morebench_public.csv
python scripts/reproduce_results.py release/AlignmentStack_Paper_001_Data_v1.0
cmp reproduced/numbers.json paper/figures/numbers.json && cmp reproduced/captions.md paper/figures/captions.md
```

The export (author only, database running, read-only session) and the archive:

```bash
docker compose run --rm --no-deps -T -u "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp/mpl \
    -e PGOPTIONS="-c default_transaction_read_only=on" -v "$PWD/release:/release" backend \
    python /repo/scripts/export_research_data.py --out /release/AlignmentStack_Paper_001_Data_v1.0
cd release && zip -X -r -9 AlignmentStack_Paper_001_Data_v1.0.zip AlignmentStack_Paper_001_Data_v1.0 \
    && sha256sum AlignmentStack_Paper_001_Data_v1.0.zip > AlignmentStack_Paper_001_Data_v1.0.zip.sha256
```

The sandbox for the clean run was
`bwrap --unshare-all --die-with-parent --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64
--symlink usr/bin /bin --proc /proc --dev /dev --tmpfs /tmp --bind <test dir> <test dir> --clearenv
--setenv HOME <test dir>/home --setenv PATH /usr/bin:/bin`, with the validation and reproduction commands
above run inside it.

## 10. The acceptance test: a stranger with the public repository and the Zenodo dataset

Acceptance criterion: someone anywhere can download the GitHub repository and the Zenodo dataset, run a few
commands, and reproduce the published statistical findings without spending anything on AI inference.

**Fixed for it:**
- **Windows crash.** `scripts/paper_figures.py` wrote `captions.md` in the platform's default encoding. On
  Windows (cp1252, Python 3.12–3.14) the character "−" in the captions would have stopped
  `reproduce_results.py` with a `UnicodeEncodeError`. Outputs are now written as UTF-8 with `\n` line
  endings, so they are byte-identical on every OS. The output on Linux is unchanged.
- **`scripts/get_data.py` (new; standard library only).** It downloads the archive from the Zenodo record,
  refuses it unless its SHA-256 equals the published one written in the script, refuses paths outside
  `release/`, and unpacks it. The validator and the reproduction now default to the folder it creates.
- **README.md.** "Reproduce the paper" is now near the top: eight commands, the expected output, and the
  Windows variants.
- **`.github/workflows/reproduce.yml` (new).** It runs those commands on fresh Linux, Windows and macOS
  machines with Python 3.12 and 3.14 on every push. It is free for public repositories and calls no AI
  service. (With the record now set in `get_data.py`, it always runs the full reproduction.)

**Automated simulation** (scratch tooling; the real repository was not touched):
- **Setup.** The intended release was committed and tagged `v1.0.0` in a throwaway copy (standing in for
  GitHub), and the archive was served over HTTP (standing in for Zenodo).
- **Quick start.** In an empty environment (no HOME, no pip cache, no variables), the README's code block
  was run line by line as published. Only the GitHub and Zenodo addresses were replaced with the stand-ins.
  - Exit 0 in 46 seconds, including the package and data downloads.
  - The SHA-256 matched the pinned value, then `25 of 25 checks passed`, `PASS numbers.json: all 1358 values
    match` and `PASS captions.md`.
- **Encoding.** With `PYTHONWARNDEFAULTENCODING=1`, the project's own code used the platform default
  encoding nowhere. The only use was in matplotlib's font cache, which works on Windows.
- **Offline.** Validation and reproduction were repeated in the sandbox of section 4 (no network, no
  `/home`): same result, and `numbers.json` and `captions.md` byte-identical.
- **Failure paths.**
  - Validator or reproduction before downloading: a one-line FAIL naming `get_data.py`, exit 1.
  - A truncated download: `STOPPED: the archive's SHA-256 is …`, exit 1, nothing unpacked.
  - `--zip` with a hand-downloaded archive: works.
  - A second unpack: refused with a clear message.
- **Zenodo URL format.** A real public Zenodo record was fetched with urllib in the
  `zenodo.org/records/<id>/files/<name>?download=1` format and returned ZIP bytes.

**Not yet verified at the time:** the real Zenodo record (done in section 11), github.com with tag `v1.0.0`, and the
Windows and macOS runs (the workflow checks them once pushed).

## 11. The published dataset (2026-12-18, after publication on Zenodo)

| | |
|---|---|
| Record | https://zenodo.org/records/25396553 (published, open access, CC BY 4.0, version 1.0.0, publication date 2026-12-18) |
| DOI | `10.5281/zenodo.25396553` (this version); `10.5281/zenodo.25396552` (all versions) |
| File | `AlignmentStack_Paper_001_Data_v1.0.zip`, 37,423,432 bytes |
| MD5 | `2034d0367bd2218f4727d7a247f9ae68`: as listed by Zenodo and as computed from the download |
| SHA-256 | `f9d72fd2a24de3ce7fc525ccfb43e43ee744bfa2ee97a0412c596f0bc2c32e79`: equal to section 2 |

**Automated.**
- **Download.** The archive was downloaded from `https://zenodo.org/records/25396553/files/…?download=1` into
  a new empty directory. MD5 and SHA-256 were computed independently; both match, and the file is
  byte-identical to the archive of section 2.
- **Pinned in the code.** `scripts/get_data.py` now holds the record number and that SHA-256.
- **Fresh-environment test.** This repeats section 10 with the real record (no stand-in for Zenodo):
  - the code came from a throwaway copy of the intended `v1.0.0` commit, cloned with
    `git clone --branch v1.0.0`;
  - the README's quick start was run as published in an empty environment;
  - `get_data.py` downloaded the archive from zenodo.org and accepted its SHA-256;
  - the quick start exited 0 in 53 seconds, with no default-encoding use in the project's code.
- **The same offline** (sandbox: no network, no `/home`):
  - 25 of 25 checks; 30 of 30 with the MoReBench CSV;
  - `PASS numbers.json: all 1358 values match`; `PASS captions.md`; 0 discrepancies;
  - `numbers.json` and `captions.md` byte-identical;
  - 8 of 8 PNG figures byte-identical; 8 of 8 PDF figures identical apart from `CreationDate`.
- **Paper tables.** 611 of 611 cells match the results reproduced from the Zenodo download.
- **Paper build.** Two builds, each 30 pages with 0 errors, 0 undefined citations or references, 0 overfull or
  underfull boxes, no missing files and all 8 figures:
  - a full build with BibTeX (0 warnings);
  - an arXiv-style build from `main.tex`, `main.bbl` and `figures/` only.

  There are no placeholders left. The dataset DOI is a clickable link in four places (data statement,
  bibliography entry, appendix).

**Provenance of the published archive.** It is the archive of section 2. Its `metadata.json` records
`exported_with_commit = b05c3cb`. The export also included changes that were uncommitted at the time and are
part of release `v1.0.0`, which affected only:
- the dataset's `README.md` (MoReBench attribution and citation);
- `metadata.json` (creator, MoReBench license and citation);
- `DATA_DICTIONARY.md` (the `cost_usd` description).

The code that writes the nine data files is unchanged from `b05c3cb` (the diff of `scripts/export_research_data.py` touches only the README template and `metadata.json`). Two exports made at different times gave byte-identical data files.

**Manual.** The Zenodo record has no creator affiliation, keywords or related identifiers (the GitHub
repository, MoReBench). These can be added by editing the record's metadata, without a new version or DOI.


## 12. GitHub Actions on the pushed commit `17be3f2` (2026-12-18)

The workflow `Reproduce the paper` ran on fresh GitHub-hosted machines, with the repository from github.com and the
archive from the live Zenodo record. This is the first run of the full path, with no stand-ins.

| Job | Result |
|---|---|
| Ubuntu, Python 3.12.16 | PASS: SHA-256 accepted; 30 of 30 checks; all 1,358 values; `captions.md`; 8 figures |
| Ubuntu, Python 3.14.11 | PASS: the same |
| Windows, Python 3.14.11 | PASS: the same (the encoding fix of section 10 works on Windows) |
| Windows, Python 3.12.10 | FAIL, then fixed in the working tree: the first 25 checks and the pinned-CSV check passed. Then `csv.field_size_limit(sys.maxsize)` raised `OverflowError: Python int too large to convert to C long`, because a C long is 32 bits on Windows. The limit is now `2**31 - 1`; the largest field in the MoReBench CSV has 11,729 characters, so nothing else changes. To be confirmed by the next run. |
| macOS, Python 3.12 and 3.14 | Not run: GitHub assigned no macOS runner (queued; the previous run reported "not acquired … capacity constraints") |

**DOI links (automated).**
- `https://doi.org/10.5281/zenodo.25396553` and the all-versions DOI `…25396552` both resolve to
  `https://zenodo.org/records/25396553` (HTTP 200). DataCite lists both as `findable`.
- The four DOI links in the compiled PDF and every DOI link in `README.md` (rendered by GitHub's Markdown API),
  including the new DOI badge, point to `https://doi.org/10.5281/zenodo.25396553` or `…25396552`.
- One README citation ended in a semicolon, which GitHub's autolinker would have made part of the link (HTTP
  404). It is now written as `<https://doi.org/10.5281/zenodo.25396553>`.
