"""Deterministic diagnoser: the evaluation baseline, and the fallback when no model is available."""

from __future__ import annotations

import re
import time

from ..faults import NEEDS_HUMAN
from .context import Bundle
from .schema import Diagnosis, Evidence

RULES: list[tuple[str, str]] = [
    (r"CERTIFICATE_VERIFY_FAILED|certificate", "tls_certificate_error"),
    (r"getaddrinfo|Name or service not known|name resolution|No address associated", "dns_resolution_failure"),
    (r"HTTP 429|rate limit", "storefront_rate_limited"),
    (r"HTTP 5\d\d", "storefront_http_5xx"),
    (r"connect timeout|timed out", "tcp_connection_timeout"),
    (r"NoSuchKey|specified key does not exist", "s3_object_missing"),
    (r"ProvisionedThroughputExceeded|Throttling", "dynamodb_throttling"),
    (r"checksum", "invalid_isbn_checksum"),
    (r"required field", "missing_required_metadata"),
    (r"price list inconsistent", "price_currency_mismatch"),
    (r"cover is", "cover_too_small"),
    (r"manuscript container|manuscript format", "corrupt_manuscript"),
    (r"TypeError|KeyError|AttributeError", "bad_config_deploy"),
]

FIXES = {
    "invalid_isbn_checksum": "Ask the author to correct the ISBN and resubmit.",
    "missing_required_metadata": "Ask the author to fill in the missing field and resubmit.",
    "cover_too_small": "Ask the author to upload a larger cover image.",
    "corrupt_manuscript": "Ask the author to export the manuscript as EPUB again and upload it.",
    "s3_object_missing": "Find out what removed the object, restore it, then retry the job.",
    "dynamodb_throttling": "Retry with backoff. If it repeats, raise the table's write capacity.",
    "dns_resolution_failure": "Check the storefront hostname and its DNS record, then retry.",
    "tcp_connection_timeout": "Check routing and firewall rules to the storefront, then retry.",
    "storefront_http_5xx": "Wait for the storefront to recover, then retry the job.",
    "storefront_rate_limited": "Wait for the Retry-After time, slow down publishing, then retry.",
    "tls_certificate_error": "Have the storefront certificate renewed or corrected. Do not switch off verification.",
    "price_currency_mismatch": "Ask the author to correct the price for that marketplace.",
    "bad_config_deploy": "Roll back to the previous config version, then retry the failed jobs.",
    "unknown": "A person needs to look at the log.",
}


def diagnose_with_rules(bundle: Bundle, path: str = "rules", note: str = "") -> Diagnosis:
    start = time.perf_counter()
    errors = [line for line in bundle.log_lines if line.startswith("ERROR")]
    line = errors[-1] if errors else bundle.job_line
    category = next((c for pattern, c in RULES if errors and re.search(pattern, line)), "unknown")
    known = category != "unknown"
    return Diagnosis(
        job_id=bundle.job["job_id"],
        path=path,
        root_cause_category=category,
        explanation=f"The last error line matches the rule for {category}."
        if known
        else "No rule matches the last error.",
        evidence=[Evidence(source="log" if errors else "job", quote=line)],
        suggested_fix=FIXES[category],
        confidence=0.9 if known else 0.2,
        escalate=category in NEEDS_HUMAN or not known,
        human_summary="" if known else f"Unrecognised failure in stage {bundle.job.get('stage')}: {line}",
        injection_suspected=bundle.injection_suspected,
        latency_s=round(time.perf_counter() - start, 4),
        note=note,
    )
