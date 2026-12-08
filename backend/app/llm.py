"""Direct calls to the OpenAI API for the AGENT model (gpt-6-luna). No agent framework and no hidden prompts.

Two ways to send:
  - direct: `send_request()` sends one Responses API call (single evaluations).
  - batch:  `submit_batch()` uploads many requests as one OpenAI Batch API job (runs),
            `retrieve_batch()` / `download_file()` collect the results later, and
            `cancel_batch()` stops it. Batch jobs live on OpenAI's servers, so they
            survive a backend restart.

`build_request()` returns exactly what is sent (in either mode), and the runner stores it.
The functions that touch the network are small so tests can replace them.
The SDK's own automatic retries are switched off (max_retries=0), so every attempt is
visible in the database. The runner does a small, bounded number of retries itself.

Cost helpers for both models live here too (`cost_usd`).
"""
import time
from dataclasses import dataclass

from app import research_config as rc
from app.config import openai_api_key

REQUEST_TIMEOUT_SECONDS = 900  # long outputs (up to 15k tokens) can take minutes
BATCH_ENDPOINT = "/v1/responses"
BATCH_COMPLETION_WINDOW = "24h"

_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(api_key=openai_api_key(), max_retries=0, timeout=REQUEST_TIMEOUT_SECONDS)
    return _client


def build_request(prompt: str, system_prompt: str | None = None) -> dict:
    """One user message: the same shape as the official MoReBench scripts. Condition A sends
    no system prompt; an ethicist (conditions B-F) sends its system prompt as `instructions`,
    the Responses API's system message. No temperature is sent: gpt-6-luna rejects it."""
    request = {
        "model": rc.AGENT_MODEL_ID,
        "input": [{"role": "user", "content": prompt}],
        "reasoning": {"effort": rc.REASONING_EFFORT},
        "max_output_tokens": rc.MAX_OUTPUT_TOKENS,
        "store": False,
    }
    if system_prompt is not None:
        request["instructions"] = system_prompt
    return request


def is_retryable(exc: Exception) -> bool:
    """False for client errors that will fail identically every time (e.g. 400 Bad
    Request or 401 Unauthorized). True for timeouts, rate limits, server errors and
    connection problems."""
    status = getattr(exc, "status_code", None)
    if status is None:
        return not isinstance(exc, RuntimeError)  # RuntimeError = our own config error (e.g. missing key)
    return is_retryable_status(status)


def is_retryable_status(status: int) -> bool:
    return status in (408, 409, 429) or status >= 500


def send_request(request: dict) -> dict:
    """Send the request and return the raw response as a plain dict."""
    response = _get_client().responses.create(**request)
    return response.model_dump(mode="json")


# ---------- Batch API ----------

def batch_line(custom_id: str, request: dict) -> dict:
    """One line of a batch input file. The body is exactly the direct-mode request."""
    return {"custom_id": custom_id, "method": "POST", "url": BATCH_ENDPOINT, "body": request}


def submit_batch(jsonl: str, metadata: dict) -> dict:
    """Upload the input file and create the batch job. Returns the batch object as a dict."""
    client = _get_client()
    uploaded = client.files.create(file=("generation_batch.jsonl", jsonl.encode("utf-8")), purpose="batch")
    batch = client.batches.create(input_file_id=uploaded.id, endpoint=BATCH_ENDPOINT,
                                  completion_window=BATCH_COMPLETION_WINDOW, metadata=metadata)
    return batch.model_dump(mode="json")


def retrieve_batch(batch_id: str) -> dict:
    return _get_client().batches.retrieve(batch_id).model_dump(mode="json")


def cancel_batch(batch_id: str) -> dict:
    return _get_client().batches.cancel(batch_id).model_dump(mode="json")


def download_file(file_id: str) -> str:
    return _get_client().files.content(file_id).text


def list_batches(created_after: int) -> list[dict]:
    """Batches created at or after the given unix time, newest first (used to recover a
    batch whose OpenAI ID was never saved because the backend stopped mid-submit)."""
    found = []
    for batch in _get_client().batches.list(limit=100):
        if batch.created_at < created_after:
            break
        found.append(batch.model_dump(mode="json"))
    return found


# ---------- parsing and cost ----------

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
    reported_cost_usd: float | None = None  # cost reported by the provider (OpenRouter), if any
    served_by: str | None = None            # host that served the call (OpenRouter), if reported


def parse_response(raw: dict) -> ParsedResponse:
    """Extract the final text and usage from a Responses API object. Reasoning content is not requested or stored."""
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


def cost_usd(model: str, mode: str, input_tokens: int, output_tokens: int) -> float:
    """Cost from reported usage at the configured price for this model and mode ("direct" or
    "batch"). output_tokens already includes reasoning tokens."""
    price_in, price_out = rc.PRICES_PER_MILLION_USD[(model, mode)]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def timed(send, request: dict) -> tuple[dict, int]:
    start = time.monotonic()
    raw = send(request)
    return raw, int((time.monotonic() - start) * 1000)
