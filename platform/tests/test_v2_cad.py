"""CAD adapter availability and blocked-job behaviour."""

from __future__ import annotations

import json
import sys

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base, ToolManifest
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "cad.db"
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


def _release(client):
    baseline = client.post(
        "/v1/input-baselines",
        json={
            "project_id": "PRJ-SQ01",
            "configuration_id": "CFG-SQ01-DESIGN",
            "state": "design",
            "items": [
                {
                    "entity_type": "drawing",
                    "entity_id": "DWG-TEST-D-001",
                    "revision_id": "REV-TEST-D-001-A",
                }
            ],
        },
    ).json()
    client.post(f"/v1/input-baselines/{baseline['id']}/freeze")
    return client.post(
        "/v1/drawing-releases",
        json={
            "drawing_id": "DWG-TEST-D-001",
            "source_revision_id": "REV-TEST-D-001-A",
            "input_baseline_id": baseline["id"],
        },
    ).json()["id"]


def test_registered_cad_profile_is_bound_and_disable_blocks_execution(tmp_path, monkeypatch):
    monkeypatch.delenv("PLATFORM_CAD_EXECUTABLE", raising=False)
    client = _client(tmp_path)
    items = client.post("/v1/tools/study-presets").json()["items"]
    tool_id = next(t["id"] for t in items if "cad_pdf" in t["capabilities"])
    release_id = _release(client)
    job = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs").json()
    assert job["tool_id"] == tool_id
    with client.app.state.sessions() as session:
        session.get(ToolManifest, tool_id).status = "disabled"
        session.commit()
    client.post(f"/v1/jobs/{job['id']}/claim")
    blocked = client.post(f"/v1/jobs/{job['id']}/execute-cad")
    assert blocked.status_code == 409
    assert "停用" in blocked.json()["detail"]["message"]
    assert client.get(f"/v1/jobs/{job['id']}").json()["status"] == "blocked"


def test_cad_adapter_default_unavailable_and_job_blocked(tmp_path, monkeypatch):
    monkeypatch.delenv("PLATFORM_CAD_EXECUTABLE", raising=False)
    client = _client(tmp_path)

    status = client.get("/v1/cad/adapter")
    assert status.status_code == 200
    assert status.json()["available"] is False
    assert status.json()["provider"] == "manual-upload"

    release_id = _release(client)
    job = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs").json()
    client.post(f"/v1/jobs/{job['id']}/claim")
    blocked = client.post(f"/v1/jobs/{job['id']}/execute-cad")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "CAD_ADAPTER_UNAVAILABLE"

    detail = client.get(f"/v1/jobs/{job['id']}")
    assert detail.json()["status"] == "blocked"
    assert detail.json()["error_code"] == "CAD_ADAPTER_UNAVAILABLE"


def test_cad_adapter_reports_configured_executable(tmp_path, monkeypatch):
    executable = tmp_path / "accoreconsole.exe"
    executable.write_bytes(b"test placeholder")
    monkeypatch.setenv("PLATFORM_CAD_EXECUTABLE", str(executable))
    monkeypatch.setenv(
        "PLATFORM_CAD_ARGS_JSON",
        json.dumps(["{source}", "{output}"]),
    )
    client = _client(tmp_path)

    status = client.get("/v1/cad/adapter")
    assert status.status_code == 200
    assert status.json()["available"] is True
    assert status.json()["provider"] == "autocad-core-console"
    assert status.json()["executable"] == str(executable)


def test_cad_execution_completes_release(tmp_path, monkeypatch):
    script = tmp_path / "fake_cad.py"
    script.write_text(
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[2]).write_bytes(b'%PDF-1.4 fake cad output')\n",
        encoding="utf-8",
    )
    client = _client(tmp_path)
    from app.v2.seed import DUMMY_SHA

    source_path = client.app.state.storage.path_for(DUMMY_SHA)
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"fake DWG source")

    monkeypatch.setenv("PLATFORM_CAD_EXECUTABLE", sys.executable)
    monkeypatch.setenv(
        "PLATFORM_CAD_ARGS_JSON",
        json.dumps([str(script), "{source}", "{output}"]),
    )

    release_id = _release(client)
    job = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs").json()
    client.post(f"/v1/jobs/{job['id']}/claim")
    executed = client.post(f"/v1/jobs/{job['id']}/execute-cad")
    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["job"]["status"] == "completed"
    assert body["release"]["pdf_artifact_sha"]
    assert body["release"]["pdf_filename"].endswith(".pdf")

    published = client.post(f"/v1/drawing-releases/{release_id}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
