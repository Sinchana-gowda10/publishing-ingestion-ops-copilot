"""Job state in DynamoDB. Understands the legacy v1 and the current v2 item shapes."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .aws import Aws
from .config import CONTROL_TABLE, JOBS_V1, JOBS_V2

SCHEMA_VERSION = 2


def to_v2(old: dict[str, Any]) -> dict[str, Any]:
    """v1 packed status+stage and error text into strings and stored epoch seconds as text."""
    status, _, stage = old["state"].partition(":")
    kind, _, message = old.get("err", "").partition("|")
    new: dict[str, Any] = {
        "job_id": old["job_id"],
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "attempts": int(old.get("tries", "1")),
        "title": old.get("title", ""),
        "config_version": int(old.get("cfg", "0")),
        "updated_at": datetime.fromtimestamp(int(old["ts"]), UTC).isoformat(),
    }
    if stage:
        new["stage"] = stage
    if kind:
        new["error"] = {"type": kind, "message": message}
    return new


def to_v1(new: dict[str, Any]) -> dict[str, Any]:
    """Reverse mapping, needed so a rollback does not lose jobs written after cut-over."""
    old = {
        "job_id": new["job_id"],
        "state": new["status"] + (f":{new['stage']}" if new.get("stage") else ""),
        "tries": str(new.get("attempts", 1)),
        "title": new.get("title", ""),
        "cfg": str(new.get("config_version", 0)),
        "ts": str(int(datetime.fromisoformat(new["updated_at"]).timestamp())),
    }
    if new.get("error"):
        old["err"] = f"{new['error']['type']}|{new['error']['message']}"
    return old


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def active_table(aws: Aws) -> str:
    item = aws.ddb.Table(CONTROL_TABLE).get_item(Key={"pk": "active_jobs_table"}).get("Item")
    return item["value"] if item else JOBS_V2


def set_active_table(aws: Aws, name: str) -> None:
    aws.ddb.Table(CONTROL_TABLE).put_item(Item={"pk": "active_jobs_table", "value": name})


class JobStore:
    def __init__(self, aws: Aws) -> None:
        self.aws = aws

    def put(self, job: dict[str, Any], on_retry: Any = None, attempts: int = 3) -> None:
        name = active_table(self.aws)
        job = {**job, "schema_version": SCHEMA_VERSION, "updated_at": datetime.now(UTC).isoformat()}
        item = to_v1(job) if name == JOBS_V1 else job
        for attempt in range(1, attempts + 1):
            try:
                self.aws.ddb.Table(name).put_item(Item=item)
                return
            except ClientError as exc:
                if attempt == attempts:
                    raise
                if on_retry:
                    on_retry(attempt, attempts, exc)
                time.sleep(0.01 * 2**attempt)

    def get(self, job_id: str) -> dict[str, Any] | None:
        name = active_table(self.aws)
        item = self.aws.ddb.Table(name).get_item(Key={"job_id": job_id}).get("Item")
        if not item:
            return None
        return _plain(to_v2(item) if name == JOBS_V1 else item)

    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        name = active_table(self.aws)
        table = self.aws.ddb.Table(name)
        if status and name == JOBS_V2:
            call, kw = table.query, {"IndexName": "by_status", "KeyConditionExpression": Key("status").eq(status)}
        else:
            call, kw = table.scan, {}
        items: list[dict[str, Any]] = []
        while True:
            page = call(**kw)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                break
            kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        jobs = [_plain(to_v2(i) if name == JOBS_V1 else i) for i in items]
        return sorted((j for j in jobs if not status or j["status"] == status), key=lambda j: j["job_id"])
