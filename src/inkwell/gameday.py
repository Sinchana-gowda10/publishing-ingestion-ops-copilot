"""Game day: inject a fault into live traffic and time how long the alert rules take to notice."""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime
from typing import Any

from .config import METRIC_NAMESPACE
from .copilot.agent import diagnose
from .faults import FAULTS, Fault, restore_config, run_with_fault
from .generator import make_submission
from .pipeline import Pipeline
from .slo import create_alarms, evaluate

SCENARIOS = [
    ("bad_config_deploy", "convert_formats_null", "processing-errors"),
    ("dns_resolution_failure", "DE", "publish-errors"),
    ("dynamodb_throttling", "validate_metadata", "intake-errors"),
    ("tcp_connection_timeout", "UK", "publish-errors"),
    ("tls_certificate_error", "expired", "publish-errors"),
]
WINDOW_S = 20
WARMUP_JOBS = 20
FAULT_SHARE = 0.5
TIMEOUT_S = 60


def _alarms(pipe: Pipeline) -> set[str]:
    return {r["name"] for r in evaluate(pipe.aws, WINDOW_S) if r["state"] == "ALARM"}


def run_scenario(pipe: Pipeline, kind: str, variant: str, expected: str, seed: int = 1) -> dict[str, Any]:
    """Healthy traffic, then the fault on half of the jobs. Times are wall clock seconds."""
    if variant not in FAULTS[kind]:
        raise ValueError(f"{kind} has no variant {variant}")
    create_alarms(pipe.aws)
    rng = random.Random(seed)
    number = seed * 1000
    timeline = []

    def note(text: str) -> None:
        timeline.append(f"{datetime.now(UTC).strftime('%H:%M:%S.%f')[:-3]}Z {text}")

    def traffic(fault: Fault | None) -> dict[str, Any]:
        nonlocal number
        number += 1
        return run_with_fault(pipe, make_submission(rng, number), fault, seed=number)

    for _ in range(WARMUP_JOBS):
        traffic(None)
    before = _alarms(pipe)
    if before:
        raise RuntimeError(f"alarms before the fault: {before}")
    note(f"{WARMUP_JOBS} healthy jobs processed, no alarm")

    note(f"fault injected: {kind} ({variant})")
    injected = time.perf_counter()
    failed: list[str] = []
    fired: set[str] = set()
    jobs = 0
    while not fired and time.perf_counter() - injected < TIMEOUT_S:
        jobs += 1
        broken = kind == "bad_config_deploy" or rng.random() < FAULT_SHARE
        job = traffic(Fault(kind, variant) if broken else None)
        if job["status"] == "FAILED":
            failed.append(job["job_id"])
        fired = _alarms(pipe)
    detected = time.perf_counter() - injected if fired else None
    note(f"alarm: {', '.join(sorted(fired))}" if fired else "no alarm before the time limit")

    finding = diagnose(pipe, failed[-1]) if failed else None
    if finding:
        note(f"rules diagnosis of {finding.job_id}: {finding.root_cause_category}")
    restore_config(pipe)
    note("fault removed")
    retried = [pipe.run(j)["status"] for j in failed]
    note(f"{retried.count('PUBLISHED')} of {len(failed)} failed jobs published on retry")
    return {
        "scenario": kind, "variant": variant, "expected_alarm": expected, "alarms": sorted(fired),
        "detected": expected in fired,
        "time_to_detect_s": None if detected is None else round(detected, 2),
        "jobs_until_alarm": jobs, "jobs_failed": len(failed), "recovered_on_retry": retried.count("PUBLISHED"),
        "diagnosis": finding.root_cause_category if finding else None, "timeline": timeline,
    }  # fmt: skip


def run_all() -> dict[str, Any]:
    from .pipeline import local_pipeline

    results = []
    for i, (kind, variant, expected) in enumerate(SCENARIOS, 1):
        with local_pipeline() as pipe:  # a fresh platform, so scenarios cannot influence each other
            results.append(run_scenario(pipe, kind, variant, expected, seed=i))
    return {
        "note": "Wall clock on an emulated platform with continuous synthetic traffic. Not a production figure.",
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "metric_window_s": WINDOW_S, "metrics_namespace": METRIC_NAMESPACE, "scenarios": results,
    }  # fmt: skip
