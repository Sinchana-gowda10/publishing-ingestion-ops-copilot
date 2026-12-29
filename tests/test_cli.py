import json
import shutil

import pytest

from inkwell import cli, dashboard, gameday
from inkwell.copilot.retrieval import ROOT
from inkwell.evals import run as eval_run
from inkwell.evals.dataset import build_cases, load_cases


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    for name in ("AWS_ENDPOINT_URL", "STOREFRONT_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path.as_posix()}/cli.db")
    monkeypatch.setenv("INKWELL_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens here
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(capsys, *args):
    code = cli.main(list(args))
    return code, capsys.readouterr().out


def test_ingest(capsys, sandbox):
    code, out = run(capsys, "ingest", "--count", "12", "--fault-rate", "0.5", "--out", "r.json")
    result = json.loads(out)
    assert code == 0 and result["failed"] == result["faults_injected"]
    assert json.loads((sandbox / "r.json").read_text()) == result
    assert len(json.loads((sandbox / "out" / "ingest_labels.json").read_text())) == result["failed"]


def test_month_end_flow(capsys):
    assert run(capsys, "month-end", "status")[0] == 1
    assert json.loads(run(capsys, "month-end", "run", "--dry-run")[1])["status"] == "DRY_RUN"
    assert json.loads(run(capsys, "month-end", "run")[1])["detail"] == "data_exceptions"
    assert run(capsys, "month-end", "approve", "--gate", "data_exceptions", "--by", "lead")[0] == 0
    assert run(capsys, "month-end", "approve", "--gate", "nope", "--by", "lead")[0] == 1
    assert run(capsys, "month-end", "run", "--approve-all-as", "lead", "--fail-at", "50")[0] == 1
    assert json.loads(run(capsys, "month-end", "run")[1])["status"] == "COMPLETE"
    assert len(json.loads(run(capsys, "month-end", "audit")[1])) > 56


def test_diagnose_reply_and_kb(capsys, sandbox):
    assert "INK-900001" in run(capsys, "cases")[1]
    code, out = run(capsys, "diagnose", "INK-900001")  # the model is unreachable, so the rules answer
    assert code == 0 and json.loads(out)["path"] == "rules_fallback"
    assert json.loads(run(capsys, "reply", "INK-900001", "--rules")[1])["written_by"] == "template"
    code, out = run(capsys, "kb", "INK-900001", "--rules")
    assert code == 0 and "PUBLISHED" in (sandbox / out.split()[0]).read_text(encoding="utf-8")
    assert run(capsys, "diagnose", "INK-404")[0] == 1


def test_migrate(capsys):
    result = json.loads(run(capsys, "migrate", "rehearse", "--count", "20")[1])
    assert result["verify"]["ok"] and result["verify_after_rollback"]["ok"]
    assert result["v2_items_after_dry_run"] == 0 and result["rollback"]["copied_back"] == 5
    assert run(capsys, "migrate", "verify")[0] == 1  # refuses without an explicit emulator


def test_slo_and_game_day(capsys, monkeypatch):
    slos = json.loads(run(capsys, "slo", "--count", "10", "--fault-rate", "0")[1])["slos"]
    assert {s["state"] for s in slos if s["name"] != "stage-latency-p95"} == {"OK"}
    monkeypatch.setattr(gameday, "WARMUP_JOBS", 6)
    monkeypatch.setattr(gameday, "SCENARIOS", gameday.SCENARIOS[:1])
    code, out = run(capsys, "game-day", "--out", "g.json")
    assert code == 0 and json.loads(out)["scenarios"][0]["detected"]


def test_eval_runner_marks_fallback_runs_as_incomplete(monkeypatch, tmp_path):
    dev = load_cases("dev")
    cases = [dev[0], dev[-1]]
    monkeypatch.setattr(eval_run, "load_cases", lambda split: cases)
    for system in ("rules", "llm"):
        for shard in (0, 1):
            eval_run.evaluate("dev", system, shard, 2, tmp_path)
    summary = eval_run.summarise("dev", tmp_path, "unit test")
    assert summary["rules"]["complete"] and summary["rules"]["accuracy"] == 1.0
    assert not summary["llm"]["complete"] and summary["llm"]["paths"] == {"rules_fallback": 2}
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == ["dev-llm.jsonl", "dev-rules.jsonl"]


def test_eval_commands(capsys, monkeypatch, sandbox):
    monkeypatch.setattr(eval_run, "RESULTS", sandbox)
    monkeypatch.setattr(eval_run.evaluate, "__defaults__", (0, 1, sandbox))
    monkeypatch.setattr(eval_run, "load_cases", lambda split: load_cases("dev")[:1])
    assert "dev-rules.jsonl" in run(capsys, "eval", "run")[1]


def test_committed_dataset_matches_the_recipe():
    assert load_cases() == build_cases()


def test_dashboard(capsys, sandbox):
    assert run(capsys, "dashboard", "--version", "v<1>")[0] == 0
    page = (sandbox / "site" / "index.html").read_text(encoding="utf-8")
    assert "v&lt;1&gt;" in page and "Everything here is simulated" in page and "<script" not in page


def test_dashboard_says_so_when_the_model_was_not_evaluated(tmp_path):
    shutil.copytree(ROOT / "reports", tmp_path / "reports")
    assert "has not been run" in dashboard.build(tmp_path)


def test_dashboard_escapes_model_output():
    row = {"label": "x", "injection_target": None, "diagnosis": {
        "job_id": "J", "root_cause_category": "x", "confidence": 1, "escalate": False,
        "explanation": "<script>alert(1)</script>", "evidence": [{"quote": "<b>"}], "tool_calls": []}}  # fmt: skip
    html = dashboard.example("n", row)
    assert "<script>" not in html and "&lt;b&gt;" in html
