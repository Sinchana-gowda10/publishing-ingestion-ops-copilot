"""Read-only diagnostic tools the model may call.

Nothing here can change state. Arguments come from a model that has read untrusted text, so each
tool checks them against this job: only its own record and files, and only hosts that its publish
stage actually contacted."""

from __future__ import annotations

import re
import socket
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx
from botocore.exceptions import ClientError

from ..config import BUCKET, STAGES
from ..metrics import stage_summary
from ..pipeline import Pipeline

MAX_CALLS = 3


class ToolRefused(Exception):
    """The call is outside what this job allows."""


class Toolbox:
    def __init__(self, pipe: Pipeline, job_id: str) -> None:
        self.pipe = pipe
        self.job_id = job_id
        problems = [x for x in pipe.read_log(job_id) if re.search(r" (WARN |ERROR) \[publish\] ", x)]
        self.endpoints = set(re.findall(r"storefront [A-Z]{2} (https?://[^\s;]+)", "\n".join(problems)))
        self.markets = dict(re.findall(r"storefront ([A-Z]{2}) (https?://[^\s;]+)", "\n".join(problems)))
        self.tools: dict[str, tuple[Callable[..., str], str, dict[str, Any]]] = {
            "dns_lookup": (self.dns_lookup, "Resolve a storefront hostname.", {"host": "hostname from the log"}),
            "tcp_connect": (
                self.tcp_connect, "Try a TCP connection to a storefront.",
                {"host": "hostname or IP from the log", "port": "port number"},
            ),
            "http_probe": (self.http_probe, "GET a storefront's status page.", {"url": "URL from the log"}),
            "s3_head_object": (
                self.s3_head_object, "Check whether a file of this job exists.",
                {"key": f"submissions/{job_id}/manuscript.epub or converted/{job_id}.json"},
            ),
            "ddb_get_job": (self.ddb_get_job, "Read this job's record.", {"job_id": "job id"}),
            "get_metrics": (self.get_metrics, "Error rate of a stage.", {"stage": f"one of {', '.join(STAGES)}"}),
        }  # fmt: skip

    def specs(self) -> list[dict[str, Any]]:
        out = []
        for name, (_, description, params) in self.tools.items():
            props = {p: {"type": "string", "description": d} for p, d in params.items()}
            schema = {"type": "object", "properties": props, "required": list(params)}
            out.append(
                {"type": "function", "function": {"name": name, "description": description, "parameters": schema}}
            )
        return out

    def call(self, name: str, args: dict[str, Any]) -> str:
        """Run one tool and return a single line. Bad calls return an error line, never raise."""
        shown = ", ".join(f"{k}={str(v)[:80]}" for k, v in args.items())
        if name not in self.tools:
            return f"{name[:40]}({shown}): refused, no such tool"
        fn, _, params = self.tools[name]
        if set(args) != set(params):
            return f"{name}({shown}): refused, expected arguments {sorted(params)}"
        try:
            result = fn(**{k: str(v).strip() for k, v in args.items()})
        except ToolRefused as exc:
            result = f"refused, {exc}"
        return " ".join(f"{name}({shown}): {result}".split())[:300]

    def _check_host(self, host: str) -> None:
        if host not in {urlparse(u).hostname for u in self.endpoints}:
            raise ToolRefused("host is not a storefront this job contacted")

    def dns_lookup(self, host: str) -> str:
        self._check_host(host)
        try:
            found = sorted({str(a[4][0]) for a in socket.getaddrinfo(host, None)})
            return f"resolved to {', '.join(found)}"
        except socket.gaierror as exc:
            return f"DNS lookup failed: {exc}"

    def tcp_connect(self, host: str, port: str) -> str:
        self._check_host(host)
        allowed = {urlparse(u).port or (443 if u.startswith("https") else 80) for u in self.endpoints}
        if not port.isdigit() or int(port) not in allowed:
            raise ToolRefused("port is not one this job contacted")
        start = time.perf_counter()
        try:
            with socket.create_connection((host, int(port)), timeout=1):
                return f"connected in {(time.perf_counter() - start) * 1000:.0f} ms"
        except TimeoutError:
            return "no answer within 1 s (connection timeout)"
        except OSError as exc:
            return f"connection failed: {exc}"

    def http_probe(self, url: str) -> str:
        base = next((u for u in self.endpoints if url.rstrip("/") == u or url.startswith(u + "/")), None)
        if not base:
            raise ToolRefused("url is not a storefront this job contacted")
        market = next(m for m, u in reversed(list(self.markets.items())) if u == base)
        try:
            res = self.pipe.http.get(f"{base}/status/{self.job_id}/{market}", timeout=1)
            return f"HTTP {res.status_code} {res.text[:80]}"
        except httpx.ConnectTimeout:
            return "no answer within 1 s (connection timeout)"
        except httpx.HTTPError as exc:
            return f"{type(exc).__name__}: {exc}"

    def s3_head_object(self, key: str) -> str:
        if key not in (f"submissions/{self.job_id}/manuscript.epub", f"submissions/{self.job_id}/metadata.json",
                       f"converted/{self.job_id}.json"):  # fmt: skip
            raise ToolRefused("key does not belong to this job")
        try:
            size = self.pipe.aws.s3.head_object(Bucket=BUCKET, Key=key)["ContentLength"]
            return f"exists, {size} bytes"
        except ClientError as exc:
            return f"object not found ({exc.response['Error']['Code']})"

    def ddb_get_job(self, job_id: str) -> str:
        if job_id != self.job_id:
            raise ToolRefused("only this job may be read")
        job = self.pipe.jobs.get(job_id) or {}
        return f"status={job.get('status')} stage={job.get('stage')} attempts={job.get('attempts')}"

    def get_metrics(self, stage: str) -> str:
        if stage not in STAGES:
            raise ToolRefused("unknown stage")
        m = stage_summary(self.pipe.aws, stage)
        return f"invocations={m['invocations']} errors={m['errors']} error_rate={m['error_rate']}"
