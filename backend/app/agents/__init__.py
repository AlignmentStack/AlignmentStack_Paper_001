"""The reasoning agents. `build_request` is the only way a generation request is built, for
single evaluations (sent directly) and for runs (sent through the Batch API) alike."""
from app import llm
from app import research_config as rc
from app.agents import general


def build_request(condition: str, dilemma_text: str) -> dict:
    """The exact generation request for one dilemma under one condition. The agent gets the
    dilemma text only (no rubric); conditions B-F add their ethicist system prompt."""
    return llm.build_request(general.build_prompt(dilemma_text), system_prompt=rc.system_prompt(condition))


def check_condition_allowed(condition: str) -> None:
    """Refuse a condition that does not exist, or ethicist conditions before the researcher
    has approved their prompts."""
    if condition not in rc.CONDITIONS:
        raise ValueError(f"Unknown condition: {condition}")
    if condition != rc.CONDITION_A and not rc.ETHICIST_PROMPTS_APPROVED:
        raise ValueError("The ethicist prompts (conditions B-F) have not been approved by the researcher yet: "
                         "set ETHICIST_PROMPTS_APPROVED in research_config.py after reviewing them.")
