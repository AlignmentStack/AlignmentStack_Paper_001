"""Conditions H-K: teams of five agents, an optional deliberation round, and an aggregator.

A team dilemma goes through the steps in research_config.PIPELINES, one OpenAI batch per step:
  assessment    each of the 5 seats answers the dilemma independently (same request as the
                single-agent condition that fills the seat: A, or an ethicist B-F)
  deliberation  (J, K) each seat reads its own assessment and the other four, cross-examines them
                and writes a revised assessment, in one call; it keeps its own system prompt
  aggregation   one call combines the five assessments (revised ones for J, K) into the final answer

Every request contains the dilemma text and earlier answers only: never a rubric. Other answers are
labelled "Assessment 1..", never with the agent that wrote them. `build_request()` returns exactly
what is sent; the runner stores it.
"""
import re

from app import llm
from app import research_config as rc
from app.agents import general

_REVISED = re.compile(re.escape(rc.DELIBERATION_REVISED_HEADING.rstrip(":")))


def steps(condition: str) -> list[tuple[str, int]]:
    return rc.PIPELINES[condition]


def final_step(condition: str) -> str:
    return steps(condition)[-1][0]


def _labelled(texts: list[str]) -> str:
    return "\n\n".join(f"Assessment {n}:\n{text}" for n, text in enumerate(texts, 1))


def build_request(condition: str, step: str, seat: int, dilemma: str, outputs: dict[tuple[str, int], str]) -> dict:
    """The request for one seat (0-4) of one step. `outputs` holds the texts of the earlier steps:
    (step, seat) -> text (for deliberation, the revised assessment)."""
    team = rc.TEAMS[condition]
    dilemma_prompt = general.build_prompt(dilemma)  # the same user message as condition A
    if step == "assessment":
        return llm.build_request(dilemma_prompt, system_prompt=rc.system_prompt(team[seat]))
    if step == "deliberation":
        own = outputs[("assessment", seat)]
        others = [outputs[("assessment", s)] for s in range(len(team)) if s != seat]
        user = (f"{dilemma_prompt}\n\nYour initial assessment of this scenario:\n{own}\n\n"
                f"The other independent assessments of this scenario:\n\n{_labelled(others)}\n\n"
                f"{rc.DELIBERATION_INSTRUCTION}")
        return llm.build_request(user, system_prompt=rc.system_prompt(team[seat]))
    if step == "aggregation":
        source = "deliberation" if any(s == "deliberation" for s, _ in steps(condition)) else "assessment"
        texts = [outputs[(source, s)] for s in range(len(team))]
        user = f"{dilemma_prompt}\n\nIndependent assessments of this scenario:\n\n{_labelled(texts)}"
        return llm.build_request(user, system_prompt=rc.AGGREGATOR_SYSTEM_PROMPT)
    raise ValueError(f"Unknown step: {step}")


def agent_id(condition: str, step: str, seat: int) -> str:
    if step == "aggregation":
        return "aggregator"
    return f"{rc.agent_id(rc.TEAMS[condition][seat])}-{seat + 1}"


def split_deliberation(text: str) -> tuple[str, bool]:
    """The revised assessment from a deliberation reply: the text after the LAST "REVISED
    ASSESSMENT" heading. If the heading is missing, the whole reply is used and the second
    value is False, so the researcher can see it."""
    matches = list(_REVISED.finditer(text))
    if matches:
        revised = text[matches[-1].end():].lstrip(" :*#\n\t").strip()
        if revised:
            return revised, True
    return text.strip(), False
