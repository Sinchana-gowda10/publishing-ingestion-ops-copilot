"""Run the evaluation and save every raw answer."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import Settings
from ..copilot.agent import diagnose
from ..copilot.context import gather
from ..copilot.llm import LLM
from ..copilot.retrieval import ROOT
from .dataset import load_cases, open_case
from .scoring import make_row, score

RESULTS = ROOT / "eval" / "results"


def run_cases(cases: list[dict[str, Any]], llm: LLM | None) -> list[dict[str, Any]]:
    rows = []
    for n, case in enumerate(cases, 1):
        with open_case(case) as pipe:
            result = diagnose(pipe, case["job_id"], llm)
            facts = gather(pipe, case["job_id"], budget=10**6)
            facts.tool_lines = [c["result"] for c in result.tool_calls]
            grounded = [facts.grounded(e.quote) for e in result.evidence]
        rows.append(make_row(case, result.model_dump(), grounded))
        mark = "ok   " if result.root_cause_category == case["label"] else "WRONG"
        print(f"{n}/{len(cases)} {case['job_id']} {mark} {case['label']} -> {result.root_cause_category} "
              f"[{result.path}] {result.latency_s}s", file=sys.stderr, flush=True)  # fmt: skip
    return rows


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def read_rows(paths: list[Path]) -> list[dict[str, Any]]:
    rows = [json.loads(line) for p in paths for line in p.read_text(encoding="utf-8").splitlines() if line]
    return sorted(rows, key=lambda r: r["job_id"])


def evaluate(split: str, system: str, shard: int = 0, shards: int = 1, out: Path = RESULTS) -> Path:
    cases = load_cases(split)[shard::shards]
    rows = run_cases(cases, LLM(Settings()) if system == "llm" else None)
    suffix = f"-{shard}" if shards > 1 else ""
    target = out / f"{split}-{system}{suffix}.jsonl"
    write_rows(target, rows)
    return target


def summarise(split: str, folder: Path = RESULTS, environment: str = "") -> dict[str, Any]:
    """Merge shards and compare both systems. A model run with fallbacks is reported as incomplete."""
    summary: dict[str, Any] = {"split": split, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    expected = {c["job_id"] for c in load_cases(split)}
    for system in ("rules", "llm"):
        shards = sorted(folder.glob(f"{split}-{system}-*.jsonl"))
        merged = folder / f"{split}-{system}.jsonl"
        if shards:
            write_rows(merged, read_rows(shards))
            for shard in shards:
                shard.unlink()
        if not merged.exists():
            summary[system] = None
            continue
        rows = read_rows([merged])
        summary[system] = score(rows)
        ran = {r["job_id"] for r in rows if r["diagnosis"]["path"] != "rules_fallback"}
        summary[system]["complete"] = ran == expected
        if system == "llm":
            summary["model"] = Settings().llm_model if not rows else rows[0]["diagnosis"]["model"]
            summary["prompt_version"] = rows[0]["diagnosis"]["prompt_version"]
            summary["environment"] = environment
    target = folder / f"{split}-summary.json"
    target.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")
    return summary
