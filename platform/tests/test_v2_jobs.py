"""Tests for tool registration and the persistent job state machine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base, Job
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "jobs.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as session:
        seed_golden_cases(session)
    engine.dispose()
    app = create_v2_app(
        database_url=f"sqlite:///{db_path.as_posix()}",
        auto_create=False,
        data_dir=tmp_path / "data",
    )
    return TestClient(app)


def _tool(client):
    response = client.post(
        "/v1/tools",
        json={
            "name": "API Test CAD",
            "version": "1.0",
            "environment": "Windows test node",
            "license": "test",
            "capabilities": ["dwg-to-pdf"],
            "input_schema": "drawing-revision-v1",
            "output_schema": "pdf-release-artifact-v1",
            "error_codes": ["TOOL_UNAVAILABLE", "RENDER_FAILED"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _job(client, tool_id, key):
    return client.post(
        "/v1/jobs",
        json={
            "project_id": "PRJ-SQ01",
            "type": "cad_pdf",
            "tool_id": tool_id,
            "parameters": {"drawing_revision_id": "REV-TEST-D-001-A"},
            "idempotency_key": key,
        },
    )


def test_job_lifecycle_and_idempotency(tmp_path):
    client = _client(tmp_path)
    tool_id = _tool(client)

    created = _job(client, tool_id, "api-job-1")
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["status"] == "queued"
    assert len(job["input_sha256"]) == 64
    assert job["parameters"]["drawing_revision_id"] == "REV-TEST-D-001-A"

    duplicate = _job(client, tool_id, "api-job-1")
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == job["id"]

    claimed = client.post(f"/v1/jobs/{job['id']}/claim")
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["status"] == "running"
    assert claimed.json()["started_at"]
    assert claimed.json()["heartbeat_at"]

    heartbeat = client.post(f"/v1/jobs/{job['id']}/heartbeat")
    assert heartbeat.status_code == 200
    assert heartbeat.json()["status"] == "running"

    completed = client.post(
        f"/v1/jobs/{job['id']}/complete",
        json={"note": "worker completed"},
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["finished_at"]

    listed = client.get("/v1/jobs", params={"project_id": "PRJ-SQ01"})
    assert listed.status_code == 200
    assert any(item["id"] == job["id"] for item in listed.json()["items"])

    events = client.get(f"/v1/jobs/{job['id']}/events")
    assert events.status_code == 200, events.text
    actions = [item["action"] for item in events.json()["items"]]
    assert {"create_job", "claim_job", "complete_job"} <= set(actions)
    assert client.get("/v1/jobs/JOB-MISSING/events").status_code == 404


def test_job_failure_block_and_cancel(tmp_path):
    client = _client(tmp_path)
    tool_id = _tool(client)

    failed_job = _job(client, tool_id, "api-job-fail").json()
    client.post(f"/v1/jobs/{failed_job['id']}/claim")
    failed = client.post(
        f"/v1/jobs/{failed_job['id']}/fail",
        json={"error_code": "RENDER_FAILED", "error_message": "render error"},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "failed"
    assert failed.json()["error_code"] == "RENDER_FAILED"

    blocked_job = _job(client, tool_id, "api-job-block").json()
    blocked = client.post(
        f"/v1/jobs/{blocked_job['id']}/block",
        json={"error_code": "TOOL_UNAVAILABLE", "error_message": "license unavailable"},
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "blocked"

    cancelled = client.post(f"/v1/jobs/{blocked_job['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"


def test_job_validation_rules(tmp_path):
    client = _client(tmp_path)
    tool_id = _tool(client)

    queued = _job(client, tool_id, "api-job-queued").json()
    premature = client.post(
        f"/v1/jobs/{queued['id']}/complete", json={"note": "too early"}
    )
    assert premature.status_code == 409

    unknown_tool = _job(client, "TOOL-DOES-NOT-EXIST", "api-job-bad-tool")
    assert unknown_tool.status_code == 422

    bad_sha = client.post(
        "/v1/jobs",
        json={
            "project_id": "PRJ-SQ01",
            "type": "cad_pdf",
            "tool_id": tool_id,
            "input_sha256": "not-a-sha",
            "idempotency_key": "api-job-bad-sha",
        },
    )
    assert bad_sha.status_code == 422

    missing_log = client.post(f"/v1/jobs/{queued['id']}/claim")
    assert missing_log.status_code == 200
    bad_log = client.post(
        f"/v1/jobs/{queued['id']}/complete",
        json={"log_artifact_sha": "f" * 64},
    )
    assert bad_log.status_code == 422


def test_stale_job_recovery_and_retry(tmp_path):
    client = _client(tmp_path)
    tool_id = _tool(client)
    job = _job(client, tool_id, "api-job-stale").json()
    client.post(f"/v1/jobs/{job['id']}/claim")

    with client.app.state.sessions() as session:
        stored = session.get(Job, job["id"])
        assert stored is not None
        stored.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=1000)
        session.commit()

    recovered = client.post(
        "/v1/jobs/recover-stale", params={"stale_seconds": 60}
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["count"] == 1
    assert job["id"] in recovered.json()["recovered"]

    detail = client.get(f"/v1/jobs/{job['id']}")
    assert detail.json()["status"] == "failed"
    assert detail.json()["error_code"] == "WORKER_LOST"

    retried = client.post(f"/v1/jobs/{job['id']}/retry")
    assert retried.status_code == 201, retried.text
    replacement = retried.json()
    assert replacement["id"] != job["id"]
    assert replacement["status"] == "queued"
    assert replacement["parameters"] == job["parameters"]

    again = client.post(f"/v1/jobs/{replacement['id']}/retry")
    assert again.status_code == 409

    nothing = client.post("/v1/jobs/recover-stale", params={"stale_seconds": 60})
    assert nothing.json()["count"] == 0
