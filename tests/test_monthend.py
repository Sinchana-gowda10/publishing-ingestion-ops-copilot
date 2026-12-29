from decimal import Decimal

import pytest

from inkwell.config import Settings
from inkwell.monthend.engine import GATES, Conflict, MonthEnd
from inkwell.monthend.inputs import from_csv, seed_inputs
from inkwell.monthend.steps import STEPS, StepFailed, band_rate, render_manual, summary

PERIOD = "2026-11"


@pytest.fixture
def engine(pipe):
    seed_inputs(pipe.aws, PERIOD)
    return MonthEnd(pipe.aws, Settings())


def approve_all(engine):
    for gate in GATES:
        engine.approve(PERIOD, gate, "tester")


def outputs(engine):
    root = engine.output_dir(PERIOD)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_every_step_is_accounted_for():
    s = summary()
    assert s["manual_steps_written"] == len(STEPS) == 58
    assert s["fully_automated"] + s["approval_gates"] + s["still_manual"] == 58
    assert all(st.run for st in STEPS if st.mode != "manual")
    assert [st.number for st in STEPS] == list(range(1, 59))


def test_committed_runbook_matches_the_steps():
    with open("docs/month_end_manual.md", encoding="utf-8") as f:
        assert f.read() == render_manual()


def test_dry_run_writes_nothing(engine):
    result = engine.dry_run(PERIOD)
    assert result["status"] == "DRY_RUN" and len(result["steps"]) == 58
    assert "reconciliation.html" in result["would_write"]
    assert not engine.output_dir(PERIOD).exists()
    assert engine.audit_log(PERIOD) == []
    with pytest.raises(KeyError):
        engine.status(PERIOD)


def test_run_stops_at_each_gate_until_approved(engine):
    order = [s.gate for s in STEPS if s.gate]
    for gate in order:
        status = engine.run(PERIOD)
        assert (status["status"], status["detail"]) == ("AWAITING_APPROVAL", gate)
        engine.approve(PERIOD, gate, "finance lead")
    assert engine.run(PERIOD)["status"] == "COMPLETE"
    approved = [a["detail"] for a in engine.audit_log(PERIOD) if a["action"] == "approved"]
    assert approved == order


def test_crash_resumes_from_checkpoint_with_identical_output(engine, tmp_path):
    approve_all(engine)
    with pytest.raises(RuntimeError, match="simulated crash"):
        engine.run(PERIOD, fail_at=40)
    assert engine.status(PERIOD)["status"] == "FAILED" and engine.status(PERIOD)["steps_done"] == 39
    done = engine.run(PERIOD)
    assert done["status"] == "COMPLETE"
    steps_done = [a for a in engine.audit_log(PERIOD) if a["action"] == "step_done"]
    assert len(steps_done) == done["steps_done"] == 56  # nothing ran twice

    fresh = MonthEnd(
        engine.aws, Settings(database_url=f"sqlite:///{tmp_path.as_posix()}/b.db", output_dir=str(tmp_path / "b"))
    )
    approve_all(fresh)
    fresh.run(PERIOD)
    assert outputs(fresh) == outputs(engine)


def test_rerun_after_completion_changes_nothing(engine):
    approve_all(engine)
    first, files = engine.run(PERIOD), outputs(engine)
    assert engine.run(PERIOD) == first and outputs(engine) == files
    assert engine.audit_log(PERIOD)[-1]["action"] == "rerun_ignored"


def test_changed_inputs_are_refused(engine):
    approve_all(engine)
    engine.run(PERIOD)
    seed_inputs(engine.aws, PERIOD, seed=99)
    with pytest.raises(Conflict, match="input files changed"):
        engine.run(PERIOD)


def test_second_concurrent_run_is_refused(engine):
    engine._acquire(PERIOD, "someone")
    with pytest.raises(Conflict, match="in progress"):
        engine.run(PERIOD)


def test_failed_control_check_stops_the_run(engine):
    engine.aws.put_json(f"month-end/{PERIOD}/previous_period.json", {"status": "open"})
    with pytest.raises(StepFailed, match="previous period is open"):
        engine.run(PERIOD)
    assert engine.status(PERIOD)["steps_done"] == 1


def test_money_adds_up_and_known_problems_are_found(engine):
    approve_all(engine)
    status = engine.run(PERIOD)
    files = outputs(engine)
    paid = sum(Decimal(r["usd"]) for r in from_csv(files["payments.csv"]))
    assert paid == Decimal(status["payments_usd"]) > 0
    rows = {r["marketplace"]: r for r in from_csv(files["reconciliation.csv"])}
    assert [m for m, r in rows.items() if r["within_tolerance"] == "False"] == ["DE"]
    log = {a["detail"].split(" ", 1)[0]: a["detail"] for a in engine.audit_log(PERIOD) if a["action"] == "step_done"}
    assert "20 duplicate rows removed" in log["18"]
    assert "5 rows set aside" in log["20"] and "5 rows set aside" in log["21"]


def test_price_bands():
    assert [band_rate(Decimal(p))[0] for p in ("2.99", "3", "12", "12.01")] == [
        "low",
        "standard",
        "standard",
        "premium",
    ]


def test_unknown_gate_and_blank_approver_are_refused(engine):
    with pytest.raises(Conflict):
        engine.approve(PERIOD, "nope", "x")
    with pytest.raises(Conflict):
        engine.approve(PERIOD, "fx_rates", " ")
