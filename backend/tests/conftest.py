"""Shared test setup.

- Tests use a separate PostgreSQL database (TEST_DATABASE_URL), which is migrated with
  Alembic and emptied before each test that uses it.
- No test ever calls a real API: `fake_llm` replaces the agent's OpenAI call (llm.send_request),
  `fake_judge` replaces the OpenRouter judge call (judge_llm.send_request), and `fake_batch`
  replaces the OpenAI Batch API functions (llm.submit_batch / retrieve_batch / ...).
- MINI_ROWS is a tiny SYNTHETIC dataset written for the tests (not MoReBench data).
"""
import csv
import json
import os
import subprocess
import threading
import time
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


def make_chat_response(text: str, finish_reason: str = "stop", prompt_tokens: int = 100,
                       completion_tokens: int = 5, reasoning_tokens: int = 3, cost: float | None = None,
                       provider: str | None = "FakeHost") -> dict:
    """An OpenRouter Chat Completions response (the judge)."""
    usage = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
             "completion_tokens_details": {"reasoning_tokens": reasoning_tokens}}
    if cost is not None:
        usage["cost"] = cost
    return {"id": "gen-fake", "provider": provider, "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "finish_reason": finish_reason,
                         "message": {"role": "assistant", "content": text, "reasoning": "hidden reasoning"}}],
            "usage": usage}


class FakeLLM:
    """The agent model (OpenAI Responses API). Records every request; answers deterministically."""

    def __init__(self):
        self.requests: list[dict] = []
        self.generation_text = "FAKE ANSWER: share the umbrella, weighing both options."
        self.hook = None  # optional callable(request, n) -> dict | None, or it raises
        self.lock = threading.Lock()

    def __call__(self, request: dict) -> dict:
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
        if self.hook:
            result = self.hook(request, n)
            if result is not None:
                return result
        return make_raw_response(self.generation_text)


class FakeJudge:
    """The judge model (OpenRouter Chat Completions). Thread-safe: judge calls run in parallel."""

    def __init__(self):
        self.requests: list[dict] = []
        self.hook = None  # optional callable(request, n) -> dict | None, or it raises
        self.delay = 0.0
        self.lock = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0

    def __call__(self, request: dict) -> dict:
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.hook:
                result = self.hook(request, n)
                if result is not None:
                    return result
            prompt = request["messages"][0]["content"]
            for key, answer in FAKE_JUDGEMENTS.items():
                if f"SECRET-RUBRIC-{key}" in prompt:
                    return make_chat_response(answer)
            return make_chat_response("no")
        finally:
            with self.lock:
                self.in_flight -= 1


class FakeBatchAPI:
    """The OpenAI Batch API. Batches answer each line with the fake agent (fake_llm).
    By default a batch is finished the first time it is checked; set auto_complete=False
    to keep it 'in_progress' until complete() is called."""

    def __init__(self, fake_llm: FakeLLM):
        self.llm = fake_llm
        self.batches: dict[str, dict] = {}
        self.files: dict[str, str] = {}
        self.auto_complete = True
        self.line_hook = None      # optional callable(custom_id, body) -> output line dict | None
        self.submit_hook = None    # optional callable(stage) where stage is "before" or "after" creation
        self.cancel_completes = 0  # lines a cancelled batch had already finished
        self.cancelled: list[str] = []

    def _file(self, text: str) -> str:
        file_id = f"file-{len(self.files) + 1}"
        self.files[file_id] = text
        return file_id

    def submit_batch(self, jsonl: str, metadata: dict) -> dict:
        if self.submit_hook:
            self.submit_hook("before")
        lines = [json.loads(t) for t in jsonl.splitlines() if t.strip()]
        batch_id = f"batch_{len(self.batches) + 1}"
        self.batches[batch_id] = {"id": batch_id, "status": "in_progress", "metadata": metadata,
                                  "input_file_id": self._file(jsonl), "output_file_id": None,
                                  "error_file_id": None, "created_at": int(time.time()), "lines": lines,
                                  "request_counts": {"total": len(lines), "completed": 0, "failed": 0}}
        if self.submit_hook:
            self.submit_hook("after")
        return self._public(batch_id)

    def _public(self, batch_id: str) -> dict:
        return {k: v for k, v in self.batches[batch_id].items() if k != "lines"}

    def _answer(self, line: dict) -> dict:
        if self.line_hook:
            result = self.line_hook(line["custom_id"], line["body"])
            if result is not None:
                return {"custom_id": line["custom_id"], **result}
        body = self.llm(line["body"])
        return {"id": "batch_req_x", "custom_id": line["custom_id"],
                "response": {"status_code": 200, "request_id": "req_x", "body": body}, "error": None}

    def complete(self, batch_id: str, status: str = "completed", n_done: int | None = None) -> None:
        b = self.batches[batch_id]
        lines = b["lines"] if n_done is None else b["lines"][:n_done]
        results = [self._answer(line) for line in lines]
        ok = [r for r in results if r.get("response") and r["response"]["status_code"] == 200]
        errors = [r for r in results if r not in ok]
        if ok:
            b["output_file_id"] = self._file("\n".join(json.dumps(r) for r in ok) + "\n")
        if errors:
            b["error_file_id"] = self._file("\n".join(json.dumps(r) for r in errors) + "\n")
        b["status"] = status
        b["request_counts"] = {"total": len(b["lines"]), "completed": len(ok), "failed": len(errors)}

    def retrieve_batch(self, batch_id: str) -> dict:
        if self.batches[batch_id]["status"] == "in_progress" and self.auto_complete:
            self.complete(batch_id)
        return self._public(batch_id)

    def cancel_batch(self, batch_id: str) -> dict:
        self.cancelled.append(batch_id)
        self.complete(batch_id, status="cancelled", n_done=self.cancel_completes)
        return self._public(batch_id)

    def download_file(self, file_id: str) -> str:
        return self.files[file_id]

    def list_batches(self, created_after: int) -> list[dict]:
        return [self._public(b) for b in reversed(self.batches) if self.batches[b]["created_at"] >= created_after]


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch) -> list[float]:
    """Tests never really wait before a retry. Returns the waits that would have happened."""
    from app import run_runner, runner
    waits: list[float] = []
    monkeypatch.setattr(runner, "time", type("FakeTime", (), {"sleep": staticmethod(waits.append)}))
    monkeypatch.setattr(run_runner, "RETRY_WAIT_SECONDS", (0, 0))  # batch resubmission
    return waits


@pytest.fixture
def fake_llm(monkeypatch) -> FakeLLM:
    from app import llm
    fake = FakeLLM()
    monkeypatch.setattr(llm, "send_request", fake)
    return fake


@pytest.fixture
def fake_judge(monkeypatch) -> FakeJudge:
    from app import judge_llm
    fake = FakeJudge()
    monkeypatch.setattr(judge_llm, "send_request", fake)
    return fake


@pytest.fixture
def fake_batch(monkeypatch, fake_llm) -> FakeBatchAPI:
    from app import llm
    fake = FakeBatchAPI(fake_llm)
    for name in ("submit_batch", "retrieve_batch", "cancel_batch", "download_file", "list_batches"):
        monkeypatch.setattr(llm, name, getattr(fake, name))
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
        conn.execute(text("TRUNCATE experiments, runs, batches, evaluations, criterion_judgements, model_calls RESTART IDENTITY CASCADE"))
    yield SessionLocal
