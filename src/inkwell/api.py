"""HTTP API: submissions, job status, logs, retries and health."""

from __future__ import annotations

import contextlib
import random
import secrets
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .config import STAGES, Settings
from .generator import make_epub
from .metrics import stage_summary
from .pipeline import Pipeline, local_pipeline


class Price(BaseModel):
    amount: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)


class Cover(BaseModel):
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class Submission(BaseModel):
    title: str = ""
    author: str = ""
    isbn: str = ""
    language: str = ""
    categories: list[str] = []
    description: str = ""
    prices: dict[str, Price] = {}
    cover: Cover
    text: str = Field(default="", max_length=200_000)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.settings = Settings()
    with local_pipeline(app.state.settings) as pipe:
        app.state.pipe = pipe
        yield


app = FastAPI(title="Inkwell Press ingestion (synthetic data, emulated AWS)", lifespan=lifespan)


def get_pipe(request: Request) -> Pipeline:
    return request.app.state.pipe


def require_key(request: Request, x_api_key: Annotated[str, Header()] = "") -> Iterator[None]:
    """State-changing routes need the key when INKWELL_API_KEY is set."""
    expected = request.app.state.settings.api_key
    if expected and not secrets.compare_digest(expected.encode(), x_api_key.encode()):
        raise HTTPException(401, "missing or wrong X-API-Key")
    yield


Pipe = Annotated[Pipeline, Depends(get_pipe)]
Guard = Depends(require_key)


def get_job_or_404(pipe: Pipeline, job_id: str) -> dict[str, Any]:
    job = pipe.jobs.get(job_id)
    if not job:
        raise HTTPException(404, f"no job {job_id}")
    return job


@app.get("/health")
def health(pipe: Pipe) -> dict[str, Any]:
    try:
        pipe.jobs.get("healthcheck")
    except (ClientError, BotoCoreError) as exc:
        raise HTTPException(503, f"job store unavailable: {type(exc).__name__}") from exc
    return {"status": "ok", "job_store": "ok", "aws": "emulated"}


@app.post("/submissions", status_code=201, dependencies=[Guard])
def submit(body: Submission, pipe: Pipe) -> dict[str, Any]:
    meta = body.model_dump(exclude={"text"})
    job_id = f"INK-{random.SystemRandom().randrange(10**8, 10**9)}"
    pipe.submit({"job_id": job_id, "metadata": meta, "manuscript": make_epub(body.title, [body.text])})
    return pipe.run(job_id)


@app.get("/jobs")
def list_jobs(pipe: Pipe, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    return pipe.jobs.list(status)[: max(1, min(limit, 500))]


@app.get("/jobs/{job_id}")
def job_status(job_id: str, pipe: Pipe) -> dict[str, Any]:
    return get_job_or_404(pipe, job_id)


@app.get("/jobs/{job_id}/logs")
def job_logs(job_id: str, pipe: Pipe) -> list[str]:
    get_job_or_404(pipe, job_id)
    return pipe.read_log(job_id)


@app.post("/jobs/{job_id}/retry", dependencies=[Guard])
def retry(job_id: str, pipe: Pipe) -> dict[str, Any]:
    if get_job_or_404(pipe, job_id)["status"] != "FAILED":
        raise HTTPException(409, "only failed jobs can be retried")
    return pipe.run(job_id)


@app.get("/metrics/stages")
def stage_metrics(pipe: Pipe, window_s: int = 300) -> list[dict[str, Any]]:
    return [stage_summary(pipe.aws, s, max(60, min(window_s, 86400))) for s in STAGES]
