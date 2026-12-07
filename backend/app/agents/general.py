"""Condition A: single general-purpose moral reasoning agent (baseline).

The agent is a model configuration plus a versioned prompt. It takes the dilemma
text and nothing else: it has no access to rubrics, scores, or other scenarios.
For MoReBench the prompt is the official MoReBench generation prompt, word for word.
"""
from app import research_config as rc

AGENT_ID = "general"
PROMPT_VERSION = rc.GENERAL_AGENT_PROMPT_VERSION


def build_prompt(dilemma_text: str) -> str:
    return rc.build_general_agent_prompt(dilemma_text)
