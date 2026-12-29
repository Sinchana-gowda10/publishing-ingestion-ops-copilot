"""Runs a job through the stages, recording state, logs and metrics."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from .aws import Aws, emulated_aws
from .config import BUCKET, MARKETPLACES, STAGES, Settings
from .jobs import JobStore
from .metrics import MetricBuffer
from .pipeline_config import load_config
from .stages import HANDLERS, Context, JobLog
from .storefront import Storefront, local_storefront


class Pipeline:
    def __init__(self, aws: Aws, storefront: Storefront) -> None:
        self.aws = aws
        self.storefront = storefront
        self.jobs = JobStore(aws)
        self.http = httpx.Client(verify=storefront.trust, trust_env=False)

    def close(self) -> None:
        self.http.close()

    def submit(self, submission: dict[str, Any]) -> str:
        """Store the author's files. This is what an upload does before the stages run."""
        job = submission["job_id"]
        self.aws.put_json(f"submissions/{job}/metadata.json", submission["metadata"])
        self.aws.s3.put_object(Bucket=BUCKET, Key=f"submissions/{job}/manuscript.epub", Body=submission["manuscript"])
        return job

    def run(
        self,
        job_id: str,
        endpoints: dict[str, str] | None = None,
        before_stage: Callable[[str], None] | None = None,
        db_faults: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """Process a job. The optional arguments are the fault injector's hooks."""
        previous = self.jobs.get(job_id)
        attempts = (previous or {}).get("attempts", 0) + 1
        config, version, age = load_config(self.aws)
        log = JobLog(job_id, self.read_log(job_id))
        log.write("INFO", "pipeline", f"attempt {attempts} started, config v{version} deployed {age} min ago")
        routes = dict.fromkeys(MARKETPLACES, self.storefront.url) | (endpoints or {})
        ctx = Context(self.aws, self.storefront, self.http, config, log, routes)
        metrics = MetricBuffer(self.aws)
        job: dict[str, Any] = {
            "job_id": job_id,
            "status": "RUNNING",
            "attempts": attempts,
            "config_version": version,
            "title": "",
        }
        event: dict[str, Any] = {"job_id": job_id}
        for stage in STAGES:
            start = time.perf_counter()
            failure: Exception | None = None
            try:
                if before_stage:
                    before_stage(stage)
                event = HANDLERS[stage](event, ctx)
                job["stage"] = stage
                with self.aws.throttled_writes((db_faults or {}).get(stage, 0)):
                    self.jobs.put(job, on_retry=self._log_retry(log, stage))
            except Exception as exc:  # noqa: BLE001 - every stage failure becomes job state
                failure = exc
            metrics.record_stage(stage, (time.perf_counter() - start) * 1000, failure is not None)
            if failure:
                message = " ".join(str(failure).split())
                log.write("ERROR", stage, f"{type(failure).__name__}: {message}")
                job |= {
                    "status": "FAILED",
                    "stage": stage,
                    "error": {"type": type(failure).__name__, "message": message[:500]},
                }
                break
        else:
            job["status"] = "PUBLISHED"
        with contextlib.suppress(self.aws.s3.exceptions.NoSuchKey):
            job["title"] = str(self.aws.get_json(f"submissions/{job_id}/metadata.json").get("title", ""))[:200]
        self.jobs.put(job)
        self.aws.s3.put_object(Bucket=BUCKET, Key=f"logs/{job_id}.log", Body="\n".join(log.lines).encode())
        metrics.flush()
        return self.jobs.get(job_id) or job

    @staticmethod
    def _log_retry(log: JobLog, stage: str) -> Callable[[int, int, Exception], None]:
        def write(attempt: int, attempts: int, exc: Exception) -> None:
            log.write("WARN", stage, f"job state write failed, retry {attempt}/{attempts}: {exc}")

        return write

    def read_log(self, job_id: str) -> list[str]:
        try:
            return self.aws.get_bytes(f"logs/{job_id}.log").decode().splitlines()
        except self.aws.s3.exceptions.NoSuchKey:
            return []


@contextlib.contextmanager
def local_pipeline(settings: Settings | None = None) -> Iterator[Pipeline]:
    """A complete platform: emulated AWS plus a storefront (external one if configured)."""
    settings = settings or Settings()
    with emulated_aws(settings) as aws:
        if settings.storefront_url:
            pipe = Pipeline(aws, Storefront(settings.storefront_url))
            yield pipe
            pipe.close()
        else:
            with local_storefront() as shop:
                pipe = Pipeline(aws, shop)
                yield pipe
                pipe.close()
