"""`copilot` command line."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Iterator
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


def cmd_month_end(args: argparse.Namespace) -> int:
    from .aws import emulated_aws
    from .monthend.engine import GATES, Conflict, MonthEnd
    from .monthend.inputs import has_inputs, seed_inputs
    from .monthend.steps import render_manual

    if args.action == "runbook":
        Path("docs/month_end_manual.md").write_text(render_manual(), encoding="utf-8", newline="\n")
        return 0
    with emulated_aws() as aws:
        if not has_inputs(aws, args.period):
            seed_inputs(aws, args.period)
        engine = MonthEnd(aws)
        try:
            if args.action == "run" and args.dry_run:
                result: Any = engine.dry_run(args.period)
            elif args.action == "run":
                if args.approve_all_as:
                    for gate in sorted(GATES):
                        engine.approve(args.period, gate, args.approve_all_as)
                result = engine.run(args.period, fail_at=args.fail_at)
            elif args.action == "approve":
                engine.approve(args.period, args.gate, args.by)
                result = {"approved": args.gate, "by": args.by}
            elif args.action == "audit":
                result = engine.audit_log(args.period)
            else:
                result = engine.status(args.period)
        except (Conflict, RuntimeError, KeyError) as exc:
            print(f"month-end stopped: {exc}", file=sys.stderr)
            return 1
    if args.out:
        save(args.out, result)
    show(result)
    return 0


@contextlib.contextmanager
def open_job(job_id: str) -> Iterator[Any]:
    """Use the running platform when AWS_ENDPOINT_URL is set, else rebuild a labelled sandbox case."""
    from .evals.dataset import find_case, open_case
    from .pipeline import local_pipeline

    if Settings().aws_endpoint_url:
        with local_pipeline() as pipe:
            yield pipe
    else:
        with open_case(find_case(job_id)) as pipe:
            yield pipe


def cmd_cases(args: argparse.Namespace) -> int:
    from .evals.dataset import load_cases

    for case in load_cases("dev"):
        print(f"{case['job_id']}  {case['label']} ({case['variant']})")
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    from .copilot.agent import diagnose
    from .copilot.llm import LLM
    from .copilot.writing import author_reply, kb_article, resolve
    from .evals.dataset import case_submission, find_case

    llm = None if args.rules else LLM()
    try:
        with open_job(args.job_id) as pipe:
            result = diagnose(pipe, args.job_id, llm)
            if args.command == "diagnose":
                show(result.model_dump(exclude={"first_answer", "first_answer_grounded"}))
            elif args.command == "reply":
                message, path = author_reply(result, llm)
                show({**message, "written_by": path})
            else:
                note = resolve(pipe, case_submission({**find_case(args.job_id), "injection": None}))
                text, path = kb_article(result, note, llm)
                target = (
                    Path("kb/generated") / f"{args.job_id.lower()}-{result.root_cause_category.replace('_', '-')}.md"
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
                print(f"{target.as_posix()} ({path})")
    except KeyError:
        print(f"no job {args.job_id}; list the sandbox jobs with: copilot cases", file=sys.stderr)
        return 1
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from .evals.dataset import write_cases
    from .evals.run import evaluate, summarise

    if args.action == "dataset":
        write_cases()
    elif args.action == "run":
        print(evaluate(args.split, args.system, args.shard, args.shards))
    else:
        show(summarise(args.split, environment=args.environment))
    return 0


def cmd_slo(args: argparse.Namespace) -> int:
    """Without a running platform: ingest a sample first, so there is something to measure."""
    from .ingest import ingest
    from .pipeline import local_pipeline
    from .slo import create_alarms, evaluate

    with local_pipeline() as pipe:
        if not Settings().aws_endpoint_url:
            ingest(pipe, args.count, args.fault_rate, seed=21)
        create_alarms(pipe.aws)
        result = {"jobs": args.count, "fault_rate": args.fault_rate, "window_s": args.window, "slos": []}
        result["slos"] = evaluate(pipe.aws, args.window)
    if args.out:
        save(args.out, result)
    show(result)
    return 0


def cmd_game_day(args: argparse.Namespace) -> int:
    from .gameday import run_all

    result = run_all()
    if args.out:
        save(args.out, result)
    show(result)
    return 0 if all(r["detected"] for r in result["scenarios"]) else 1


def cmd_migrate(args: argparse.Namespace) -> int:
    from . import migrate
    from .aws import emulated_aws

    if args.action == "rehearse":
        result: Any = migrate.rehearse(args.count)
    else:
        if not Settings().aws_endpoint_url:
            print("set AWS_ENDPOINT_URL to a moto server, or use: copilot migrate rehearse", file=sys.stderr)
            return 1
        with emulated_aws() as aws:
            if args.action == "backfill":
                result = migrate.backfill(aws, args.dry_run)
            elif args.action == "verify":
                result = migrate.verify(aws)
            elif args.action == "cut-over":
                migrate.cut_over(aws)
                result = {"active": migrate.active_table(aws)}
            else:
                result = migrate.roll_back(aws)
    if args.out:
        save(args.out, result)
    show(result)
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    from .dashboard import write

    write(Path(args.out), args.version)
    print(f"{args.out}/index.html")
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

    p = sub.add_parser("month-end", help="royalty reconciliation workflow")
    p.add_argument("action", choices=["run", "approve", "status", "audit", "runbook"])
    p.add_argument("--period", default="2026-11")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--gate", default="")
    p.add_argument("--by", default="")
    p.add_argument("--approve-all-as", metavar="NAME", help="demo only: pre-approve every gate as NAME")
    p.add_argument("--fail-at", type=int, metavar="STEP", help="demo only: simulate a crash before STEP")
    p.add_argument("--out")
    p.set_defaults(func=cmd_month_end)

    p = sub.add_parser("cases", help="list the failed sandbox jobs")
    p.set_defaults(func=cmd_cases)
    for name, text in (
        ("diagnose", "find the root cause of a failed job"),
        ("kb", "resolve a sandbox incident and draft a knowledge-base article"),
        ("reply", "draft a message to the author"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("job_id")
        p.add_argument("--rules", action="store_true", help="use the rules, not the model")
        p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("slo", help="measure the service level objectives")
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--fault-rate", type=float, default=0.12)
    p.add_argument("--window", type=int, default=300)
    p.add_argument("--out")
    p.set_defaults(func=cmd_slo)
    p = sub.add_parser("game-day", help="inject faults and time the alerts")
    p.add_argument("--out")
    p.set_defaults(func=cmd_game_day)
    p = sub.add_parser("migrate", help="job schema migration v1 to v2")
    p.add_argument("action", choices=["rehearse", "backfill", "verify", "cut-over", "roll-back"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--count", type=int, default=500)
    p.add_argument("--out")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("dashboard", help="build the static dashboard")
    p.add_argument("--out", default="site")
    p.add_argument("--version", default="dev")
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("eval", help="evaluate the copilot on labelled failures")
    p.add_argument("action", choices=["dataset", "run", "summary"])
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--system", choices=["rules", "llm"], default="rules")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--environment", default="", help="where the model ran, saved with the summary")
    p.set_defaults(func=cmd_eval)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
