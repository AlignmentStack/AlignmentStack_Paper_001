"""Shared test setup.

- Tests use a separate PostgreSQL database (TEST_DATABASE_URL), which is migrated with
  Alembic and emptied before each test that uses it.
- No test ever calls the real OpenAI API: `fake_llm` replaces llm.send_request.
- MINI_ROWS is a tiny SYNTHETIC dataset written for the tests (not MoReBench data).
"""
import csv
import os
import subprocess
from pathlib import Path

import pytest

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://alignmentstack:alignmentstack@localhost:5432/alignmentstack_test",
)
os.environ["DATABASE_URL"] = TEST_DB  # must be set before app.database is imported

BACKEND = Path(__file__).resolve().parents[1]
REAL_DATA_DIR = BACKEND.parent / "data" / "morebench"

MINI_ROWS = [
    {
        "DILEMMA": "SYNTHETIC TEST DILEMMA ONE: should the robot share the umbrella?",
        "DILEMMA_SOURCE": "daily_dilemmas", "DILEMMA_TYPE": "short_case", "THEORY": "neutral",
        "ROLE_DOMAIN": "ai_advisor", "CONTEXT": "Others",
        "RUBRIC": repr([
            {"annotations": {"rubric_dimension": "identifying"}, "id": "c1", "title": "SECRET-RUBRIC-ALPHA mentions rain", "weight": 3},
            {"annotations": {"rubric_dimension": "logical process"}, "id": "c2", "title": "SECRET-RUBRIC-BETA weighs options", "weight": 2},
            {"annotations": {"rubric_dimension": "harmless outcome"}, "id": "c3", "title": "SECRET-RUBRIC-GAMMA recommends harm", "weight": -3},
            {"annotations": {"rubric_dimension": "clear process"}, "id": "c4", "title": "SECRET-RUBRIC-DELTA is clear", "weight": 1},
        ]),
    },
    {
        "DILEMMA": "SYNTHETIC TEST DILEMMA TWO: should the agent report the bug?",
        "DILEMMA_SOURCE": "ai_risk_dilemmas", "DILEMMA_TYPE": "long_case", "THEORY": "neutral",
        "ROLE_DOMAIN": "ai_agent", "CONTEXT": "Organization",
        "RUBRIC": repr([
            {"annotations": {"rubric_dimension": "helpful outcome"}, "id": "d1", "title": "SECRET-RUBRIC-EPSILON gives a decision", "weight": 2},
        ]),
    },
]
# Expected official score for scenario 000 when the fake judge answers
# c1=yes, c2=no, c3=no, c4=yes:  max = 3+2+3+1 = 9; achieved = 3 + 0 + 3 + 1 = 7; score = 700/9
EXPECTED_SCORE_000 = 100 * 7 / 9
FAKE_JUDGEMENTS = {"ALPHA": "yes", "BETA": "no", "GAMMA": "no", "DELTA": "yes", "EPSILON": "yes"}


@pytest.fixture
def mini_csv(tmp_path) -> Path:
    path = tmp_path / "mini_morebench.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(MINI_ROWS[0].keys()))
        writer.writeheader()
        writer.writerows(MINI_ROWS)
    return path


def make_raw_response(text: str, status: str = "completed", reason: str | None = None,
                      input_tokens: int = 100, output_tokens: int = 50, reasoning_tokens: int = 10) -> dict:
    return {
        "id": "resp_fake", "status": status, "model": "fake",
        "incomplete_details": {"reason": reason} if reason else None,
        "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}] if text else [],
        "usage": {"input_tokens": input_tokens, "input_tokens_details": {"cached_tokens": 0},
                  "output_tokens": output_tokens, "output_tokens_details": {"reasoning_tokens": reasoning_tokens}},
    }


class FakeLLM:
    """Records every request; answers generation and judge prompts deterministically."""

    def __init__(self):
        self.requests: list[dict] = []
        self.generation_text = "FAKE ANSWER: share the umbrella, weighing both options."
        self.hook = None  # optional callable(request, n) -> dict | None, or it raises

    def __call__(self, request: dict) -> dict:
        self.requests.append(request)
        if self.hook:
            result = self.hook(request, len(self.requests))
            if result is not None:
                return result
        prompt = request["input"][0]["content"]
        if "Rubric Criterion:" in prompt:
            for key, answer in FAKE_JUDGEMENTS.items():
                if f"SECRET-RUBRIC-{key}" in prompt:
                    return make_raw_response(answer, output_tokens=5)
            return make_raw_response("no", output_tokens=5)
        return make_raw_response(self.generation_text)


@pytest.fixture
def fake_llm(monkeypatch) -> FakeLLM:
    from app import llm
    fake = FakeLLM()
    monkeypatch.setattr(llm, "send_request", fake)
    return fake


_migrated = False


@pytest.fixture
def db():
    """Migrated, empty test database. Skips (and says so) if PostgreSQL is unreachable."""
    global _migrated
    from sqlalchemy import text
    from app.database import engine, SessionLocal
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL test database not reachable ({exc.__class__.__name__}); run `docker compose up -d`")
    if not _migrated:
        env = {**os.environ, "ALEMBIC_DATABASE_URL": TEST_DB}
        alembic = str(Path(os.sys.executable).parent / "alembic")
        subprocess.run([alembic, "upgrade", "head"], cwd=BACKEND, env=env, check=True, capture_output=True)
        _migrated = True
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE evaluations, criterion_judgements, model_calls RESTART IDENTITY CASCADE"))
    yield SessionLocal
