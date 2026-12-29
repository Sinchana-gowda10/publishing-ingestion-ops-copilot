"""Settings, all read from the environment so nothing sensitive lives in code."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

REGION = "us-east-1"
BUCKET = "inkwell-manuscripts"
CONTROL_TABLE = "inkwell-control"
JOBS_V1 = "inkwell-jobs-v1"
JOBS_V2 = "inkwell-jobs-v2"
METRIC_NAMESPACE = "Inkwell/Ingestion"

STAGES = ("upload", "validate_metadata", "convert", "quality_check", "publish")

# marketplace -> (currency, reference rate: 1 USD = x units). Fictional, fixed rates.
MARKETPLACES: dict[str, tuple[str, float]] = {
    "US": ("USD", 1.0),
    "UK": ("GBP", 0.79),
    "DE": ("EUR", 0.92),
    "IN": ("INR", 84.0),
    "JP": ("JPY", 150.0),
}


def _env(name: str, default: str) -> str:
    return os.environ.get(name) or default


@dataclass(frozen=True)
class Settings:
    aws_endpoint_url: str = field(default_factory=lambda: _env("AWS_ENDPOINT_URL", ""))
    storefront_url: str = field(default_factory=lambda: _env("STOREFRONT_URL", ""))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///var/inkwell.db"))
    output_dir: str = field(default_factory=lambda: _env("INKWELL_OUTPUT_DIR", "var"))
    api_key: str = field(default_factory=lambda: _env("INKWELL_API_KEY", ""))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "http://127.0.0.1:11434/v1"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "inkwell-diagnoser"))
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "600")))
