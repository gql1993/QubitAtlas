"""Tests for samples, measurements, fits and calibration records."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "measurement.db"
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


def _sample(client):
    response = client.post(
        "/v1/samples",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-CHIP",
            "serial_number": "API-SQ01-A01",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _simulation(client):
    contract = client.post(
        "/v1/model-contracts",
        json={
            "owner_object_id": "OBJ-Q1",
            "name": "Measurement comparison contract",
            "inputs": [],
            "outputs": [{"name": "f01", "unit": "GHz"}],
            "conditions": {
                "temperature_k": 0.018,
                "power_dbm": -112.0,
                "reference_plane": "QPU input",
            },
            "calibration_status": "uncalibrated",
        },
    ).json()
    revision_id = contract["revision"]["id"]
    client.post(
        f"/v1/model-contract-revisions/{revision_id}/review",
        json={"decision": "accept"},
    )
    response = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "contract_revision_id": revision_id,
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _measurement(client, sample_id, run_id):
    return client.post(
        "/v1/measurement-runs",
        data={
            "sample_id": sample_id,
            "object_id": "OBJ-Q1",
            "kind": "spectroscopy",
            "measured_at": "2026-12-11T03:00:00+00:00",
            "temperature_k": "0.018",
            "power_dbm": "-112",
            "reference_plane": "QPU input",
            "drawing_revision_id": "REV-TEST-D-001-A",
            "simulation_run_id": run_id,
            "notes": "API measurement",
        },
        files={"file": ("spectrum.csv", b"freq,p\n4.8,0.1\n", "text/csv")},
    )


def test_measurement_upload_and_comparison(tmp_path):
    client = _client(tmp_path)
    sample_id = _sample(client)
    run_id = _simulation(client)

    created = _measurement(client, sample_id, run_id)
    assert created.status_code == 201, created.text
    measurement = created.json()
    assert measurement["status"] == "recorded"
    assert len(measurement["raw_artifact_sha"]) == 64
    assert measurement["sample_id"] == sample_id
    assert measurement["simulation_run_id"] == run_id

    detail = client.get(f"/v1/measurement-runs/{measurement['id']}")
    assert detail.status_code == 200
    assert detail.json()["filename"] == "spectrum.csv"

    listed = client.get(
        "/v1/measurement-runs", params={"sample_id": sample_id}
    )
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == measurement["id"]

    comparison = client.get(
        f"/v1/measurement-runs/{measurement['id']}/comparison"
    )
    assert comparison.status_code == 200
    assert comparison.json()["comparison_allowed"] is True
    assert comparison.json()["simulation_run_id"] == run_id

    saved = client.app.state.storage.path_for(measurement["raw_artifact_sha"])
    saved.write_bytes(b"# synthetic=true\nfreq,p\n4.8,0.1\n")
    link = f"/v1/measurement-runs/{measurement['id']}/comparison"
    flagged = client.get(link).json()
    assert flagged["evidence_kind"] == "synthetic"
    assert not flagged["comparison_allowed"] and not flagged["prediction"]
    assert not client.post(link, json={}).json()["comparison_allowed"]
    saved.write_bytes(b"freq,p\n4.8,0.2\n")
    assert "摘要" in client.get(link).json()["note"]
    saved.unlink()
    absent = client.get(link).json()
    assert absent["evidence_kind"] == "missing" and not absent["comparison_allowed"]

    seeds = client.get("/v1/measurement-runs", params={"project_id": "PRJ-SQ01"}).json()["items"]
    demos = [x["id"] for x in seeds if x["evidence_kind"] == "placeholder"]
    assert len(demos) == 3
    assert not client.get(f"/v1/measurement-runs/{demos[0]}/comparison").json()["comparison_allowed"]
    assert not client.get("/v1/measurement-runs", params={"project_id": "OTHER"}).json()["items"]


def test_measurement_validation_rules(tmp_path):
    client = _client(tmp_path)
    sample_id = _sample(client)
    run_id = _simulation(client)

    outside = client.post(
        "/v1/measurement-runs",
        data={
            "sample_id": sample_id,
            "object_id": "OBJ-WAVE",
            "kind": "spectroscopy",
            "measured_at": "2026-12-11T03:00:00+00:00",
            "temperature_k": "0.018",
            "reference_plane": "QPU input",
        },
        files={"file": ("spectrum.csv", b"x", "text/csv")},
    )
    assert outside.status_code == 422

    no_timezone = client.post(
        "/v1/measurement-runs",
        data={
            "sample_id": sample_id,
            "object_id": "OBJ-Q1",
            "kind": "spectroscopy",
            "measured_at": "2026-12-11T03:00:00",
            "temperature_k": "0.018",
            "reference_plane": "QPU input",
        },
        files={"file": ("spectrum.csv", b"x", "text/csv")},
    )
    assert no_timezone.status_code == 422

    bad_run = client.post(
        "/v1/measurement-runs",
        data={
            "sample_id": sample_id,
            "object_id": "OBJ-Q1",
            "kind": "spectroscopy",
            "measured_at": "2026-12-11T03:00:00+00:00",
            "temperature_k": "0.018",
            "reference_plane": "QPU input",
            "simulation_run_id": "SIM-DOES-NOT-EXIST",
        },
        files={"file": ("spectrum.csv", b"x", "text/csv")},
    )
    assert bad_run.status_code == 422


def test_fit_and_calibration_chain(tmp_path):
    client = _client(tmp_path)
    sample_id = _sample(client)
    run_id = _simulation(client)
    measurement_id = _measurement(client, sample_id, run_id).json()["id"]

    fit = client.post(
        f"/v1/measurement-runs/{measurement_id}/fits",
        json={
            "model_kind": "resonator_fit",
            "parameters": {"f01_GHz": 4.8},
            "units": {"f01_GHz": "GHz"},
            "uncertainty": {"f01_GHz": 0.02},
        },
    )
    assert fit.status_code == 201, fit.text
    fit_id = fit.json()["id"]
    assert fit.json()["status"] == "candidate"

    listed = client.get(f"/v1/measurement-runs/{measurement_id}/fits")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [fit_id]
    assert listed.json()["items"][0]["status"] == "candidate"

    reviewed = client.post(
        f"/v1/fit-results/{fit_id}/review",
        json={"decision": "accept", "note": "fit checked"},
    )
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["fit_status"] == "verified"
    assert client.get(
        f"/v1/measurement-runs/{measurement_id}/fits"
    ).json()["items"][0]["status"] == "verified"

    parameter = client.post(
        "/v1/parameters",
        json={
            "project_id": "PRJ-SQ01",
            "symbol": "f01",
            "canonical_name": "单比特频率",
            "dimension": "frequency",
            "canonical_unit": "GHz",
        },
    )
    assert parameter.status_code == 201, parameter.text
    parameter_id = parameter.json()["id"]

    adjudicated = client.post(
        f"/v1/parameters/{parameter_id}/adjudicate",
        json={"status": "confirmed", "note": "与设计文件一致"},
    )
    assert adjudicated.status_code == 200
    assert adjudicated.json()["adjudication_status"] == "confirmed"

    calibration = client.post(
        "/v1/calibration-records",
        json={
            "target_object_id": "OBJ-Q1",
            "parameter_id": parameter_id,
            "fit_id": fit_id,
            "previous_value": 4.7,
            "new_value": 4.8,
            "unit": "GHz",
            "condition": {"temperature_k": 0.018},
        },
    )
    assert calibration.status_code == 201, calibration.text
    calibration_id = calibration.json()["id"]
    assert calibration.json()["status"] == "draft"

    listed_calibrations = client.get(
        "/v1/calibration-records", params={"parameter_id": parameter_id}
    )
    assert listed_calibrations.status_code == 200, listed_calibrations.text
    assert [item["id"] for item in listed_calibrations.json()["items"]] == [
        calibration_id
    ]

    approved = client.post(f"/v1/calibration-records/{calibration_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by"] == "USR-SYSTEM"
    assert client.get(
        "/v1/calibration-records",
        params={"parameter_id": parameter_id, "status": "approved"},
    ).json()["items"][0]["approved_by"] == "USR-SYSTEM"
