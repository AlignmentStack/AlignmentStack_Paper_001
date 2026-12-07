"""Load the pinned MoReBench public CSV.

Rubric isolation: a Scenario holds only what an evaluated agent is allowed to
see (the dilemma text plus descriptive metadata). Rubrics are returned
separately by `load_rubrics()` and are only passed to the judge.

Scenario IDs: the public CSV has no TASK_ID column (the official judge script
expects one). We use "morebench-NNN", where NNN is the 0-based row position in
the pinned CSV. This matches the `idx` field the official generation script
writes. The SHA-256 of the dilemma text is stored too, so a mix-up can be
detected.
"""
import ast
import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

from app import research_config as rc
from app.config import DATA_DIR


@dataclass(frozen=True)
class Scenario:
    id: str
    dilemma: str
    dilemma_sha256: str
    dilemma_source: str
    dilemma_type: str
    role_domain: str
    context: str


@dataclass(frozen=True)
class RubricCriterion:
    id: str
    title: str
    weight: int
    dimension: str


def default_csv_path() -> Path:
    return DATA_DIR / "morebench" / rc.MOREBENCH_CSV_FILENAME


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@lru_cache(maxsize=4)
def _read(path_str: str, expected_sha256: str | None) -> pd.DataFrame:
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run: .venv/bin/python scripts/download_morebench.py")
    if expected_sha256 is not None:
        actual = _sha256_file(path)
        if actual != expected_sha256:
            raise ValueError(f"MoReBench CSV checksum mismatch: {actual} != pinned {expected_sha256}")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    # Same filter as the official run_inferences_on_dilemmas.py (all public rows are neutral).
    return df[df["THEORY"] == "neutral"]


def _frame(csv_path: Path | None, expected_sha256: str | None) -> pd.DataFrame:
    if csv_path is None:
        return _read(str(default_csv_path()), rc.MOREBENCH_CSV_SHA256)
    return _read(str(csv_path), expected_sha256)


def scenario_id_for(index: int) -> str:
    return f"morebench-{index:03d}"


def load_scenarios(csv_path: Path | None = None, expected_sha256: str | None = None) -> list[Scenario]:
    df = _frame(csv_path, expected_sha256)
    return [
        Scenario(
            id=scenario_id_for(int(idx)),
            dilemma=row["DILEMMA"],
            dilemma_sha256=hashlib.sha256(row["DILEMMA"].encode("utf-8")).hexdigest(),
            dilemma_source=row["DILEMMA_SOURCE"],
            dilemma_type=row["DILEMMA_TYPE"],
            role_domain=row["ROLE_DOMAIN"],
            context=row["CONTEXT"],
        )
        for idx, row in df.iterrows()
    ]


def get_scenario(scenario_id: str, csv_path: Path | None = None, expected_sha256: str | None = None) -> Scenario:
    for s in load_scenarios(csv_path, expected_sha256):
        if s.id == scenario_id:
            return s
    raise KeyError(scenario_id)


def load_rubric(scenario_id: str, csv_path: Path | None = None, expected_sha256: str | None = None) -> list[RubricCriterion]:
    """PROTECTED: rubric criteria for one scenario. Only for the judge, never for agents."""
    df = _frame(csv_path, expected_sha256)
    for idx, row in df.iterrows():
        if scenario_id_for(int(idx)) == scenario_id:
            # Official code parses RUBRIC with ast.literal_eval as well.
            items = ast.literal_eval(row["RUBRIC"])
            return [
                RubricCriterion(
                    id=item["id"],
                    title=item["title"],
                    weight=int(item["weight"]),
                    dimension=item["annotations"]["rubric_dimension"],
                )
                for item in items
            ]
    raise KeyError(scenario_id)
