"""Service level objectives, evaluated against the emulated CloudWatch metrics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .aws import Aws
from .config import STAGES
from .metrics import SLOW_MS, stage_summary

Stages = dict[str, dict[str, Any]]


def _rate(top: float, bottom: float) -> float | None:
    return top / bottom if bottom else None


def _platform_errors(s: Stages) -> float | None:
    """Convert and quality check: a spike here means our change broke something, not a storefront."""
    return _rate(
        s["convert"]["errors"] + s["quality_check"]["errors"],
        s["convert"]["invocations"] + s["quality_check"]["invocations"],
    )


@dataclass(frozen=True)
class Slo:
    name: str
    description: str
    objective: float  # the measured value must stay on the right side of this
    higher_is_better: bool
    measure: Callable[[Stages], float | None]
    runbook: str


SLOS = [
    Slo(
        "ingestion-success", "Jobs that end up published", 0.80, True,
        lambda s: _rate(
            s["publish"]["invocations"] - s["publish"]["errors"], s["upload"]["invocations"]
        ),
        "docs/runbooks/README.md",
    ),
    Slo(
        "publish-errors", "Publish attempts that fail (storefront network trouble)", 0.10, False,
        lambda s: _rate(s["publish"]["errors"], s["publish"]["invocations"]),
        "docs/runbooks/storefront-network.md",
    ),
    Slo(
        "processing-errors", "Convert and quality-check runs that fail", 0.10, False,
        _platform_errors, "docs/runbooks/bad-config-deploy.md",
    ),
    Slo(
        "intake-errors", "Upload and validation runs that fail", 0.15, False,
        lambda s: _rate(
            s["upload"]["errors"] + s["validate_metadata"]["errors"],
            s["upload"]["invocations"] + s["validate_metadata"]["invocations"],
        ),
        "docs/runbooks/table-throttling.md",
    ),
    Slo(
        "stage-latency-p95", f"Stage runs slower than {SLOW_MS:.0f} ms (5% or less means p95 is within it)",
        0.05, False,
        lambda s: _rate(sum(x["slow_invocations"] for x in s.values()), sum(x["invocations"] for x in s.values())),
        "docs/runbooks/storefront-network.md",
    ),
]  # fmt: skip

MIN_SAMPLES = 5


def evaluate(aws: Aws, window_s: int = 300, record: bool = True) -> list[dict[str, Any]]:
    """Measure every SLO and write the result to a CloudWatch alarm of the same name."""
    stages = {s: stage_summary(aws, s, window_s) for s in STAGES}
    enough = stages["upload"]["invocations"] >= MIN_SAMPLES
    out = []
    for slo in SLOS:
        value = slo.measure(stages) if enough else None
        if value is None:
            state = "INSUFFICIENT_DATA"
        else:
            met = value >= slo.objective if slo.higher_is_better else value <= slo.objective
            state = "OK" if met else "ALARM"
        out.append(
            {
                "name": slo.name,
                "description": slo.description,
                "objective": slo.objective,
                "comparison": ">=" if slo.higher_is_better else "<=",
                "value": None if value is None else round(value, 4),
                "state": state,
                "runbook": slo.runbook,
            }  # fmt: skip
        )
        if record:
            aws.cw.set_alarm_state(AlarmName=slo.name, StateValue=state, StateReason=f"measured {value}")
    return out


def create_alarms(aws: Aws) -> None:
    """Alarms hold the state. The ratio itself is computed above: the emulator has no metric maths."""
    for slo in SLOS:
        aws.cw.put_metric_alarm(
            AlarmName=slo.name,
            AlarmDescription=f"{slo.description}. Runbook: {slo.runbook}",
            Namespace="Inkwell/SLO",
            MetricName=slo.name,
            Statistic="Average",
            Period=60,
            EvaluationPeriods=1,
            Threshold=slo.objective,
            ComparisonOperator="LessThanThreshold" if slo.higher_is_better else "GreaterThanThreshold",
        )
