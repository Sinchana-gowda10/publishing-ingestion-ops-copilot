"""Clients for *emulated* AWS (moto). Real AWS is never contacted: credentials are dummies and a
connection is only made inside moto's in-process mock or to an explicit emulator endpoint."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .config import BUCKET, CONTROL_TABLE, JOBS_V2, REGION, Settings


class Aws:
    def __init__(self, endpoint_url: str | None = None) -> None:
        session = boto3.session.Session(
            aws_access_key_id="testing",
            aws_secret_access_key="testing",  # noqa: S106 - dummy value for the emulator
            region_name=REGION,
        )
        cfg = Config(retries={"max_attempts": 1}, s3={"addressing_style": "path"})
        kw: dict[str, Any] = {"endpoint_url": endpoint_url or None, "config": cfg}
        self.s3 = session.client("s3", **kw)
        self.cw = session.client("cloudwatch", **kw)
        self.ddb = session.resource("dynamodb", **kw)

    # -- S3 helpers -------------------------------------------------------
    def put_json(self, key: str, value: Any) -> None:
        self.s3.put_object(Bucket=BUCKET, Key=key, Body=json.dumps(value).encode())

    def get_json(self, key: str) -> Any:
        return json.loads(self.get_bytes(key))

    def get_bytes(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()

    # -- fault injection --------------------------------------------------
    @contextlib.contextmanager
    def throttled_writes(self, calls: int) -> Iterator[None]:
        """Fail the next `calls` DynamoDB writes with a genuine ClientError.

        moto has no capacity model, so the throttle is injected at botocore's before-call hook:
        application code sees exactly the exception type and text a throttled table produces."""
        left = {"n": calls}

        def handler(**_: Any) -> tuple[Any, dict] | None:
            if left["n"] <= 0:
                return None
            left["n"] -= 1
            err = {
                "Code": "ProvisionedThroughputExceededException",
                "Message": "The level of configured provisioned throughput for the table was exceeded.",
            }
            return SimpleNamespace(status_code=400), {
                "Error": err,
                "ResponseMetadata": {"HTTPStatusCode": 400},
            }

        events = self.ddb.meta.client.meta.events
        events.register("before-call.dynamodb.PutItem", handler)
        try:
            yield
        finally:
            events.unregister("before-call.dynamodb.PutItem", handler)


def ensure_table(aws: Aws, name: str, key: str, gsi: str | None = None) -> None:
    attrs = [{"AttributeName": key, "AttributeType": "S"}]
    extra: dict[str, Any] = {}
    if gsi:
        attrs.append({"AttributeName": gsi, "AttributeType": "S"})
        extra["GlobalSecondaryIndexes"] = [
            {
                "IndexName": f"by_{gsi}",
                "KeySchema": [{"AttributeName": gsi, "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ]
    try:
        aws.ddb.create_table(
            TableName=name,
            KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
            AttributeDefinitions=attrs,
            BillingMode="PAY_PER_REQUEST",
            **extra,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceInUseException":
            raise


def bootstrap(aws: Aws) -> None:
    """Create bucket, tables and the default pipeline config. Safe to run repeatedly."""
    from .pipeline_config import DEFAULT_CONFIG, deploy_config, has_config

    with contextlib.suppress(aws.s3.exceptions.BucketAlreadyOwnedByYou):
        aws.s3.create_bucket(Bucket=BUCKET)
    ensure_table(aws, CONTROL_TABLE, "pk")
    ensure_table(aws, JOBS_V2, "job_id", gsi="status")
    if not has_config(aws):
        deploy_config(aws, DEFAULT_CONFIG, version=42, age_minutes=12 * 24 * 60)


@contextlib.contextmanager
def emulated_aws(settings: Settings | None = None) -> Iterator[Aws]:
    """Yield bootstrapped clients: external moto server if configured, else in-process moto."""
    settings = settings or Settings()
    if settings.aws_endpoint_url:
        aws = Aws(settings.aws_endpoint_url)
        bootstrap(aws)
        yield aws
        return
    from moto import mock_aws

    with mock_aws():
        aws = Aws()
        bootstrap(aws)
        yield aws
