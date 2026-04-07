from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

try:
    from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError
    _OPENAI_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - exercised in dependency-light environments
    OpenAI = None  # type: ignore[assignment]
    _OPENAI_IMPORT_ERROR = exc

    class APIConnectionError(Exception):
        pass

    class APITimeoutError(Exception):
        pass

    class RateLimitError(Exception):
        pass


DEFAULT_BASE_URL = "https://api.openai-proxy.org/v1"
DEFAULT_MODEL = "deepseek-chat"
MAX_RETRIES = 3
RETRY_BACKOFF = 2


def _client() -> OpenAI:
    if OpenAI is None:
        raise RuntimeError(
            "openai package is not installed; install requirements or run with --no-llm"
        ) from _OPENAI_IMPORT_ERROR
    api_key = os.environ.get("CLOSE_API_KEY")
    if not api_key:
        raise RuntimeError("CLOSE_API_KEY environment variable is not set")
    return OpenAI(
        base_url=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL),
        api_key=api_key,
    )


def chat_completion(
    messages: List[Dict[str, str]],
    model: Optional[str] = None,
    response_format: Optional[Dict[str, str]] = None,
) -> str:
    client = _client()
    selected_model = model or os.environ.get("LLM_MODEL", DEFAULT_MODEL)
    kwargs: Dict[str, Any] = {"model": selected_model, "messages": messages}
    if response_format:
        kwargs["response_format"] = response_format

    last_error: Optional[Exception] = None
    for attempt in range(MAX_RETRIES):
        try:
            response = client.chat.completions.create(**kwargs)
            return response.choices[0].message.content or ""
        except (APITimeoutError, RateLimitError, APIConnectionError) as exc:
            last_error = exc
            wait = RETRY_BACKOFF * (2 ** attempt)
            print(f"[llm_client] retry {attempt + 1}/{MAX_RETRIES} after {wait}s: {exc}")
            time.sleep(wait)

    raise RuntimeError(f"LLM call failed after {MAX_RETRIES} retries: {last_error}")


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped

    lines = stripped.splitlines()
    if lines:
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def chat_completion_json(
    messages: List[Dict[str, str]],
    model: Optional[str] = None,
) -> Dict[str, Any]:
    raw = chat_completion(
        messages,
        model=model,
        response_format={"type": "json_object"},
    )
    return json.loads(_strip_code_fences(raw))
