"""Fault injection with ground-truth labels.

The label never enters the job record, logs or metrics: only the *effects* of the fault do."""

from __future__ import annotations

import contextlib
import copy
import random
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from .config import BUCKET, MARKETPLACES
from .isbn import check_digit
from .pipeline import Pipeline
from .pipeline_config import DEFAULT_CONFIG, broken_config, deploy_config
from .storefront import DNS_FAIL_URL, TCP_FAIL_URL

# fault type -> variants. The first two of each are used in the dev split of the evaluation.
FAULTS: dict[str, list[str]] = {
    "invalid_isbn_checksum": ["wrong_digit", "transposed", "typo_middle"],
    "missing_required_metadata": ["title", "categories", "author", "blank_language"],
    "cover_too_small": ["both", "narrow", "short"],
    "corrupt_manuscript": ["not_a_zip", "pdf", "truncated", "missing_chapter", "empty"],
    "s3_object_missing": ["manuscript", "converted_before_publish", "converted_before_quality"],
    "dynamodb_throttling": ["convert", "publish", "validate_metadata", "quality_check"],
    "dns_resolution_failure": ["UK", "DE", "JP", "IN"],
    "tcp_connection_timeout": ["DE", "UK", "IN", "US"],
    "storefront_http_5xx": ["500", "503", "502", "504"],
    "storefront_rate_limited": ["US", "JP", "UK", "DE"],
    "tls_certificate_error": ["self_signed", "expired", "wrong_host"],
    "price_currency_mismatch": ["wrong_currency", "wrong_amount", "decimal_slip"],
    "bad_config_deploy": [
        "convert_formats_null",
        "quality_key_removed",
        "cover_units_wrong",
        "word_floor_typo",
        "convert_limit_string",
        "validate_key_removed",
    ],
}

# Faults no automatic retry or author action can fix: a human operator has to act.
NEEDS_HUMAN = {"s3_object_missing", "dns_resolution_failure", "tls_certificate_error", "bad_config_deploy"}

# Recovered hiccups that appear in the log before the real failure.
NOISE = ("none", "blip_503", "blip_429", "blip_throttle")


@dataclass(frozen=True)
class Fault:
    kind: str
    variant: str
    noise: str = "none"


def _mutate(submission: dict[str, Any], fault: Fault, rng: random.Random) -> None:
    meta, v = submission["metadata"], fault.variant
    if fault.kind == "invalid_isbn_checksum":
        isbn = meta["isbn"]
        if v == "transposed":
            for i in range(3, 11):
                swapped = isbn[:i] + isbn[i + 1] + isbn[i] + isbn[i + 2 :]
                if check_digit(swapped[:12]) != swapped[12]:
                    meta["isbn"] = swapped
                    return
        pos = 6 if v == "typo_middle" else 12
        meta["isbn"] = isbn[:pos] + str((int(isbn[pos]) + rng.randint(1, 9)) % 10) + isbn[pos + 1 :]
    elif fault.kind == "missing_required_metadata":
        if v == "blank_language":
            meta["language"] = "  "
        else:
            del meta[v]
    elif fault.kind == "cover_too_small":
        if v in ("both", "narrow"):
            meta["cover"]["width"] = rng.randint(200, 900)
        if v in ("both", "short"):
            meta["cover"]["height"] = rng.randint(300, 1500)
    elif fault.kind == "corrupt_manuscript":
        raw = submission["manuscript"]
        submission["manuscript"] = {
            "not_a_zip": b"\x00\x01garbage" * 40,
            "pdf": b"%PDF-1.7 fake" * 30,
            "truncated": raw[: len(raw) // 2],
            "missing_chapter": raw.replace(b"chapter1.xhtml", b"chapterX.xhtml"),
            "empty": b"",
        }[v]
    elif fault.kind == "price_currency_mismatch":
        market = rng.choice(["UK", "DE", "IN", "JP"])
        price = meta["prices"][market]
        if v == "wrong_currency":
            price["currency"] = "USD"
        else:
            price["amount"] = round(price["amount"] * (100 if v == "decimal_slip" else 2.5), 2)


@contextlib.contextmanager
def fault_active(
    pipe: Pipeline, submission: dict[str, Any], fault: Fault | None, seed: int = 0
) -> Iterator[dict[str, Any]]:
    """Submit and process one job, keeping storefront faults in place until the block ends.

    Diagnostic tools can then see the same outage the job saw. A bad config stays until
    `restore_config` is called, as it would in production."""
    submission = copy.deepcopy(submission)
    rng = random.Random(seed)
    endpoints: dict[str, str] = {}
    db_faults: dict[str, int] = {}
    before = None
    job = submission["job_id"]
    kind, v = (fault.kind, fault.variant) if fault else ("", "")
    shop_rules: list[str] = []

    if fault:
        _mutate(submission, fault, rng)
        if fault.noise in ("blip_503", "blip_429"):
            pipe.storefront.set_fault(job, "US", int(fault.noise[-3:]), times=1)
            shop_rules.append("US")
        elif fault.noise == "blip_throttle":
            db_faults["upload"] = 1

    if kind == "dynamodb_throttling":
        db_faults[v] = 3
    elif kind == "dns_resolution_failure":
        endpoints[v] = DNS_FAIL_URL.format(market=v.lower())
    elif kind == "tcp_connection_timeout":
        endpoints[v] = TCP_FAIL_URL
    elif kind == "tls_certificate_error":
        endpoints[rng.choice(["UK", "DE", "IN", "JP"])] = pipe.storefront.tls_urls[v]
    elif kind in ("storefront_http_5xx", "storefront_rate_limited"):
        market = v if kind == "storefront_rate_limited" else rng.choice(["UK", "DE", "IN", "JP"])
        pipe.storefront.set_fault(job, market, 429 if kind == "storefront_rate_limited" else int(v))
        shop_rules.append(market)
    elif kind == "bad_config_deploy":
        deploy_config(pipe.aws, broken_config(v), version=43, age_minutes=rng.randint(1, 9))
    elif kind == "s3_object_missing":
        key, at = {
            "manuscript": (f"submissions/{job}/manuscript.epub", "convert"),
            "converted_before_quality": (f"converted/{job}.json", "quality_check"),
            "converted_before_publish": (f"converted/{job}.json", "publish"),
        }[v]

        def before(stage: str) -> None:
            if stage == at:
                pipe.aws.s3.delete_object(Bucket=BUCKET, Key=key)

    pipe.submit(submission)
    try:
        yield pipe.run(job, endpoints=endpoints, before_stage=before, db_faults=db_faults)
    finally:
        for market in shop_rules:
            pipe.storefront.set_fault(job, market, None)


def run_with_fault(pipe: Pipeline, submission: dict[str, Any], fault: Fault | None, seed: int = 0) -> dict[str, Any]:
    with fault_active(pipe, submission, fault, seed) as job:
        return job


def restore_config(pipe: Pipeline) -> None:
    deploy_config(pipe.aws, DEFAULT_CONFIG, version=42, age_minutes=12 * 24 * 60)


def random_fault(rng: random.Random) -> Fault:
    kind = rng.choice(sorted(FAULTS))
    return Fault(kind, rng.choice(FAULTS[kind]), rng.choice(NOISE))


assert set(MARKETPLACES) >= set(FAULTS["dns_resolution_failure"])  # noqa: S101
