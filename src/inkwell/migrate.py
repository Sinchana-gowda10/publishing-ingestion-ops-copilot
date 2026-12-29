"""Job schema migration v1 -> v2.

Order: backfill (dry run first) -> verify -> cut over -> (if needed) roll back. v1 stays untouched
until the operator removes it, and a rollback copies jobs written after the cut-over back to v1."""

from __future__ import annotations

import random
from datetime import UTC, datetime
from typing import Any

from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

from .aws import Aws, ensure_table
from .config import JOBS_V1, JOBS_V2, STAGES
from .jobs import SCHEMA_VERSION, _plain, active_table, set_active_table, to_v1, to_v2


def _scan(aws: Aws, table: str) -> dict[str, dict[str, Any]]:
    items, kw = [], {}
    while True:
        page = aws.ddb.Table(table).scan(**kw)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return {i["job_id"]: _plain(i) for i in items}
        kw = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def seed_v1(aws: Aws, count: int = 500, seed: int = 5) -> None:
    """Create the legacy table with synthetic history and make it the active one."""
    ensure_table(aws, JOBS_V1, "job_id")
    rng = random.Random(seed)
    base = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
    with aws.ddb.Table(JOBS_V1).batch_writer() as batch:
        for n in range(count):
            item = {
                "job_id": f"OLD-{n:06d}", "state": "PUBLISHED:publish", "tries": str(rng.randint(1, 3)),
                "title": f"Synthetic Title {n}", "cfg": "41", "ts": str(base + n * 60),
            }  # fmt: skip
            if rng.random() < 0.15:
                item |= {"state": f"FAILED:{rng.choice(STAGES)}", "err": "StorefrontError|HTTP 503 | body=busy"}
            batch.put_item(Item=item)
    set_active_table(aws, JOBS_V1)


def backfill(aws: Aws, dry_run: bool = False) -> dict[str, Any]:
    """Copy v1 to v2. Never overwrites a v2 item, so it can be repeated safely."""
    old = _scan(aws, JOBS_V1)
    existing = _scan(aws, JOBS_V2)
    written = skipped = 0
    bad: list[str] = []
    table = aws.ddb.Table(JOBS_V2)
    for job_id, item in old.items():
        try:
            new = to_v2(item)
        except (KeyError, ValueError) as exc:
            bad.append(f"{job_id}: {type(exc).__name__} {exc}")
            continue
        if job_id in existing:
            skipped += 1
            continue
        if not dry_run:
            try:
                table.put_item(Item=new, ConditionExpression=Attr("job_id").not_exists())
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                skipped += 1
                continue
        written += 1
    return {"dry_run": dry_run, "v1_items": len(old), "to_write" if dry_run else "written": written,
            "skipped_existing": skipped, "unreadable": bad}  # fmt: skip


def verify(aws: Aws) -> dict[str, Any]:
    """Compare counts and every item. Reversing v2 must give back exactly the v1 item."""
    old, new = _scan(aws, JOBS_V1), _scan(aws, JOBS_V2)
    missing = sorted(set(old) - set(new))
    different = sorted(j for j in set(old) & set(new) if to_v1(new[j]) != old[j])
    wrong_version = sorted(j for j, i in new.items() if i.get("schema_version") != SCHEMA_VERSION)
    return {
        "v1_count": len(old), "v2_count": len(new), "missing": len(missing), "different": len(different),
        "wrong_version": len(wrong_version), "ok": not (missing or different or wrong_version),
        "examples": (missing + different + wrong_version)[:5],
    }  # fmt: skip


def cut_over(aws: Aws) -> None:
    if not verify(aws)["ok"]:
        raise RuntimeError("verification failed, cut-over refused")
    set_active_table(aws, JOBS_V2)


def roll_back(aws: Aws) -> dict[str, int]:
    """Copy everything v2 has gained or changed back to v1, then switch reads and writes back."""
    old, new = _scan(aws, JOBS_V1), _scan(aws, JOBS_V2)
    copied = 0
    for job_id, item in new.items():
        reverse = to_v1(item)
        if old.get(job_id) != reverse:
            aws.ddb.Table(JOBS_V1).put_item(Item=reverse)
            copied += 1
    set_active_table(aws, JOBS_V1)
    return {"copied_back": copied}


def rehearse(count: int = 500) -> dict[str, Any]:
    """The whole migration on a sandbox, including a rollback and a second cut-over."""
    from .generator import make_submissions
    from .jobs import JobStore
    from .pipeline import local_pipeline

    with local_pipeline() as pipe:
        aws = pipe.aws
        seed_v1(aws, count)
        report: dict[str, Any] = {"dry_run": backfill(aws, dry_run=True)}
        report["v2_items_after_dry_run"] = len(_scan(aws, JOBS_V2))
        report["backfill"] = backfill(aws)
        report["second_backfill"] = backfill(aws)
        report["verify"] = verify(aws)
        cut_over(aws)
        for sub in make_submissions(5, seed=8):  # new work lands in v2 only
            pipe.run(pipe.submit(sub))
        report["rollback"] = roll_back(aws)
        report["active_after_rollback"] = active_table(aws)
        report["jobs_visible_after_rollback"] = len(JobStore(aws).list())
        report["verify_after_rollback"] = verify(aws)
        cut_over(aws)
        report["active_at_end"] = active_table(aws)
    return report
