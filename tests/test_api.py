import pytest
from fastapi.testclient import TestClient

from inkwell.api import app
from inkwell.faults import Fault, run_with_fault
from inkwell.generator import make_submissions


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    monkeypatch.setenv("INKWELL_OUTPUT_DIR", str(tmp_path / "out"))
    with TestClient(app) as c:
        yield c


def body(**over):
    meta = make_submissions(1, seed=9)[0]["metadata"]
    meta.pop("author_email")
    return {**meta, "text": "word " * 80, **over}


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_submit_and_read_back(client):
    res = client.post("/submissions", json=body())
    assert res.status_code == 201 and res.json()["status"] == "PUBLISHED"
    job = res.json()["job_id"]
    assert client.get(f"/jobs/{job}").json()["status"] == "PUBLISHED"
    assert client.get(f"/jobs/{job}/logs").json()
    assert client.post(f"/jobs/{job}/retry").status_code == 409
    assert client.get("/jobs/NOPE").status_code == 404
    assert client.get("/metrics/stages").json()[0]["invocations"] == 1


def test_failed_job_can_be_listed_and_retried(client):
    sub = make_submissions(1, seed=4)[0]
    run_with_fault(app.state.pipe, sub, Fault("storefront_http_5xx", "503"))
    assert [j["job_id"] for j in client.get("/jobs?status=FAILED").json()] == [sub["job_id"]]
    assert client.post(f"/jobs/{sub['job_id']}/retry").json()["status"] == "PUBLISHED"


def test_invalid_metadata_is_accepted_then_failed_by_the_pipeline(client):
    res = client.post("/submissions", json=body(isbn="9780306406158"))
    assert res.json()["status"] == "FAILED" and "checksum" in res.json()["error"]["message"]


def test_api_key_guards_writes(client):
    app.state.settings = type(app.state.settings)(api_key="k")
    assert client.post("/submissions", json=body()).status_code == 401
    assert client.post("/submissions", json=body(), headers={"X-API-Key": "k"}).status_code == 201
    assert client.get("/jobs").status_code == 200


def test_month_end_over_http(client):
    assert client.get("/month-end/2026-11").status_code == 404
    assert client.post("/month-end/2026-13/run").status_code == 422
    assert client.post("/month-end/2026-11/run?dry_run=true").json()["status"] == "DRY_RUN"
    waiting = client.post("/month-end/2026-11/run").json()
    assert waiting["status"] == "AWAITING_APPROVAL"
    url = f"/month-end/2026-11/approvals/{waiting['detail']}"
    assert client.post(url, json={"approver": "lead"}).status_code == 200
    assert client.post("/month-end/2026-11/approvals/nope", json={"approver": "lead"}).status_code == 409
    assert client.post("/month-end/2026-11/run").json()["steps_done"] > waiting["steps_done"]
    assert any(a["actor"] == "lead" for a in client.get("/month-end/2026-11/audit").json())
