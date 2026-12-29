"""Runs the steps: checkpoints, approval gates, dry run, audit log and idempotent re-runs."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from ..aws import Aws
from ..config import BUCKET, Settings
from .steps import STEPS, Ctx, summary

meta = sa.MetaData()
runs = sa.Table(
    "month_end_runs", meta,
    sa.Column("period", sa.String(7), primary_key=True),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("inputs_hash", sa.String(64), nullable=False),
    sa.Column("lock_token", sa.String(36)),
    sa.Column("locked_at", sa.String(40)),
    sa.Column("detail", sa.Text, default=""),
)  # fmt: skip
checkpoints = sa.Table(
    "month_end_checkpoints", meta,
    sa.Column("period", sa.String(7), primary_key=True),
    sa.Column("step", sa.Integer, primary_key=True),
    sa.Column("result", sa.Text),
    sa.Column("duration_ms", sa.Float),
    sa.Column("at", sa.String(40)),
)  # fmt: skip
workspace = sa.Table(
    "month_end_workspace", meta,
    sa.Column("period", sa.String(7), primary_key=True),
    sa.Column("key", sa.String(60), primary_key=True),
    sa.Column("value", sa.Text),
)  # fmt: skip
approvals = sa.Table(
    "month_end_approvals", meta,
    sa.Column("period", sa.String(7), primary_key=True),
    sa.Column("gate", sa.String(40), primary_key=True),
    sa.Column("approver", sa.String(80)),
    sa.Column("at", sa.String(40)),
)  # fmt: skip
audit = sa.Table(
    "month_end_audit", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("period", sa.String(7), index=True),
    sa.Column("at", sa.String(40)),
    sa.Column("actor", sa.String(80)),
    sa.Column("action", sa.String(40)),
    sa.Column("detail", sa.Text),
)  # fmt: skip
payments = sa.Table(
    "royalty_payments", meta,
    sa.Column("reference", sa.String(120), primary_key=True),
    sa.Column("period", sa.String(7)),
    sa.Column("author", sa.String(120)),
    sa.Column("usd", sa.Numeric(12, 2)),
)  # fmt: skip

STALE_LOCK = timedelta(minutes=10)
GATES = {s.gate for s in STEPS if s.gate}


class Conflict(Exception):
    """The request does not fit the state of the run."""


class Workspace(dict):
    """Values are normalised through JSON on write, so a resumed run sees exactly what a fresh one does."""

    def __init__(self, values: dict[str, Any] | None = None) -> None:
        super().__init__(values or {})
        self.changed: set[str] = set()

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, json.loads(json.dumps(value, default=str)))
        self.changed.add(key)


def now() -> str:
    return datetime.now(UTC).isoformat()


class MonthEnd:
    def __init__(self, aws: Aws, settings: Settings | None = None) -> None:
        self.aws = aws
        self.settings = settings or Settings()
        url = self.settings.database_url
        if url.startswith("sqlite:///"):
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        self.db = sa.create_engine(url)
        meta.create_all(self.db)

    def output_dir(self, period: str) -> Path:
        return Path(self.settings.output_dir) / "month_end" / period

    def inputs_hash(self, period: str) -> str:
        listed = self.aws.s3.list_objects_v2(Bucket=BUCKET, Prefix=f"month-end/{period}/")
        parts = [f"{o['Key']}={o['ETag']}" for o in listed.get("Contents", [])]
        if not parts:
            raise Conflict(f"no input files for {period}")
        return hashlib.sha256("\n".join(sorted(parts)).encode()).hexdigest()

    def _audit(self, conn: sa.Connection, period: str, actor: str, action: str, detail: str) -> None:
        conn.execute(audit.insert().values(period=period, at=now(), actor=actor, action=action, detail=detail))

    # -- public operations --------------------------------------------------
    def approve(self, period: str, gate: str, approver: str) -> None:
        if gate not in GATES:
            raise Conflict(f"unknown gate {gate!r}, expected one of {sorted(GATES)}")
        if not approver.strip():
            raise Conflict("an approver name is required")
        with self.db.begin() as conn:
            key = (approvals.c.period == period) & (approvals.c.gate == gate)
            if conn.execute(sa.select(approvals).where(key)).first():
                return
            conn.execute(approvals.insert().values(period=period, gate=gate, approver=approver, at=now()))
            self._audit(conn, period, approver, "approved", gate)

    def dry_run(self, period: str) -> dict[str, Any]:
        """Run every step in memory. Writes nothing: no database rows, no files."""
        self.inputs_hash(period)
        ctx = Ctx(self.aws, period, Workspace())
        start, results = time.perf_counter(), []
        for s in STEPS:
            text = s.run(ctx) if s.run else "stays manual"
            results.append({"step": s.number, "title": s.title, "mode": s.mode, "result": text})
        return {
            "period": period, "status": "DRY_RUN", "runtime_s": round(time.perf_counter() - start, 2),
            "would_write": sorted(ctx.files), "would_ask_approval": [s.gate for s in STEPS if s.gate],
            "steps": results,
        }  # fmt: skip

    def _acquire(self, period: str, actor: str) -> str | None:
        """Take the run lock. Returns the token, or None when the period is already complete."""
        inputs, token = self.inputs_hash(period), str(uuid.uuid4())
        with self.db.begin() as conn:
            row = conn.execute(sa.select(runs).where(runs.c.period == period)).mappings().first()
            if not row:
                conn.execute(
                    runs.insert().values(
                        period=period,
                        status="RUNNING",
                        inputs_hash=inputs,
                        lock_token=token,
                        locked_at=now(),
                        detail="",
                    )
                )
                self._audit(conn, period, actor, "started", f"inputs {inputs[:12]}")
                return token
            if row["inputs_hash"] != inputs:
                raise Conflict("input files changed since this period was started; book the change as a correction")
            if row["status"] == "COMPLETE":
                self._audit(conn, period, actor, "rerun_ignored", "already complete")
                return None
            if row["lock_token"] and datetime.now(UTC) - datetime.fromisoformat(row["locked_at"]) < STALE_LOCK:
                raise Conflict("another run is in progress")
            taken = conn.execute(
                runs.update()
                .where(runs.c.period == period, runs.c.lock_token.is_not_distinct_from(row["lock_token"]))
                .values(lock_token=token, locked_at=now(), status="RUNNING")
            )
            if taken.rowcount != 1:
                raise Conflict("another run is in progress")
            self._audit(conn, period, actor, "resumed", f"was {row['status']}")
            return token

    def _release(self, period: str, status: str, detail: str = "") -> None:
        with self.db.begin() as conn:
            conn.execute(
                runs.update()
                .where(runs.c.period == period)
                .values(status=status, lock_token=None, locked_at=None, detail=detail)
            )

    def _write_files(self, period: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            target = self.output_dir(period) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            partial.write_text(text, encoding="utf-8", newline="\n")
            partial.replace(target)

    def run(self, period: str, actor: str = "cli", fail_at: int | None = None) -> dict[str, Any]:
        """Run or resume. `fail_at` simulates a crash before that step (used by tests and the demo)."""
        if self._acquire(period, actor) is None:
            return self.status(period)
        with self.db.begin() as conn:
            done = {r.step for r in conn.execute(sa.select(checkpoints.c.step).where(checkpoints.c.period == period))}
            saved = conn.execute(sa.select(workspace).where(workspace.c.period == period)).mappings()
            data = Workspace({r["key"]: json.loads(r["value"]) for r in saved})
            approved = {r.gate for r in conn.execute(sa.select(approvals.c.gate).where(approvals.c.period == period))}
        for s in STEPS:
            if s.number in done or not s.run:
                continue
            if s.gate and s.gate not in approved:
                self._release(period, "AWAITING_APPROVAL", s.gate)
                return self.status(period)
            ctx = Ctx(self.aws, period, data)
            data.changed = set()
            start = time.perf_counter()
            try:
                if s.number == fail_at:
                    raise RuntimeError(f"simulated crash before step {fail_at}")
                result = s.run(ctx)
                self._write_files(period, ctx.files)
                self._checkpoint(period, actor, s.number, s.title, result, data, time.perf_counter() - start)
            except Exception as exc:
                with self.db.begin() as conn:
                    self._audit(conn, period, actor, "failed", f"step {s.number} {s.title}: {exc}")
                self._release(period, "FAILED", f"step {s.number}: {exc}")
                raise
        self._release(period, "COMPLETE")
        return self.status(period)

    def _checkpoint(
        self, period: str, actor: str, number: int, title: str, result: str, data: Workspace, seconds: float
    ) -> None:
        """Step result, workspace changes and audit line commit together or not at all."""
        with self.db.begin() as conn:
            for key in data.changed:
                conn.execute(workspace.delete().where(workspace.c.period == period, workspace.c.key == key))
                conn.execute(workspace.insert().values(period=period, key=key, value=json.dumps(data[key])))
            if title == "Post ledger entries":
                conn.execute(payments.delete().where(payments.c.period == period))
                rows = [{**p, "period": period, "usd": sa.cast(p["usd"], sa.Numeric(12, 2))} for p in data["payments"]]
                for row in rows:
                    conn.execute(payments.insert().values(**row))
            conn.execute(
                checkpoints.insert().values(
                    period=period, step=number, result=result, duration_ms=round(seconds * 1000, 2), at=now()
                )
            )
            self._audit(conn, period, actor, "step_done", f"{number} {title}: {result}")

    def status(self, period: str) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute(sa.select(runs).where(runs.c.period == period)).mappings().first()
            if not row:
                raise KeyError(period)
            query = sa.select(checkpoints).where(checkpoints.c.period == period).order_by(checkpoints.c.step)
            steps = conn.execute(query).mappings().all()
            paid = conn.execute(
                sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(payments.c.usd), 0)).where(
                    payments.c.period == period
                )
            ).one()
        return {
            "period": period, "status": row["status"], "detail": row["detail"],
            "steps_done": len(steps), "steps_total": len(STEPS),
            "machine_runtime_s": round(sum(s["duration_ms"] for s in steps) / 1000, 2),
            "payments": paid[0], "payments_usd": str(paid[1]),
            "left_for_a_person": [s.title for s in STEPS if s.mode == "manual"],
            **summary(),
        }  # fmt: skip

    def audit_log(self, period: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(sa.select(audit).where(audit.c.period == period).order_by(audit.c.id)).mappings()
            return [dict(r) for r in rows]
