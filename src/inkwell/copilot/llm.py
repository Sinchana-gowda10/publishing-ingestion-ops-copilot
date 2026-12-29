"""Small client for any OpenAI-compatible chat API. The URL and model name come from the environment."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from .retrieval import ROOT

PROMPTS = ROOT / "prompts"


class LLMUnavailable(Exception):
    """The model cannot be reached or did not answer in time."""


@dataclass
class Reply:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLM:
    def __init__(self, settings: Settings | None = None, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings or Settings()
        self.model = self.settings.llm_model
        self.http = httpx.Client(
            base_url=self.settings.llm_base_url.rstrip("/"),
            timeout=httpx.Timeout(self.settings.llm_timeout_s, connect=3),
            transport=transport,
            trust_env=False,
        )
        self.retry_wait_s = 2.0

    def chat(self, messages: list[dict[str, Any]], max_tokens: int, tools: list[dict[str, Any]] | None = None,
             schema: dict[str, Any] | None = None) -> Reply:  # fmt: skip
        body: dict[str, Any] = {
            "model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": 0, "seed": 7,
        }  # fmt: skip
        if tools:
            body["tools"] = tools
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
        for attempt in range(3):
            try:
                res = self.http.post("/chat/completions", json=body)
                if res.status_code in (429, 500, 502, 503) and attempt < 2:
                    time.sleep(self.retry_wait_s * 2**attempt)
                    continue
                res.raise_for_status()
                data = res.json()
                message = data["choices"][0]["message"]
                break
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
        usage = data.get("usage") or {}
        return Reply(
            message.get("content") or "",
            message.get("tool_calls") or [],
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


def load_prompt(name: str, root: Path = PROMPTS) -> tuple[str, str]:
    """Return (text, version) of the active version of a prompt."""
    version = json.loads((root / "active.json").read_text(encoding="utf-8"))[name]
    return (root / name / f"{version}.md").read_text(encoding="utf-8").strip(), f"{name}/{version}"
