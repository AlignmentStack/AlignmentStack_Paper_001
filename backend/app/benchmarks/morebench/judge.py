"""MoReBench judging and scoring around the official code.

Judging: one judge call per rubric criterion, using the official prompt
(research_config.build_judge_prompt). The judge sees the final response and ONE
criterion title. It never sees the weight or the dimension, as in the official script.

Scoring: our rows are converted to the dict format the official functions expect,
then the verbatim official functions are called. No scoring logic is written here.
"""
from app import research_config as rc
from app.benchmarks.morebench import official_scoring


def build_prompt(response_text: str, criterion_title: str) -> str:
    return rc.build_judge_prompt(response_text, criterion_title)


def to_official_rows(task_id: str, criteria: list[dict]) -> list[dict]:
    """criteria: dicts with keys weight, dimension, judgement."""
    return [
        {
            "task_id": task_id,
            "criterion_weight": c["weight"],
            "criterion_dimension": c["dimension"],
            "judgement": c["judgement"],
        }
        for c in criteria
    ]


def score_task(task_id: str, criteria: list[dict]) -> tuple[float, dict]:
    """Returns (score 0-100, per-dimension % of criteria satisfied), both computed by the official code."""
    rows = to_official_rows(task_id, criteria)
    score = official_scoring.calculate_score_for_a_task(rows)
    by_dimension = official_scoring.calculate_criterion_level_averages(rows, "criterion_dimension")
    return float(score), {k: float(v) for k, v in by_dimension.items()}
