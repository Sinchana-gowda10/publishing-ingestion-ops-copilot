"""Bulk ingestion of synthetic submissions, with a labelled share of injected faults."""

from __future__ import annotations

import random
import time
from collections import Counter
from typing import Any

from .faults import random_fault, restore_config, run_with_fault
from .generator import make_submissions
from .pipeline import Pipeline


def ingest(pipe: Pipeline, count: int = 500, fault_rate: float = 0.12, seed: int = 7) -> dict[str, Any]:
    rng = random.Random(seed)
    labels: dict[str, str] = {}
    outcome: Counter[str] = Counter()
    start = time.perf_counter()
    for sub in make_submissions(count, seed):
        fault = random_fault(rng) if rng.random() < fault_rate else None
        job = run_with_fault(pipe, sub, fault, seed=rng.randrange(10**6))
        if fault:
            labels[sub["job_id"]] = fault.kind
            if fault.kind == "bad_config_deploy":
                restore_config(pipe)
        outcome[job["status"]] += 1
    return {
        "submissions": count,
        "published": outcome["PUBLISHED"],
        "failed": outcome["FAILED"],
        "faults_injected": len(labels),
        "faults_by_type": dict(sorted(Counter(labels.values()).items())),
        "runtime_s": round(time.perf_counter() - start, 1),
        "labels": labels,
    }
