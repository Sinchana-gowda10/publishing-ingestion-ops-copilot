"""Shapes shared by the LLM and the rules path."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..faults import FAULTS

CATEGORIES = (*FAULTS, "unknown")
LOW_CONFIDENCE = 0.6


class Evidence(BaseModel):
    source: Literal["job", "log", "metric", "tool"]
    quote: str


class Answer(BaseModel):
    """What the model must return. Evidence comes first so the category follows from it."""

    evidence: list[Evidence] = Field(min_length=1, max_length=2)
    explanation: str
    root_cause_category: str
    suggested_fix: str
    confidence: float = Field(ge=0, le=1)
    escalate: bool


def answer_schema(recent_config: bool = True) -> dict[str, Any]:
    """JSON schema for the answer. A config that has been live for days cannot explain a new failure,
    so bad_config_deploy is only offered after a recent change."""
    allowed = [c for c in CATEGORIES if recent_config or c != "bad_config_deploy"]
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "evidence": {
                "type": "array",
                "minItems": 1,
                "maxItems": 2,
                "items": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "enum": ["job", "log", "metric", "tool"]},
                        "quote": text,
                    },
                    "required": ["source", "quote"],
                },
            },
            "explanation": text,
            "root_cause_category": {"type": "string", "enum": allowed},
            "suggested_fix": text,
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "escalate": {"type": "boolean"},
        },
        "required": [
            "evidence", "explanation", "root_cause_category", "suggested_fix", "confidence", "escalate",
        ],
    }  # fmt: skip


class Diagnosis(BaseModel):
    job_id: str
    path: Literal["llm", "llm_rejected", "rules", "rules_fallback"]
    root_cause_category: str
    explanation: str
    evidence: list[Evidence]
    suggested_fix: str
    confidence: float
    escalate: bool
    human_summary: str = ""
    injection_suspected: bool = False
    model: str = ""
    prompt_version: str = ""
    tokens_prompt: int = 0
    tokens_completion: int = 0
    context_tokens_estimated: int = 0
    tool_calls: list[dict[str, Any]] = []
    latency_s: float = 0.0
    first_answer: dict[str, Any] | None = None  # before guardrails, kept for the evaluation
    first_answer_grounded: list[bool] = []
    model_escalate: bool | None = None  # the model's own flag, before policy
    note: str = ""
