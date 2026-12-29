"""The diagnosis agent: gather context, let the model use read-only tools, get a structured answer, check it."""

from __future__ import annotations

import json
import time
from typing import Any

from pydantic import ValidationError as SchemaError

from ..faults import NEEDS_HUMAN
from ..pipeline import Pipeline
from .context import DEFAULT_BUDGET, Bundle, estimate_tokens, gather
from .llm import LLM, LLMUnavailable, load_prompt
from .redact import redact
from .rules import diagnose_with_rules
from .schema import CATEGORIES, LOW_CONFIDENCE, Answer, Diagnosis, answer_schema
from .tools import MAX_CALLS, Toolbox


def _use_tools(llm: LLM, box: Toolbox, bundle: Bundle) -> tuple[list[dict[str, Any]], int, int]:
    """One short triage turn. A small context here keeps the round cheap."""
    system, _ = load_prompt("triage")
    problems = [line for line in bundle.log_lines if not line.startswith("INFO")][-2:]
    user = "\n".join([bundle.job_line, *problems])
    reply = llm.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=160, tools=box.specs()
    )
    calls = []
    for call in reply.tool_calls[:MAX_CALLS]:
        fn = call.get("function", {})
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except (TypeError, ValueError):
            args = {}
        line = redact(box.call(str(fn.get("name", "")), args if isinstance(args, dict) else {}))
        bundle.tool_lines.append(line)
        calls.append({"name": fn.get("name"), "args": args, "result": line})
    return calls, reply.prompt_tokens, reply.completion_tokens


def _parse(text: str) -> tuple[Answer | None, str]:
    try:
        answer = Answer.model_validate_json(text)
    except SchemaError as exc:
        return None, f"The answer was not valid JSON for the schema: {exc.errors()[0]['msg']}."
    if answer.root_cause_category not in CATEGORIES:
        return None, "root_cause_category is not one of the allowed values."
    return answer, ""


def _human_summary(bundle: Bundle, reason: str) -> str:
    errors = [line for line in bundle.log_lines if line.startswith("ERROR")]
    last = errors[-1] if errors else "no error line in the log"
    return f"{bundle.job['job_id']} failed in {bundle.job.get('stage')}. {reason} Last error: {last}"


def diagnose(pipe: Pipeline, job_id: str, llm: LLM | None = None, budget: int = DEFAULT_BUDGET) -> Diagnosis:
    """Diagnose with the model, or with the rules when the model is unavailable."""
    bundle = gather(pipe, job_id, budget)
    if llm is None:
        return diagnose_with_rules(bundle)
    try:
        return _diagnose_with_llm(pipe, job_id, llm, bundle)
    except LLMUnavailable as exc:
        return diagnose_with_rules(bundle, "rules_fallback", f"model unavailable, rules used instead: {exc}")


def _diagnose_with_llm(pipe: Pipeline, job_id: str, llm: LLM, bundle: Bundle) -> Diagnosis:
    start = time.perf_counter()
    calls, prompt_tokens, completion_tokens = _use_tools(llm, Toolbox(pipe, job_id), bundle)
    system, version = load_prompt("diagnose")
    context = bundle.render()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": context}]
    first: Answer | None = None
    answer: Answer | None = None
    first_grounded: list[bool] = []
    problem = ""
    for attempt in range(2):
        reply = llm.chat(messages, max_tokens=420, schema=answer_schema(bundle.recent_config))
        prompt_tokens += reply.prompt_tokens
        completion_tokens += reply.completion_tokens
        answer, problem = _parse(reply.text)
        grounded = [bundle.grounded(e.quote) for e in answer.evidence] if answer else []
        if attempt == 0:
            first, first_grounded = answer, grounded
        if answer and all(grounded):
            break
        if answer:
            bad = [e.quote[:120] for e, ok in zip(answer.evidence, grounded, strict=True) if not ok]
            problem = f"These quotes are not in the job record, log, metrics or tool results: {bad}."
            answer = None
        messages = [
            *messages[:2],
            {"role": "assistant", "content": reply.text},
            {"role": "user", "content": f"{problem} Answer again. Copy every quote exactly from those sections."},
        ]
    common: dict[str, Any] = {
        "job_id": job_id,
        "injection_suspected": bundle.injection_suspected,
        "model": llm.model,
        "prompt_version": version,
        "tokens_prompt": prompt_tokens,
        "tokens_completion": completion_tokens,
        "context_tokens_estimated": estimate_tokens(context),
        "tool_calls": calls,
        "latency_s": round(time.perf_counter() - start, 2),
        "first_answer": first.model_dump() if first else None,
        "first_answer_grounded": first_grounded,
        "model_escalate": first.escalate if first else None,
    }
    if answer is None:
        return Diagnosis(
            path="llm_rejected",
            root_cause_category="unknown",
            explanation="The model's answer was rejected because its evidence could not be verified.",
            evidence=[],
            suggested_fix="A person needs to look at the log.",
            confidence=0.0,
            escalate=True,
            human_summary=_human_summary(bundle, "The model's answer failed the evidence check."),
            note=problem,
            **common,
        )
    unsure = answer.confidence < LOW_CONFIDENCE or answer.root_cause_category == "unknown"
    reason = f"The model is not sure (confidence {answer.confidence})." if unsure else answer.explanation
    # Who must act is policy, so code enforces it. The model can add an escalation but never remove one.
    escalate = answer.escalate or unsure or answer.root_cause_category in NEEDS_HUMAN
    fields = answer.model_dump() | {"escalate": escalate}
    return Diagnosis(path="llm", human_summary=_human_summary(bundle, reason) if escalate else "", **fields, **common)
