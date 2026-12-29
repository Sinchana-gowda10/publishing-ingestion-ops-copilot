import random

import pytest

from inkwell.config import MARKETPLACES, STAGES
from inkwell.faults import FAULTS, NOISE, Fault, restore_config, run_with_fault
from inkwell.generator import make_isbn, make_submissions
from inkwell.ingest import ingest
from inkwell.isbn import check_digit, is_valid
from inkwell.metrics import stage_summary

# fault type -> text the *real* failure must leave behind (any of)
SIGNATURE = {
    "invalid_isbn_checksum": ["failed checksum"],
    "missing_required_metadata": ["required field(s) empty or absent"],
    "cover_too_small": ["cover is"],
    "corrupt_manuscript": ["cannot open manuscript container", "unsupported manuscript format"],
    "s3_object_missing": ["NoSuchKey"],
    "dynamodb_throttling": ["ProvisionedThroughputExceededException"],
    "dns_resolution_failure": ["getaddrinfo", "Name or service", "resolution", "No address"],
    "tcp_connection_timeout": ["no TCP connection after"],
    "storefront_http_5xx": ["HTTP 50"],
    "storefront_rate_limited": ["HTTP 429"],
    "tls_certificate_error": ["CERTIFICATE_VERIFY_FAILED"],
    "price_currency_mismatch": ["price list inconsistent"],
    "bad_config_deploy": ["TypeError", "KeyError", "minimum is"],
}


def test_isbn_check_digit():
    assert check_digit("978030640615") == "7"
    assert is_valid("978-0-306-40615-7")
    assert not is_valid("9780306406158")
    assert all(is_valid(make_isbn(random.Random(i))) for i in range(50))
    with pytest.raises(ValueError):
        check_digit("123")


def test_generator_is_deterministic_and_covers_marketplaces():
    a, b = make_submissions(500, seed=1), make_submissions(500, seed=1)
    assert [s["metadata"] for s in a] == [s["metadata"] for s in b]
    assert len({s["job_id"] for s in a}) == 500
    assert set(a[0]["metadata"]["prices"]) == set(MARKETPLACES)


def test_healthy_job_is_published_with_metrics(pipe, subs):
    pipe.submit(subs[0])
    job = pipe.run(subs[0]["job_id"])
    assert job["status"] == "PUBLISHED" and job["attempts"] == 1
    assert len(pipe.storefront.server.listings) == len(MARKETPLACES)
    for stage in STAGES:
        summary = stage_summary(pipe.aws, stage)
        assert summary["invocations"] == 1 and summary["errors"] == 0


@pytest.mark.parametrize("kind", sorted(FAULTS))
def test_every_fault_variant_fails_with_its_own_signature(pipe, kind):
    subs = make_submissions(len(FAULTS[kind]), seed=5)
    for i, variant in enumerate(FAULTS[kind]):
        job = run_with_fault(pipe, subs[i], Fault(kind, variant, NOISE[i % 4]), seed=i)
        restore_config(pipe)
        log = "\n".join(pipe.read_log(job["job_id"]))
        assert job["status"] == "FAILED"
        assert any(s in log.splitlines()[-1] for s in SIGNATURE[kind]), log
        assert kind not in log  # the label must not leak into the evidence


def test_expired_and_mismatched_certificates_are_distinguished(pipe, subs):
    seen = []
    for i, variant in enumerate(FAULTS["tls_certificate_error"]):
        job = run_with_fault(pipe, subs[i], Fault("tls_certificate_error", variant), seed=1)
        seen.append(job["error"]["message"])
    assert "self-signed" in seen[0] and "expired" in seen[1] and "mismatch" in seen[2]


def test_retry_succeeds_after_transient_fault(pipe, subs):
    job = run_with_fault(pipe, subs[0], Fault("dynamodb_throttling", "convert"))
    assert job["status"] == "FAILED"
    again = pipe.run(job["job_id"])
    assert again["status"] == "PUBLISHED" and again["attempts"] == 2 and "error" not in again
    assert any("attempt 2 started" in line for line in pipe.read_log(job["job_id"]))


def test_recovered_blip_does_not_fail_the_job(pipe, subs):
    pipe.submit(subs[0])
    pipe.storefront.set_fault(subs[0]["job_id"], "US", 503, times=1)
    job = pipe.run(subs[0]["job_id"])
    assert job["status"] == "PUBLISHED"
    assert any("WARN" in line and "503" in line for line in pipe.read_log(job["job_id"]))


def test_bulk_ingest_only_injected_jobs_fail(pipe):
    result = ingest(pipe, count=40, fault_rate=0.3, seed=2)
    assert result["failed"] == result["faults_injected"] == len(result["labels"]) > 0
    assert {j["job_id"] for j in pipe.jobs.list("FAILED")} == set(result["labels"])
