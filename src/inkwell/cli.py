"""`copilot` command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import Settings


def show(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def save(path: str, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")


def cmd_ingest(args: argparse.Namespace) -> int:
    from .ingest import ingest
    from .pipeline import local_pipeline

    with local_pipeline() as pipe:
        result = ingest(pipe, args.count, args.fault_rate, args.seed)
    labels = result.pop("labels")
    save(f"{Settings().output_dir}/ingest_labels.json", labels)
    if args.out:
        save(args.out, result)
    show(result)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="copilot", description="Inkwell Press operations copilot")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("ingest", help="ingest synthetic submissions with injected faults")
    p.add_argument("--count", type=int, default=500)
    p.add_argument("--fault-rate", type=float, default=0.12)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out")
    p.set_defaults(func=cmd_ingest)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
