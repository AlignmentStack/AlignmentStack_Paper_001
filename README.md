# AlignmentStack Paper 001

**Evaluating Pluralistic Multi-Agent Moral Reasoning in Large Language Models**

Status: **Phase 1 (MoReBench integration) is implemented.** MORU and the ethicist agents are not built yet.

Phase 1 evaluates one MoReBench dilemma with one general-purpose agent (condition A),
scored by the official MoReBench judge prompt and scoring code. One model, `gpt-6-luna`,
is used for both the agent and the judge, with reasoning effort `medium` and max 15,000 output tokens.
`gpt-6-luna` does not support a temperature setting, so outputs are not deterministic.
See `backend/app/research_config.py`.

## Run everything with Docker (recommended)

```bash
cp .env.example .env        # then put your OPENAI_API_KEY in .env
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend API: http://localhost:8000 (interactive docs at /docs)
- PostgreSQL: localhost:5432

On first start the backend downloads the pinned MoReBench data into `data/` (checksum-verified)
and applies the database migrations. The repository is mounted read-only into the backend
container, so the code that runs is the code in git, and each evaluation records the correct commit.
Stop with `docker compose down`. Data is kept in the `pgdata` volume; `docker compose down -v` deletes it.

In the page: pick a scenario, check the worst-case cost, set a budget, and click **Run**. **Run makes paid API calls.**
**Stop** halts after the call in progress. **Resume** (optionally with a higher budget)
continues from where the run stopped.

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
| `backend/app/research_config.py` | **All research-critical settings**: model, reasoning effort, tokens, prices, dataset pins, prompts |
| `backend/app/benchmarks/morebench/loader.py` | Loads the pinned CSV; keeps scenario text and rubrics apart |
| `backend/app/benchmarks/morebench/official_scoring.py` | Official MoReBench scoring code, copied verbatim (MIT) |
| `backend/app/benchmarks/morebench/judge.py` | Judge prompt, and converts our rows for the official scoring code |
| `backend/app/agents/general.py` | Condition A agent (prompt + config only) |
| `backend/app/llm.py` | Direct OpenAI Responses API call, response parsing, cost |
| `backend/app/runner.py` | Runs one evaluation: budget check, stop, resume |
| `backend/app/db_models.py`, `backend/migrations/` | PostgreSQL tables (`evaluations`, `criterion_judgements`, `model_calls`) |
| `backend/app/main.py` | FastAPI endpoints |
| `frontend/src/` | One-page React + TypeScript research lab |
| `docs/MOREBENCH_INTEGRATION.md` | Methodology, differences from the official setup, limitations |
| `docs/SCORING_METHODOLOGY.md` | How to check a score by hand |

Benchmark data is downloaded to `data/`, which is gitignored and never committed.
