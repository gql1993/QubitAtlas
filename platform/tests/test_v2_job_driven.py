"""End-to-end job-driven simulation and CAD execution."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "job_driven.db"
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


def test_simulation_job_mode(tmp_path):
    client = _client(tmp_path)
    payload = {
        "project_id": "PRJ-SQ01",
        "object_id": "OBJ-Q1",
        "kind": "transmon",
        "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        "mode": "job",
    }
    created = client.post("/v1/simulation-runs", json=payload)
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    assert created.json()["status"] == "queued"

    duplicate = client.post("/v1/simulation-runs", json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["job_id"] == job_id
    assert duplicate.json()["simulation_run_id"] is None

    claimed = client.post(f"/v1/jobs/{job_id}/claim")
    assert claimed.status_code == 200
    assert claimed.json()["status"] == "running"

    executed = client.post(f"/v1/jobs/{job_id}/execute-simulation")
    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["job"]["status"] == "completed"
    run = body["simulation_run"]
    assert run["job_id"] == job_id
    assert run["status"] == "completed"
    assert 4.0 < run["result"]["f01_GHz"] < 6.0

    again = client.post(f"/v1/jobs/{job_id}/execute-simulation")
    assert again.status_code == 409


def _baseline_and_release(client):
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
    )
    assert baseline.status_code == 201, baseline.text
    baseline_id = baseline.json()["id"]
    frozen = client.post(f"/v1/input-baselines/{baseline_id}/freeze")
    assert frozen.status_code == 200, frozen.text

    release = client.post(
        "/v1/drawing-releases",
        json={
            "drawing_id": "DWG-TEST-D-001",
            "source_revision_id": "REV-TEST-D-001-A",
            "input_baseline_id": baseline_id,
        },
    )
    assert release.status_code == 201, release.text
    return release.json()["id"]


def test_cad_job_completes_release_and_publishes(tmp_path):
    client = _client(tmp_path)
    release_id = _baseline_and_release(client)

    created = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs")
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    assert created.json()["type"] == "cad_pdf"

    duplicate = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs")
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == job_id

    detail = client.get(f"/v1/drawing-releases/{release_id}")
    assert detail.json()["job_id"] == job_id

    claimed = client.post(f"/v1/jobs/{job_id}/claim")
    assert claimed.status_code == 200

    completed = client.post(
        f"/v1/jobs/{job_id}/complete-cad",
        data={"note": "CAD worker returned PDF"},
        files={"file": ("TEST-D-001_R2.pdf", b"%PDF-1.4 cad output", "application/pdf")},
    )
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["job"]["status"] == "completed"
    assert body["release"]["pdf_filename"] == "TEST-D-001_R2.pdf"
    assert body["release"]["job_id"] == job_id
    assert body["release"]["pdf_artifact_sha"]

    published = client.post(f"/v1/drawing-releases/{release_id}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    # Workflow simulation can exercise the approval sequence on a fixture.
    # Its placeholder source must never appear as real publication evidence.
    coverage = client.get("/v1/provenance/coverage", params={"project_id": "PRJ-SQ01"}).json()
    assert coverage["total"] == 0 and coverage["coverage"] is None
    assert coverage["excluded"] == [{"release_id": release_id, "evidence_kind": "placeholder"}]
    assert coverage["simulation_runs"]["excluded"] == 5
    assert coverage["simulation_runs"]["total"] == 0
    assert coverage["simulation_runs"]["publication_coverage"] is None

    provenance = client.get(f"/v1/provenance/drawing_release/{release_id}")
    assert provenance.status_code == 200
    assert provenance.json()["complete"] is True
    assert len(provenance.json()["edges"]) >= 3


def test_job_type_mismatch_is_rejected(tmp_path):
    client = _client(tmp_path)
    release_id = _baseline_and_release(client)
    job = client.post(f"/v1/drawing-releases/{release_id}/cad-jobs").json()
    client.post(f"/v1/jobs/{job['id']}/claim")
    wrong = client.post(f"/v1/jobs/{job['id']}/execute-simulation")
    assert wrong.status_code == 409

    sim = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25},
            "mode": "job",
        },
    ).json()
    client.post(f"/v1/jobs/{sim['job_id']}/claim")
    wrong_cad = client.post(
        f"/v1/jobs/{sim['job_id']}/complete-cad",
        files={"file": ("x.pdf", b"%PDF", "application/pdf")},
    )
    assert wrong_cad.status_code == 409
