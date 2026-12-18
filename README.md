# AlignmentStack Paper 001

[![Dataset DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25396553.svg)](https://doi.org/10.5281/zenodo.25396553)

**Evaluating Pluralistic Multi-Agent Moral Reasoning in Large Language Models**

Status: **Phases 1 (MoReBench integration), 2 (batch runs, gpt-oss-120b judge), 3 (five individual
ethicist agents), 4 (pluralistic agent and agent teams) and 6 (experiments and the results dashboard)
are implemented, the 10-dilemma pilot across A-K is done (2026-12-12; no prompt changed), and the
preregistered main run of all 500 dilemmas × A-K ran from 2026-12-14 20:05 to 2026-12-17 00:42 UTC and is written up in `paper/`.**
MORU is not used.

## Reproduce the paper

Anyone can recompute every number, table and figure of the paper from the published research data, for free:
no AI inference, API key, account, database or Docker. You need git and Python 3.12 or newer, on Linux, macOS or
Windows. It takes about 5 minutes, and only the downloads use the network.

```bash
git clone --branch v1.0.0 https://github.com/AlignmentStack/AlignmentStack_Paper_001.git
cd AlignmentStack_Paper_001
python3 -m venv reproduction_env
source reproduction_env/bin/activate      # Windows: reproduction_env\Scripts\activate
python -m pip install -r scripts/requirements.txt
python scripts/get_data.py                # downloads the dataset from Zenodo (37 MB) and checks its SHA-256
python scripts/validate_research_data.py  # every file intact; every score recomputes from its verdicts
python scripts/reproduce_results.py       # every number and figure, compared with the published ones
```

On Windows, use `python` instead of `python3`. The last lines should be `25 of 25 checks passed`, then
`PASS  numbers.json: all 1358 values match` and `PASS  captions.md`. The figures, `numbers.json` and
`captions.md` are written to `reproduced/`.

- Dataset: *AlignmentStack Paper 001 — Pluralistic Multi-Agent Moral Reasoning on MoReBench*, version 1.0.0, Zenodo,
  [doi:10.5281/zenodo.25396553](https://doi.org/10.5281/zenodo.25396553) (all versions:
  [doi:10.5281/zenodo.25396552](https://doi.org/10.5281/zenodo.25396552)), CC BY 4.0. The file is
  `AlignmentStack_Paper_001_Data_v1.0.zip`, 37,423,432 bytes, SHA-256
  `f9d72fd2a24de3ce7fc525ccfb43e43ee744bfa2ee97a0412c596f0bc2c32e79` (MD5 `2034d0367bd2218f4727d7a247f9ae68`).
- To also check the data against the MoReBench benchmark itself (5 more checks, also free), see
  `docs/REPRODUCIBILITY.md`, which also has the expected output and troubleshooting.
- `docs/REPRODUCTION_REPORT.md` records the last independent verification.
- The GitHub Actions workflow `Reproduce the paper` runs these commands on Linux, Windows and macOS on every
  push.

An agent (or a team of agents) answers MoReBench dilemmas, and the final answers are scored with the
official MoReBench judge prompt and scoring code. Conditions (see `docs/EXPERIMENTAL_CONDITIONS.md`):
- **A** single general agent; **B-F** individual utilitarian, deontologist, virtue ethicist, care
  ethicist and long-term consequentialist; **G** single agent weighing all five standpoints.
- **H** 5 general agents + aggregator; **I** the 5 ethicists + the same aggregator (the primary
  comparison is I vs H); **J** the 5 ethicists deliberate once, then aggregate; **K** the same with
  5 general agents (the control for J).
- **Agent:** `gpt-6-luna` (OpenAI), reasoning effort `medium`, max 15,000 output tokens. It does not
  support a temperature setting, so its outputs are not deterministic.
- **Judge:** `openai/gpt-oss-120b` through OpenRouter (the judge MoReBench validated, official settings), temperature 1,
  reasoning effort `high`, max 10,500 output tokens, 5 calls at once.
- **Single evaluation:** one dilemma, every call sent directly.
- **Run:** many dilemmas (all 500, a random draw, or a list of IDs). By default answers are generated through the
  OpenAI Batch API (half price) in chunks of 50, and each chunk is judged in real time as soon as its
  answers arrive. Runs survive a backend restart. A run can instead send its requests directly (full
  price, results right away) by unticking "Use the OpenAI Batch API".
- **Experiment (Phase 6):** one run per condition on exactly the same dilemmas, started and stopped
  together (direct calls: the conditions go one after another). Its pages show live progress, results
  charts (scores, paired differences for the planned comparisons, rubric dimensions, lengths, costs,
  quality checks, projection for 500 dilemmas), one dilemma across all conditions (rubric criterion by
  criterion, every team step, what each deliberating seat changed), judge noise (re-judging the same
  answers) and CSV exports for the analysis.
- **Long runs:** a run of a direct-call experiment that fails (for example the judge API is down) is
  resumed automatically after 5, 15 and 30 minutes before the experiment moves on. Re-judge runs go
  one after another. The containers restart by themselves after a crash or reboot, and the experiment
  continues where it was.
- **Mock data:** `.venv/bin/python scripts/mock_data.py seed | simulate | clear` fills the database with
  INVENTED experiments to show the dashboard. Mock rows are marked, never make API calls and are
  ignored by cost estimates. Wipe the database before the real pilot.

See `backend/app/research_config.py`.

## Run everything with Docker (recommended)

```bash
cp .env.example .env        # then put your OPENAI_API_KEY and OPENROUTER_API_KEY in .env
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend API: http://localhost:8000 (interactive docs at /docs)
- PostgreSQL: localhost:5432

On first start the backend downloads the pinned MoReBench data into `data/` (checksum-verified)
and applies the database migrations. The repository is mounted read-only into the backend
container, so the code that runs is the code in git, and each evaluation records the correct commit.
Stop with `docker compose down`. Data is kept in the `pgdata` volume; `docker compose down -v` deletes it.

The backend does **not** reload when code changes, so code cannot change under a running experiment.
After editing backend code, run `docker compose restart backend`. Only for development with nothing
running: `BACKEND_RELOAD=1 docker compose up -d backend`.

In the page (every Run / Start / Re-judge button makes paid API calls):
- **Single evaluation:** pick a scenario, set a budget, click **Run**.
- **Run:** choose all 500 dilemmas, N dilemmas drawn at random, or a list of IDs, set a budget and the dilemmas per batch, click
  **Start run**. Batches can take up to 24 hours at OpenAI; the page shows each batch's status.
- **Re-judge:** on a finished evaluation, judge its saved response again with the current judge.
- **Stop** sends nothing new (and cancels a run's batch in progress); calls already in flight finish.
  When the money spent reaches the budget, nothing new is sent either. **Resume** (optionally with a
  higher budget) continues from where it stopped and never redoes saved work.
- If the backend restarts, a run that was running starts again by itself and reconnects to its OpenAI batches.

## Run without Docker (database still in Docker)

```bash
docker compose up -d postgres
python -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
.venv/bin/python scripts/download_morebench.py
cd backend && ../.venv/bin/alembic upgrade head && ../.venv/bin/uvicorn app.main:app --port 8000
cd frontend && npm install && npm run dev
```

## Paper, research data and reproduction

The preprint is `paper/main.tex` (bibliography `paper/Paper001.bib`, figures in `paper/figures/`). The research
data (every answer, team step, criterion-level verdict, score, and the tokens, cost and judge host of every call;
no rubric or dilemma text) is published separately on Zenodo as `AlignmentStack_Paper_001_Data_v1.0.zip`
([doi:10.5281/zenodo.25396553](https://doi.org/10.5281/zenodo.25396553)). To reproduce the paper from it, see "Reproduce the paper" above. See `docs/REPRODUCIBILITY.md` (step by step, expected output, troubleshooting, validating against MoReBench,
making a release), `docs/DATA_DICTIONARY.md` (every field) and `docs/REPRODUCTION_REPORT.md` (the last
independent verification).

## License

The code is released under the MIT License (`LICENSE`). `backend/app/benchmarks/morebench/official_scoring.py`
is copied verbatim from MoReBench and keeps its own MIT license (copyright the MoReBench authors). The MoReBench
dataset (CC BY 4.0) is not part of this repository. The released research data is licensed under CC BY 4.0
(see its `metadata.json`). It is derived in part from MoReBench (criterion IDs, weights and dimensions, dilemma
IDs, categories and checksums), with attribution in its `README.md`.

To cite: the paper; the dataset, Taylor, A. (2026). *AlignmentStack Paper 001 — Pluralistic Multi-Agent Moral
Reasoning on MoReBench* (Version 1.0.0) [Data set]. Zenodo. <https://doi.org/10.5281/zenodo.25396553>; and MoReBench
(Chiu et al., arXiv:2510.16380). `CITATION.cff` has the same information for GitHub's "Cite this repository".

## Tests (never call the real API)

```bash
cd backend && ../.venv/bin/python -m pytest -v      # needs `docker compose up -d`
cd frontend && npm run build                         # type-check + build
```

## Layout

| Path | What it is |
|---|---|
| `backend/app/research_config.py` | **All research-critical settings**: agent and judge models and settings, prices, dataset pins, prompts |
| `backend/app/benchmarks/morebench/loader.py` | Loads the pinned CSV; keeps scenario text and rubrics apart |
| `backend/app/benchmarks/morebench/official_scoring.py` | Official MoReBench scoring code, copied verbatim (MIT) |
| `backend/app/benchmarks/morebench/judge.py` | Judge prompt, and converts our rows for the official scoring code |
| `backend/app/agents/__init__.py` | Builds the generation request for any condition (A-F); refuses unapproved ethicists |
| `backend/app/agents/general.py` | Condition A agent (prompt + config only) |
| `backend/app/agents/ethicists.py` | Conditions B-F: the five ethicist agents (prompts live in `research_config.py`) |
| `backend/app/agents/swarm.py` | Conditions H-K: the requests for each step (assessment, deliberation, aggregation) |
| `backend/app/llm.py` | Agent model: OpenAI Responses API calls and Batch API, response parsing, cost |
| `backend/app/judge_llm.py` | Judge model: gpt-oss-120b via OpenRouter |
| `backend/app/runner.py` | Runs one evaluation: stop/budget checks, parallel judging, scoring, resume, re-judge |
| `backend/app/run_runner.py` | Runs many dilemmas: batches, restart recovery, stop, budget, resume, re-judge runs |
| `backend/app/experiments.py` | Experiments: one run per condition on the same dilemmas; start, stop, resume |
| `backend/app/analysis.py` | Read-only: live progress, results, dilemma view, judge noise, estimates, CSV |
| `backend/app/api_experiments.py` | Experiment endpoints |
| `scripts/mock_data.py` | Invented demo data for the dashboard (no API calls) |
| `backend/app/db_models.py`, `backend/migrations/` | PostgreSQL tables (`runs`, `batches`, `evaluations`, `criterion_judgements`, `model_calls`, `agent_outputs`, `experiments`) |
| `backend/app/main.py` | FastAPI endpoints |
| `frontend/src/` | React + TypeScript research lab: `pages/` (experiments, runs, single evaluations), `charts.tsx` (Recharts), `theme.ts` (colours) |
| `docs/MOREBENCH_INTEGRATION.md` | Methodology, differences from the official setup, limitations |
| `docs/SCORING_METHODOLOGY.md` | How to check a score by hand |
| `docs/EXPERIMENTAL_CONDITIONS.md` | Conditions A-F, how the ethicist prompts were written, approval, pilot |
| `scripts/paper_figures.py` | Every number, table and figure of the paper, from the database or from the released data |
| `scripts/export_research_data.py` | Exports the sanitized research data (read-only; checks for rubric text and credentials) |
| `scripts/get_data.py` | Downloads the published dataset from Zenodo, checks its SHA-256 and unpacks it into `release/` |
| `scripts/validate_research_data.py`, `scripts/reproduce_results.py` | Check the released data; reproduce the paper from it |
| `.github/workflows/reproduce.yml` | Reproduces the paper from the published data on Linux, Windows and macOS on every push |
| `docs/REPRODUCIBILITY.md`, `docs/DATA_DICTIONARY.md` | How to reproduce; the released files and fields |
| `docs/REPRODUCTION_REPORT.md` | The clean-environment verification of the release (2026-12-18) |
| `docs/PREREGISTRATION.md` | Main-run plan: hypotheses, comparisons, analysis, exclusions, budget (final, 2026-12-14) |

Benchmark data is downloaded to `data/`, which is gitignored and never committed. So are `release/` (the exported
research data, published on an archive instead), `reproduced/` and `reproduction_env/`.


MAKE SURE TO BACKUP!

To backup the database run:
docker compose exec -T postgres pg_dump -U alignmentstack -Fc alignmentstack \
    > ~/alignmentstack_backups/paper001_$(date +%Y-%m-%d_%H%M).dump

run this to restore the backup:
docker compose exec -T postgres pg_restore -U alignmentstack -d alignmentstack --clean --if-exists \
    < ~/alignmentstack_backups/paper001_2026-12-07_1537.dump

