"""Conditions B-F: the five individual ethicist agents.

Each ethicist is a model configuration plus a versioned system prompt (research_config.ETHICISTS).
It receives exactly the same user message as condition A (the general prompt + the dilemma
text) and nothing else: no rubrics, scores, other scenarios or other agents' answers.
The prompts are drafts until the researcher approves them (rc.ETHICIST_PROMPTS_APPROVED).
"""
from app import research_config as rc

CONDITIONS = tuple(rc.ETHICISTS)


def agent_id(condition: str) -> str:
    return rc.ETHICISTS[condition]["agent_id"]


def prompt_version(condition: str) -> str:
    return rc.ETHICISTS[condition]["prompt_version"]


def build_system_prompt(condition: str) -> str:
    return rc.ethicist_system_prompt(condition)
