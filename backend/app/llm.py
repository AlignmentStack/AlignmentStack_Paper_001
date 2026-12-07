"""Direct calls to the OpenAI Responses API. No agent framework and no hidden prompts.

`build_request()` returns exactly what is sent, and the runner stores it.
`send_request()` is the only function that touches the network; tests replace it.
The SDK's own automatic retries are switched off (max_retries=0), so every
attempt is visible in the database. The runner does a small, bounded number of
retries itself.
"""
import time
from dataclasses import dataclass

from app import research_config as rc
from app.config import openai_api_key

REQUEST_TIMEOUT_SECONDS = 900  # long outputs (up to 15k tokens) can take minutes

_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(api_key=openai_api_key(), max_retries=0, timeout=REQUEST_TIMEOUT_SECONDS)
    return _client


def build_request(prompt: str, reasoning_effort: str) -> dict:
    """One user message and no system prompt: the same shape as the official MoReBench scripts.
    No temperature is sent: gpt-6-luna rejects it (see research_config.py)."""
    return {
        "model": rc.MODEL_ID,
        "input": [{"role": "user", "content": prompt}],
        "reasoning": {"effort": reasoning_effort},
        "max_output_tokens": rc.MAX_OUTPUT_TOKENS,
        "store": False,
    }


def is_retryable(exc: Exception) -> bool:
    """False for client errors that will fail identically every time (e.g. 400 Bad
    Request or 401 Unauthorized). True for timeouts, rate limits, server errors and
    connection problems."""
    status = getattr(exc, "status_code", None)
    if status is None:
        return not isinstance(exc, RuntimeError)  # RuntimeError = our own config error (e.g. missing key)
    return status in (408, 409, 429) or status >= 500


def send_request(request: dict) -> dict:
    """Send the request and return the raw response as a plain dict."""
    response = _get_client().responses.create(**request)
    return response.model_dump(mode="json")


@dataclass
class ParsedResponse:
    output_text: str
    api_status: str | None
    incomplete_reason: str | None
    truncated: bool
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int


def parse_response(raw: dict) -> ParsedResponse:
    """Extract the final text and usage. Reasoning content is not requested or stored."""
    text_parts = []
    for item in raw.get("output") or []:
        if item.get("type") == "message":
            for content in item.get("content") or []:
                if content.get("type") == "output_text":
                    text_parts.append(content.get("text", ""))
    usage = raw.get("usage") or {}
    incomplete_reason = (raw.get("incomplete_details") or {}).get("reason")
    return ParsedResponse(
        output_text="".join(text_parts),
        api_status=raw.get("status"),
        incomplete_reason=incomplete_reason,
        truncated=incomplete_reason == "max_output_tokens",
        input_tokens=usage.get("input_tokens") or 0,
        cached_input_tokens=(usage.get("input_tokens_details") or {}).get("cached_tokens") or 0,
        output_tokens=usage.get("output_tokens") or 0,
        reasoning_tokens=(usage.get("output_tokens_details") or {}).get("reasoning_tokens") or 0,
    )


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    """Measured cost from reported usage. output_tokens already includes reasoning tokens."""
    return (
        input_tokens * rc.PRICE_INPUT_PER_MILLION_USD + output_tokens * rc.PRICE_OUTPUT_PER_MILLION_USD
    ) / 1_000_000


def worst_case_cost_usd(prompt: str) -> float:
    """Upper bound on the cost of one call, held back before sending it.

    Input: the number of UTF-8 bytes in the prompt is an upper bound on its token
    count, because byte-level BPE tokens are always at least one byte. We add 100
    tokens for message formatting overhead.
    Output: the maximum allowed (MAX_OUTPUT_TOKENS).
    """
    input_upper = len(prompt.encode("utf-8")) + 100
    return cost_usd(input_upper, rc.MAX_OUTPUT_TOKENS)


def timed_send(request: dict) -> tuple[dict, int]:
    start = time.monotonic()
    raw = send_request(request)
    return raw, int((time.monotonic() - start) * 1000)
