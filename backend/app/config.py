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
