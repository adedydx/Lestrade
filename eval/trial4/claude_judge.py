#!/usr/bin/env python3
"""Claude judge client for Trial 4. Does not change V1 and does not generate answers."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
DEFAULT_MODEL = "claude-sonnet-5-6"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

DIMENSIONS = (
    "faithfulness",
    "sql_faithfulness",
    "relevance",
    "citations",
    "refusal",
)


class JudgeError(RuntimeError):
    pass


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def configure_judge_env() -> None:
    load_dotenv(ROOT / ".env")


def judge_api_key() -> str:
    for key in ("ANTHROPIC_API_KEY", "LESTRADE_JUDGE_API_KEY"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return ""


def judge_model() -> str:
    return (os.environ.get("LESTRADE_JUDGE_MODEL") or DEFAULT_MODEL).strip()


def judge_ready() -> tuple[bool, str]:
    if not judge_api_key():
        return False, "Set ANTHROPIC_API_KEY or LESTRADE_JUDGE_API_KEY in local .env"
    model = judge_model()
    if "llama3.2" in model.lower():
        return False, "Judge model must not be llama3.2"
    return True, f"Claude judge ready ({model})"


def load_prompt(dimension: str) -> str:
    path = PROMPT_DIR / f"{dimension}.md"
    if not path.exists():
        raise JudgeError(f"Missing judge prompt: {path}")
    return path.read_text()


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.S)
        if not match:
            raise JudgeError(f"Judge did not return JSON: {raw[:300]}")
        data = json.loads(match.group(0))
    if not isinstance(data, dict) or "pass" not in data:
        raise JudgeError(f"Judge JSON missing pass: {data!r}"[:300])
    return {"pass": bool(data["pass"]), "reason": str(data.get("reason") or "").strip()}


def call_claude(system_prompt: str, user_prompt: str, *, timeout_s: float = 90.0) -> str:
    key = judge_api_key()
    if not key:
        raise JudgeError("Missing Anthropic API key")
    payload = {
        "model": judge_model(),
        "max_tokens": 1024,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    req = Request(
        ANTHROPIC_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "x-api-key": key,
            "anthropic-version": ANTHROPIC_VERSION,
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise JudgeError(f"Claude HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise JudgeError(f"Cannot reach Claude API: {exc.reason}") from exc

    parts = []
    for block in data.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    text = "\n".join(parts).strip()
    if not text:
        raise JudgeError("Claude returned empty content")
    return text


def judge_dimension(dimension: str, payload: dict[str, Any]) -> dict[str, Any]:
    if dimension not in DIMENSIONS:
        raise JudgeError(f"Unknown dimension: {dimension}")
    prompt = load_prompt(dimension)
    user_prompt = (
        "Score this Lestrade case. Return JSON only.\n\n"
        + json.dumps(payload, indent=2, default=str)
    )
    last_error: Exception | None = None
    for _ in range(2):
        try:
            parsed = _extract_json(call_claude(prompt, user_prompt))
            parsed["dimension"] = dimension
            parsed["model"] = judge_model()
            parsed["prompt_version"] = f"trial4-{dimension.replace('_', '-')}-v1"
            return parsed
        except (JudgeError, json.JSONDecodeError) as exc:
            last_error = exc
    raise JudgeError(f"Judge failed for {dimension}: {last_error}")
