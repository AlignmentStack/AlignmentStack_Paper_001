"""Non-research settings: secrets and infrastructure, read from environment variables / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://alignmentstack:alignmentstack@localhost:5432/alignmentstack",
)
DATA_DIR = Path(os.getenv("DATA_DIR", REPO_ROOT / "data"))


def openai_api_key() -> str:
    """Read the key only when a real call is made; never log or store it."""
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set (put it in .env)")
    return key


def openrouter_api_key() -> str:
    """Key for the judge (gpt-oss-120b via OpenRouter). Read only when a real call is made."""
    key = os.getenv("OPENROUTER_API_KEY", "")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set (put it in .env)")
    return key


# How often a run checks on a waiting OpenAI batch (seconds). Not research-critical.
RUN_POLL_SECONDS = float(os.getenv("RUN_POLL_SECONDS", "60"))
# Runs without the Batch API: generation requests in flight at once (speed only; not a research setting).
RUN_DIRECT_CONCURRENCY = int(os.getenv("RUN_DIRECT_CONCURRENCY", "5"))
