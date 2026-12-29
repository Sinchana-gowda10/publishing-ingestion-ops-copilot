"""Versioned pipeline configuration. A bad deploy here is one of the injected faults."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError

from .aws import Aws

DEFAULT_CONFIG: dict[str, Any] = {
    "validate_metadata": {
        "required": ["title", "author", "isbn", "language", "categories", "prices"],
        "max_price_deviation": 0.35,
    },
    "convert": {"max_manuscript_kb": 5120, "output_formats": ["reflow", "print"]},
    "quality_check": {"min_cover": [1000, 1600], "min_words": 40},
    "publish": {"connect_timeout_s": 0.4, "read_timeout_s": 5.0, "attempts": 3},
}


def has_config(aws: Aws) -> bool:
    try:
        aws.get_json("config/active.json")
        return True
    except ClientError:
        return False


def deploy_config(aws: Aws, cfg: dict[str, Any], version: int, age_minutes: int = 0) -> None:
    deployed = datetime.now(UTC) - timedelta(minutes=age_minutes)
    aws.put_json(f"config/v{version}.json", cfg)
    aws.put_json("config/active.json", {"version": version, "deployed_at": deployed.isoformat()})


def load_config(aws: Aws) -> tuple[dict[str, Any], int, int]:
    """Return (config, version, minutes since deploy)."""
    active = aws.get_json("config/active.json")
    age = datetime.now(UTC) - datetime.fromisoformat(active["deployed_at"])
    return aws.get_json(f"config/v{active['version']}.json"), active["version"], int(age.total_seconds() // 60)


def broken_config(variant: str) -> dict[str, Any]:
    """Configs that parse but break exactly one stage."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if variant == "convert_formats_null":
        cfg["convert"]["output_formats"] = None
    elif variant == "convert_limit_string":
        cfg["convert"]["max_manuscript_kb"] = "5 MB"
    elif variant == "quality_key_removed":
        del cfg["quality_check"]["min_cover"]
    elif variant == "cover_units_wrong":
        cfg["quality_check"]["min_cover"] = [100000, 160000]
    elif variant == "word_floor_typo":
        cfg["quality_check"]["min_words"] = 4000000
    elif variant == "validate_key_removed":
        del cfg["validate_metadata"]["max_price_deviation"]
    else:
        raise ValueError(f"unknown config variant: {variant}")
    return cfg
