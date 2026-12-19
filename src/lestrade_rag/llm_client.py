from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from lestrade_rag.config import (
    llm_api_key,
    llm_base_url,
    llm_model,
    llm_provider,
    ollama_base_url,
    ollama_model,
)
from lestrade_rag.ollama_client import chat as ollama_chat
from lestrade_rag.ollama_client import ping as ollama_ping


class LLMError(RuntimeError):
    pass


def chat_openai_compat(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = 90.0,
) -> str:
    """
    Call any OpenAI-compatible ``/chat/completions`` endpoint (Groq, OpenAI,
    Gemini OpenAI-compat, OpenRouter, Together) using stdlib urllib.
    """
    key = (api_key or llm_api_key()).strip()
    if not key:
        raise LLMError(
            "Missing LLM API key. Set LESTRADE_LLM_API_KEY (or GROQ_API_KEY / OPENAI_API_KEY)."
        )
    url = (base_url or llm_base_url()).rstrip("/") + "/chat/completions"
    payload: dict[str, Any] = {
        "model": (model or llm_model()).strip(),
        "messages": messages,
        "temperature": 0.2,
    }
    body = json.dumps(payload).encode("utf-8")
    req = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": "Lestrade/0.1",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500]
        raise LLMError(f"LLM HTTP {e.code} from {url}: {detail}") from e
    except URLError as e:
        raise LLMError(f"Cannot reach LLM endpoint {url}: {e.reason}") from e

    choices = data.get("choices") or []
    if not choices:
        raise LLMError(f"LLM returned no choices: {data!r}"[:500])
    msg = (choices[0] or {}).get("message") or {}
    content = (msg.get("content") or "").strip()
    if not content:
        raise LLMError(f"LLM returned empty content: {data!r}"[:500])
    return content


def chat(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    provider: str | None = None,
    timeout_s: float = 120.0,
) -> str:
    """Unified chat entry point supporting local Ollama and OpenAI-compatible cloud APIs."""
    prov = (provider or llm_provider()).strip().lower()
    if prov == "ollama":
        return ollama_chat(messages, model=model or ollama_model(), timeout_s=timeout_s)
    if prov == "openai_compat":
        return chat_openai_compat(messages, model=model or llm_model(), timeout_s=timeout_s)
    raise LLMError(f"Unsupported LESTRADE_LLM_PROVIDER={prov!r}; use 'ollama' or 'openai_compat'.")


def llm_status() -> tuple[bool, str]:
    """Return (ready, short human-readable status message) for UI display."""
    prov = llm_provider()
    if prov == "ollama":
        ok = ollama_ping()
        host = ollama_base_url()
        if ok:
            return True, f"Ollama reachable ({host})"
        return False, f"Ollama not reachable at {host}"
    key = llm_api_key()
    base = llm_base_url()
    if key:
        return True, f"Cloud LLM configured ({base})"
    return False, "Cloud LLM API key missing (set LESTRADE_LLM_API_KEY or GROQ_API_KEY)"
