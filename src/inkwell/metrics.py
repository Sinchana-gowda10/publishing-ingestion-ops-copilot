"""CloudWatch-style metrics on the emulator.

The emulator has no percentile statistics, so alongside raw latency each stage emits
SlowInvocations (latency over the SLO threshold). "p95 <= threshold" is then exactly
"slow share <= 5%", which a plain Sum can answer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from .aws import Aws
from .config import METRIC_NAMESPACE

SLOW_MS = 750.0


class MetricBuffer:
    """Collects data points for one job and sends them in one call."""

    def __init__(self, aws: Aws) -> None:
        self.aws = aws
        self.data: list[dict[str, Any]] = []

    def add(self, name: str, value: float, stage: str, unit: str = "Count") -> None:
        self.data.append(
            {
                "MetricName": name,
                "Dimensions": [{"Name": "Stage", "Value": stage}],
                "Timestamp": datetime.now(UTC),
                "Value": value,
                "Unit": unit,
            }
        )

    def record_stage(self, stage: str, latency_ms: float, failed: bool) -> None:
        self.add("Invocations", 1, stage)
        self.add("Errors", int(failed), stage)
        self.add("LatencyMs", latency_ms, stage, "Milliseconds")
        self.add("SlowInvocations", int(latency_ms > SLOW_MS), stage)

    def flush(self) -> None:
        if self.data:
            self.aws.cw.put_metric_data(Namespace=METRIC_NAMESPACE, MetricData=self.data)
            self.data = []


def metric_sum(aws: Aws, name: str, stage: str, window_s: int = 300, stat: str = "Sum") -> float:
    """One statistic over the trailing window (one-second granularity)."""
    end = datetime.now(UTC) + timedelta(seconds=1)
    res = aws.cw.get_metric_statistics(
        Namespace=METRIC_NAMESPACE,
        MetricName=name,
        Dimensions=[{"Name": "Stage", "Value": stage}],
        StartTime=end - timedelta(seconds=window_s + 1),
        EndTime=end,
        Period=60 * (window_s // 60 + 1),
        Statistics=[stat],
    )
    points = [p[stat] for p in res["Datapoints"]]
    if not points:
        return 0.0
    return max(points) if stat == "Maximum" else sum(points)


def stage_summary(aws: Aws, stage: str, window_s: int = 300) -> dict[str, Any]:
    count = metric_sum(aws, "Invocations", stage, window_s)
    errors = metric_sum(aws, "Errors", stage, window_s)
    total = metric_sum(aws, "LatencyMs", stage, window_s)
    return {
        "stage": stage,
        "window_s": window_s,
        "invocations": int(count),
        "errors": int(errors),
        "error_rate": round(errors / count, 3) if count else 0.0,
        "avg_latency_ms": round(total / count, 1) if count else 0.0,
        "slow_invocations": int(metric_sum(aws, "SlowInvocations", stage, window_s)),
    }
