"""Durable study jobs, isolated process execution and aborts on scratch databases."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2 import models as m
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from scripts import worker_v2
from test_field_api import _delivery

Q = "/v1/device/study-jobs"
J = "/v1/jobs/"
PROJECT = {"project_id": "PRJ-SQ01"}


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        name: {"principal_id": name, "roles": [role]} for name, role in (
            ("designer", "chip_designer"), ("worker", "sim_engineer"),
            ("approver", "reviewer"), ("test-reader", "reviewer"), ("owner", "admin"),
        )
    }))
    app = create_v2_app(f"sqlite:///{(tmp_path/'queue.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    with TestClient(app, headers=auth("designer")) as c:
        yield c
    app.state.engine.dispose()


def design(client):
    defaults = client.get("/v1/device", params=PROJECT).json()["design_defaults"]
    request = {**PROJECT, "mode": "example", "scans": defaults["scans"]}
    response = client.post("/v1/device/design", json=request)
    assert response.is_success, response.text
    return {**PROJECT, "request": request, "sha256": response.json()["sha256"]}


def post(c, url, body=None, token="designer", status=200):
    response = c.post(url, json=body, headers=auth(token))
    assert response.status_code == status, response.text[:500]
    return response.json()


def test_study_worker_replays_and_links_original_submitter(client, tmp_path):
    c = client
    profiles = post(c, "/v1/tools/study-presets", token="owner")["items"]
    assert len(profiles) == 3
    assert post(c, "/v1/tools/study-presets", token="owner")["items"] == profiles
    post(c, "/v1/tools/study-presets", status=403)
    controls = c.get("/v1/device", params=PROJECT).json()["field_defaults"]
    request = {**PROJECT, **controls, "geometry": _delivery(c, tmp_path), "grid": 256}
    report = post(c, "/v1/device/field", request)
    payload = {**PROJECT, "request": request, "sha256": report["sha256"]}
    job = post(c, Q, payload, status=202)
    assert job["type"] == "study_archive" and job["status"] == "queued"
    assert job["tool_id"] in {p["id"] for p in profiles}
    assert post(c, Q, payload)["id"] == job["id"]
    # Changing even one mesh setting must not reuse a queued report.
    other = post(c, Q, {**payload, "request": {**request, "grid": 512}}, status=202)
    assert other["input_sha256"] != job["input_sha256"]
    post(c, J + other["id"] + "/cancel")
    url = J + job["id"]
    post(c, url + "/claim", status=403)
    post(c, url + "/execute-study", token="worker", status=409)
    post(c, url + "/claim", token="worker")
    post(c, url + "/claim", token="worker", status=409)
    post(c, url + "/complete", {}, token="worker", status=409)
    done = post(c, url + "/execute-study", token="worker")
    assert done["status"] == "completed", done
    identifier = done["parameters"]["study_id"]
    assert post(c, Q, payload)["parameters"]["study_id"] == identifier
    post(c, url + "/cancel", status=409)
    with c.app.state.sessions() as s:
        run = s.get(m.SimulationRun, identifier)
        assert run.job_id == job["id"]
        assert run.result["report_sha256"] == report["sha256"]
        assert s.scalar(select(m.ArtifactLink.created_by).where(m.ArtifactLink.owner_id == identifier)) == "designer"
        assert s.scalar(select(m.AuditEvent.actor_id).where(
            m.AuditEvent.action == "archive_device_report", m.AuditEvent.entity_id == identifier
        )) == "designer"
    assert c.get("/v1/device/studies/" + identifier, params=PROJECT).json() == report


def test_study_stale_recovery_and_reviewed_retry(client):
    c = client
    data = design(c)
    queued = post(c, Q, data, status=202)
    url = J + queued["id"]
    post(c, url + "/claim", token="worker")
    with c.app.state.sessions() as session:
        session.get(m.Job, queued["id"]).heartbeat_at = datetime.now(timezone.utc)-timedelta(days=1)
        session.commit()
    recovered = post(c, J + "recover-stale", token="owner")
    assert queued["id"] in recovered["recovered"]
    assert c.get(url).json()["error_code"] == "WORKER_LOST"
    post(c, url + "/execute-study", token="worker", status=409)
    post(c, url + "/retry", status=403)
    retry = post(c, url + "/retry", token="approver", status=201)
    assert post(c, url + "/retry", token="approver")["id"] == retry["id"]
    assert post(c, Q, data)["id"] == retry["id"]
    assert retry["requested_by"] == queued["requested_by"]
    assert retry["input_sha256"] == queued["input_sha256"]
    url = J + retry["id"]
    post(c, url + "/claim", token="worker")
    done = post(c, url + "/execute-study", token="worker")
    assert done["status"] == "completed", done
    assert done["parameters"]["study_id"].startswith("DSN-")


def test_cancel_while_supervised_and_block_on_bad_digest(client):
    c = client
    data = design(c)
    job = post(c, Q, data, status=202)
    url = J + job["id"]
    post(c, url + "/claim", token="worker")
    with ThreadPoolExecutor(max_workers=1) as executor:
        active = executor.submit(post, c, url + "/execute-study", None, "worker")
        until = time.monotonic()+20
        while c.get(url).json()["parameters"]["phase"] != "executing":
            assert not active.done() and time.monotonic() < until
            time.sleep(.02)
        post(c, url + "/cancel", token="worker", status=403)
        assert post(c, url + "/cancel")["status"] == "cancelled"
        assert active.result(timeout=20)["status"] == "cancelled"
    another = post(c, Q, data, status=202)
    assert another["id"] != job["id"]
    post(c, J + another["id"] + "/cancel")
    stale = post(c, Q, {**data, "sha256": "a"*64}, status=202)
    url = J + stale["id"]
    post(c, url + "/claim", token="worker")
    blocked = post(c, url + "/execute-study", token="worker")
    assert blocked["status"] == "blocked" and blocked["error_code"] == "INPUT_CHANGED", blocked
    with c.app.state.sessions() as s:
        assert not s.scalar(select(m.SimulationRun).where(m.SimulationRun.job_id.is_not(None)))


def test_disabled_profile_and_inactive_submitter_cannot_commit(client):
    c = client
    post(c, "/v1/tools/study-presets", token="owner")
    data = design(c)
    job = post(c, Q, data, status=202)
    url = J + job["id"]
    with c.app.state.sessions() as session:
        session.get(m.ToolManifest, job["tool_id"]).status = "disabled"
        session.commit()
    post(c, url + "/claim", token="worker")
    blocked = post(c, url + "/execute-study", token="worker")
    assert blocked["error_code"] == "TOOL_UNAVAILABLE"
    retried = post(c, url + "/retry", token="approver", status=201)
    with c.app.state.sessions() as session:
        session.get(m.ToolManifest, job["tool_id"]).status = "active"
        session.get(m.Principal, "designer").status = "disabled"
        session.commit()
    assert c.get(url).status_code == 403
    assert not c.get("/v1/jobs").json()["items"]
    post(c, Q, data, status=403)
    url = J + retried["id"]
    post(c, url + "/claim", token="worker")
    blocked = post(c, url + "/execute-study", token="worker")
    assert blocked["status"] == "blocked"
    assert "停用" in blocked["error_message"]
    with c.app.state.sessions() as session:
        assert not session.scalar(select(m.SimulationRun).where(m.SimulationRun.job_id.is_not(None)))


def test_supervisor_terminates_hung_process(client, monkeypatch):
    c = client
    job = post(c, Q, design(c), status=202)
    url = J + job["id"]
    post(c, url + "/claim", token="worker")
    spawned = []
    def hang(_args, **options):
        process = subprocess.Popen([sys.executable, "-c", "import sys,time; sys.stdin.buffer.read(); time.sleep(60)"], **options)
        spawned.append(process)
        return process
    monkeypatch.setattr("app.v2.study_jobs.subprocess", SimpleNamespace(
        Popen=hang, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired,
        CREATE_NO_WINDOW=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    monkeypatch.setenv("PLATFORM_STUDY_TIMEOUT_SECONDS", "1")
    result = post(c, url + "/execute-study", token="worker")
    assert result["status"] == "failed" and result["error_code"] == "TIMEOUT"
    assert spawned[0].poll() is not None
    with c.app.state.sessions() as session:
        assert not session.scalar(select(m.SimulationRun).where(m.SimulationRun.job_id.is_not(None)))


def test_worker_dispatches_only_queued_studies(monkeypatch):
    calls = []
    def record(method, path, body=None):
        calls.append((method, path))
        if method == "GET":
            return {"items": [{"type": "cad_pdf", "id": "CAD"}, {"type": "study_archive", "id": "ONE"}]}
        return {"status": "completed"}
    monkeypatch.setattr(worker_v2, "_request", record)
    assert worker_v2.run_once(studies_only=True) == 0
    assert calls == [("GET", J.rstrip("/") + "?status=queued"),
                     ("POST", J + "ONE/claim"), ("POST", J + "ONE/execute-study")]
