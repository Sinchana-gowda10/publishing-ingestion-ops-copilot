import pytest

from inkwell.config import JOBS_V1, JOBS_V2
from inkwell.gameday import run_scenario
from inkwell.jobs import JobStore, active_table, to_v1, to_v2
from inkwell.migrate import _scan, backfill, cut_over, roll_back, seed_v1, verify
from inkwell.slo import SLOS, create_alarms, evaluate


def test_slos_are_ok_on_healthy_traffic_and_unknown_without_data(pipe, subs):
    create_alarms(pipe.aws)
    assert {r["state"] for r in evaluate(pipe.aws)} == {"INSUFFICIENT_DATA"}
    for sub in subs[:6]:
        pipe.run(pipe.submit(sub))
    result = {r["name"]: r for r in evaluate(pipe.aws)}
    assert result["ingestion-success"]["value"] == 1.0
    assert all(result[n]["state"] == "OK" for n in ("ingestion-success", "publish-errors", "processing-errors"))
    alarms = pipe.aws.cw.describe_alarms()["MetricAlarms"]
    assert {a["AlarmName"] for a in alarms} == {s.name for s in SLOS}


@pytest.mark.parametrize(
    ("kind", "variant", "alarm"),
    [
        ("bad_config_deploy", "quality_key_removed", "processing-errors"),
        ("storefront_http_5xx", "503", "publish-errors"),
        ("dynamodb_throttling", "validate_metadata", "intake-errors"),
    ],
)
def test_game_day_detects_and_recovers(pipe, monkeypatch, kind, variant, alarm):
    monkeypatch.setattr("inkwell.gameday.WARMUP_JOBS", 6)
    result = run_scenario(pipe, kind, variant, alarm)
    assert result["detected"] and result["time_to_detect_s"] > 0
    assert result["recovered_on_retry"] == result["jobs_failed"] > 0
    assert result["diagnosis"] == kind


def test_game_day_refuses_unknown_variant(pipe):
    with pytest.raises(ValueError):
        run_scenario(pipe, "bad_config_deploy", "nope", "x")


def test_schema_round_trip():
    old = {"job_id": "OLD-1", "state": "FAILED:publish", "tries": "2", "title": "T", "cfg": "41",
           "ts": "1767225600", "err": "StorefrontError|HTTP 503 | body=busy"}  # fmt: skip
    new = to_v2(old)
    assert new["error"] == {"type": "StorefrontError", "message": "HTTP 503 | body=busy"}
    assert new["status"] == "FAILED" and new["stage"] == "publish" and new["attempts"] == 2
    assert to_v1(new) == old


def test_migration_dry_run_backfill_cutover_and_rollback(pipe, subs):
    aws, store = pipe.aws, JobStore(pipe.aws)
    seed_v1(aws, 60)
    assert active_table(aws) == JOBS_V1 and len(store.list()) == 60
    assert backfill(aws, dry_run=True)["to_write"] == 60 and _scan(aws, JOBS_V2) == {}
    with pytest.raises(RuntimeError, match="cut-over refused"):
        cut_over(aws)
    assert backfill(aws)["written"] == 60
    assert backfill(aws) == {"dry_run": False, "v1_items": 60, "written": 0, "skipped_existing": 60, "unreadable": []}
    assert verify(aws)["ok"]
    cut_over(aws)
    pipe.run(pipe.submit(subs[0]))
    assert len(store.list()) == 61 and store.list("PUBLISHED")
    assert roll_back(aws) == {"copied_back": 1}
    assert active_table(aws) == JOBS_V1 and store.get(subs[0]["job_id"])["status"] == "PUBLISHED"


def test_verification_catches_missing_and_changed_items(pipe):
    seed_v1(pipe.aws, 10)
    backfill(pipe.aws)
    table = pipe.aws.ddb.Table(JOBS_V2)
    table.delete_item(Key={"job_id": "OLD-000001"})
    item = table.get_item(Key={"job_id": "OLD-000002"})["Item"]
    table.put_item(Item={**item, "attempts": 9})
    result = verify(pipe.aws)
    assert (result["missing"], result["different"], result["ok"]) == (1, 1, False)


def test_unreadable_legacy_item_is_reported_not_fatal(pipe):
    seed_v1(pipe.aws, 3)
    pipe.aws.ddb.Table(JOBS_V1).put_item(Item={"job_id": "OLD-BAD", "state": "FAILED:publish"})
    result = backfill(pipe.aws)
    assert result["written"] == 3 and result["unreadable"][0].startswith("OLD-BAD")


def test_pipeline_works_on_the_legacy_table(pipe, subs):
    seed_v1(pipe.aws, 2)
    assert pipe.run(pipe.submit(subs[1]))["status"] == "PUBLISHED"
    assert len(JobStore(pipe.aws).list("PUBLISHED")) >= 1
