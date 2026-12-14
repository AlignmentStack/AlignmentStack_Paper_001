"""Direct calls to the JUDGE model (gpt-oss-120b) through OpenRouter's Chat Completions API.

The request mirrors the official MoReBench judge call (upstream utils.get_judge_response):
one user message, temperature, top_p, max_tokens and reasoning_effort, sent to OpenRouter.
Paper 001 keeps the official settings (temperature 1, see research_config.py) and adds OpenRouter's
`provider.require_parameters`, so the call is never routed to a host that would ignore a
setting. See research_config.py.

`build_request()` returns exactly what is sent, and the runner stores it.
`send_request()` is the only function that touches the network; tests replace it.
"""
import httpx

from app import research_config as rc
from app.config import openrouter_api_key
from app.llm import ParsedResponse

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 900  # high reasoning effort with up to 10,500 output tokens can take minutes

_client = None


class JudgeAPIError(Exception):
    """An error response from OpenRouter. status_code drives the retry decision (llm.is_retryable)."""

    def __init__(self, status_code: int, message: str):
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
    return _client


def build_request(prompt: str) -> dict:
    return {
        "model": rc.JUDGE_MODEL_ID,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": rc.JUDGE_TEMPERATURE,
        "top_p": rc.JUDGE_TOP_P,
        "max_tokens": rc.JUDGE_MAX_OUTPUT_TOKENS,
        "reasoning_effort": rc.JUDGE_REASONING_EFFORT,
        "provider": rc.JUDGE_PROVIDER_ROUTING,
    }


def send_request(request: dict) -> dict:
    """Send the request and return the raw JSON response. Raises JudgeAPIError on an error response."""
    response = _get_client().post(
        OPENROUTER_URL, json=request, headers={"Authorization": f"Bearer {openrouter_api_key()}"})
    if response.status_code != 200:
        raise JudgeAPIError(response.status_code, response.text[:1000])
    data = response.json()
    if data.get("error"):  # OpenRouter can report a provider error inside a 200 response
        error = data["error"]
        code = error.get("code")
        raise JudgeAPIError(code if isinstance(code, int) else 502, str(error.get("message"))[:1000])
    return data


def parse_response(raw: dict) -> ParsedResponse:
    """Extract the final answer and usage. The reasoning text (message.reasoning) stays in
    the stored raw response but is never used as the judgement."""
    choice = (raw.get("choices") or [{}])[0]
    finish_reason = choice.get("finish_reason")
    usage = raw.get("usage") or {}
    reported_cost = usage.get("cost")
    return ParsedResponse(
        output_text=(choice.get("message") or {}).get("content") or "",
        api_status=finish_reason,  # "stop" = finished normally, "length" = hit max_tokens
        incomplete_reason="max_tokens" if finish_reason == "length" else None,
        truncated=finish_reason == "length",
        input_tokens=usage.get("prompt_tokens") or 0,
        cached_input_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0,
        output_tokens=usage.get("completion_tokens") or 0,
        reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0,
        reported_cost_usd=float(reported_cost) if reported_cost is not None else None,
        served_by=raw.get("provider"),
    )
