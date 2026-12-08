# AlignmentStack Paper 001

**Evaluating Pluralistic Multi-Agent Moral Reasoning in Large Language Models**

Status: **Phases 1 (MoReBench integration), 2 (batch runs, gpt-oss-120b judge) and 3 (five individual
ethicist agents) are implemented.** The ethicist prompts are drafts awaiting the researcher's approval;
until then conditions B-F refuse to run. The swarms are not built yet. MORU is not used.

An agent answers MoReBench dilemmas, and the answers are scored with the official MoReBench judge prompt
and scoring code. Conditions: **A** single general agent; **B-F** individual utilitarian, deontologist,
virtue ethicist, care ethicist and long-term consequentialist (same user message as A plus their own
system prompt; see `docs/EXPERIMENTAL_CONDITIONS.md`).
- **Agent:** `gpt-6-luna` (OpenAI), reasoning effort `medium`, max 15,000 output tokens. It does not
  support a temperature setting, so its outputs are not deterministic.
- **Judge:** `openai/gpt-oss-120b` through OpenRouter (the judge MoReBench validated, official settings), temperature 1,
  reasoning effort `high`, max 10,500 output tokens, 5 calls at once.
- **Single evaluation:** one dilemma, every call sent directly.
- **Run:** many dilemmas (all 500, a random draw of eligible ones, or a list of IDs). Answers are generated through the
  OpenAI Batch API (half price) in chunks of 50, and each chunk is judged in real time as soon as its
  answers arrive. Runs survive a backend restart.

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

In the page (every Run / Start / Re-judge button makes paid API calls):
- **Single evaluation:** pick a scenario, set a budget, click **Run**.
- **Run:** choose all 500 dilemmas, N eligible dilemmas drawn at random, or a list of IDs, set a budget and the dilemmas per batch, click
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

## Tests (never call the real API)

```bash
cd backend && ../.venv/bin/python -m pytest -v      # needs `docker compose up -d`
cd frontend && npm run build                         # type-check + build
```

## Layout

| Path | What it is |
|---|---|
| `backend/app/research_config.py` | **All research-critical settings**: agent and judge models and settings, prices, dataset pins, prompts, development-only dilemmas |
| `backend/app/benchmarks/morebench/loader.py` | Loads the pinned CSV; keeps scenario text and rubrics apart |
| `backend/app/benchmarks/morebench/official_scoring.py` | Official MoReBench scoring code, copied verbatim (MIT) |
| `backend/app/benchmarks/morebench/judge.py` | Judge prompt, and converts our rows for the official scoring code |
| `backend/app/agents/__init__.py` | Builds the generation request for any condition (A-F); refuses unapproved ethicists |
| `backend/app/agents/general.py` | Condition A agent (prompt + config only) |
| `backend/app/agents/ethicists.py` | Conditions B-F: the five ethicist agents (prompts live in `research_config.py`) |
| `backend/app/llm.py` | Agent model: OpenAI Responses API calls and Batch API, response parsing, cost |
| `backend/app/judge_llm.py` | Judge model: gpt-oss-120b via OpenRouter |
| `backend/app/runner.py` | Runs one evaluation: stop/budget checks, parallel judging, scoring, resume, re-judge |
| `backend/app/run_runner.py` | Runs many dilemmas: batches, restart recovery, stop, budget, resume |
| `backend/app/db_models.py`, `backend/migrations/` | PostgreSQL tables (`runs`, `batches`, `evaluations`, `criterion_judgements`, `model_calls`) |
| `backend/app/main.py` | FastAPI endpoints |
| `frontend/src/` | One-page React + TypeScript research lab |
| `docs/MOREBENCH_INTEGRATION.md` | Methodology, differences from the official setup, limitations |
| `docs/SCORING_METHODOLOGY.md` | How to check a score by hand |
| `docs/EXPERIMENTAL_CONDITIONS.md` | Conditions A-F, how the ethicist prompts were written, approval, pilot |

Benchmark data is downloaded to `data/`, which is gitignored and never committed.


MAKE SURE TO BACKUP!

To backup the database run:
docker compose exec -T postgres pg_dump -U alignmentstack -Fc alignmentstack \
    > ~/alignmentstack_backups/paper001_$(date +%Y-%m-%d_%H%M).dump

run this to restore the backup:
docker compose exec -T postgres pg_restore -U alignmentstack -d alignmentstack --clean --if-exists \
    < ~/alignmentstack_backups/paper001_2026-12-07_1537.dump

