"""Knowledge-base articles and author messages, both checked before they are used."""

from __future__ import annotations

import json
import re
from typing import Any

from ..pipeline import Pipeline
from .llm import LLM, LLMUnavailable, load_prompt
from .redact import redact
from .schema import Diagnosis

OUR_SIDE = {
    "s3_object_missing", "dynamodb_throttling", "dns_resolution_failure", "tcp_connection_timeout",
    "storefront_http_5xx", "storefront_rate_limited", "tls_certificate_error", "bad_config_deploy", "unknown",
}  # fmt: skip

PLAIN = {
    "invalid_isbn_checksum": (
        "the ISBN you entered is not valid, most likely because of a typing mistake",
        "Please compare it with the ISBN you were given, correct it, and submit your book again.",
    ),
    "missing_required_metadata": (
        "some required details about your book were left empty",
        "Please fill in every required field, such as title, author, language and categories, and submit it again.",
    ),
    "cover_too_small": (
        "your cover image is smaller than we need for a sharp result",
        "Please upload a cover that is at least 1000 pixels wide and 1600 pixels high, and submit your book again.",
    ),
    "corrupt_manuscript": (
        "we could not open your manuscript file",
        "Please export your book as an EPUB file again, check that it opens on your device, and upload the new file.",
    ),
    "price_currency_mismatch": (
        "one of your prices does not match the others, or uses the wrong currency for that country",
        "Please check the price and currency for each country, correct the one that differs, and submit it again.",
    ),
}
OURS = (
    "a technical problem on our side stopped it. Nothing is wrong with your book or your files",
    "You do not need to do anything. We are working on it and will submit your book again when it is fixed.",
)


def _object(**props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props)}


_TEXT = {"type": "string"}
_LIST = {"type": "array", "items": _TEXT, "minItems": 1, "maxItems": 3}
KB_SCHEMA = _object(title=_TEXT, symptoms=_LIST, root_cause=_TEXT, fix=_LIST, prevention=_LIST)
REPLY_SCHEMA = _object(subject=_TEXT, body=_TEXT)


def resolve(pipe: Pipeline, clean_submission: dict[str, Any]) -> str:
    """Resolve a sandbox incident for real: remove the fault, resubmit good files and run the job again."""
    from ..config import MARKETPLACES
    from ..faults import restore_config

    job_id = clean_submission["job_id"]
    for market in MARKETPLACES:
        pipe.storefront.set_fault(job_id, market, None)
    restore_config(pipe)
    pipe.submit(clean_submission)
    job = pipe.run(job_id)
    if job["status"] != "PUBLISHED":
        raise RuntimeError(f"{job_id} is still {job['status']}")
    return f"The cause was removed and the job was run again. Attempt {job['attempts']} ended as PUBLISHED."


def unsupported_terms(text: str, facts: str) -> list[str]:
    """Numbers, hostnames and code-like names in the text that the incident's facts do not contain."""
    found = re.findall(r"\d[\d.,:x-]*\d|\d|\b[\w-]+(?:\.[\w-]+)+\b|\b[A-Z][a-z]+[A-Z]\w+\b|\b\w+_\w+\b", text)
    known = facts.lower()
    return sorted({t for t in found if t.lower() not in known})


def _facts(diagnosis: Diagnosis, resolution: str) -> str:
    quotes = "\n".join(f"- {e.quote}" for e in diagnosis.evidence)
    return redact(
        f"Category: {diagnosis.root_cause_category}\nEvidence:\n{quotes}\nExplanation: {diagnosis.explanation}\n"
        f"Suggested fix: {diagnosis.suggested_fix}\nResolution: {resolution}"
    )


def _ask(llm: LLM, prompt: str, user: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    system, _ = load_prompt(prompt)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        reply = llm.chat(messages, max_tokens=400, schema=schema)
        value = json.loads(reply.text)
    except (LLMUnavailable, ValueError):
        return None
    ok = isinstance(value, dict) and all(value.get(k) for k in schema["required"])
    return value if ok else None


def _flatten(draft: dict[str, Any]) -> str:
    return "\n".join("\n".join(map(str, v)) if isinstance(v, list) else str(v) for v in draft.values())


def kb_article(diagnosis: Diagnosis, resolution: str, llm: LLM | None) -> tuple[str, str]:
    """Return (markdown, path used). An article with unsupported details is replaced by a plain template."""
    facts = _facts(diagnosis, resolution)
    draft = _ask(llm, "kb", facts, KB_SCHEMA) if llm else None
    path = "llm"
    if draft and unsupported_terms(_flatten(draft), facts):
        draft, path = None, "template_after_rejection"
    elif not draft:
        path = "template"
    if not draft:
        draft = {
            "title": diagnosis.root_cause_category.replace("_", " ").capitalize(),
            "symptoms": [e.quote for e in diagnosis.evidence],
            "root_cause": diagnosis.explanation,
            "fix": [diagnosis.suggested_fix, resolution],
            "prevention": ["Add a check that catches this before the stage runs."],
        }

    def items(values: list[str]) -> str:
        return "\n".join(f"- {v}" for v in values)

    quotes = "\n".join(f"    {e.quote}" for e in diagnosis.evidence)
    text = (
        f"# {draft['title']}\n\n"
        f"> Draft from synthetic incident {diagnosis.job_id} ({path}). "
        "An operator must review it before it joins `kb/`.\n\n"
        f"## Symptoms\n\n{items(draft['symptoms'])}\n\n## Root cause\n\n{draft['root_cause']}\n\n"
        f"## Fix\n\n{items(draft['fix'])}\n\n## Prevention\n\n{items(draft['prevention'])}\n\n"
        f"## Evidence\n\n{quotes}\n"
    )
    return text, path


_INTERNAL = re.compile(
    r"https?://|\d+\.\d+\.\d+|\b\w+\.invalid\b|\bHTTP\b|\bS3\b|Dynamo|\bDNS\b|\bTCP\b|\bTLS\b|\bSSL\b|\w+Error\b|\w+_\w+"
    r"|\bconfig|\[[^\]]*\]|INK-\d+",
    re.I,
)


def reply_problems(body: str) -> list[str]:
    problems = sorted({m.group(0) for m in _INTERNAL.finditer(body)})
    words = len(body.split())
    if not 25 <= words <= 130:
        problems.append(f"{words} words")
    return problems


def author_reply(diagnosis: Diagnosis, llm: LLM | None) -> tuple[dict[str, str], str]:
    """Draft a message to the author. Internal details or a bad length send it back to the template."""
    category = diagnosis.root_cause_category
    cause, action = PLAIN.get(category, OURS)
    path = "template"
    if llm:
        side = "our side" if category in OUR_SIDE else "the author's files or details"
        user = f"Cause: {cause}.\nThe problem is on: {side}.\nNext step: {action}"
        draft = _ask(llm, "reply", user, REPLY_SCHEMA)
        if draft and not reply_problems(f"{draft['subject']} {draft['body']}"):
            return {"subject": draft["subject"], "body": draft["body"]}, "llm"
        path = "template_after_rejection" if draft else "template"
    return {
        "subject": "Your book could not be published yet",
        "body": f"Thank you for submitting your book. We could not publish it yet because {cause}.\n\n{action}",
    }, path
