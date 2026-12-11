from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from app.main import create_app


def test_real_measurement_file_and_conditions_are_traceable(tmp_path):
    client = TestClient(create_app(tmp_path))
    sample = client.post("/api/samples", json={
        "id": "SQ01-A01", "object_id": "chip", "serial_number": "wafer-7-die-3",
    })
    assert sample.status_code == 201, sample.text
    raw = b"time_ns,p_excited\n0,0\n25,0.91\n50,0.08\n"
    fields = {
        "sample_id": "SQ01-A01", "object_id": "q1", "kind": "rabi",
        "measured_at": "2026-12-09T10:30:00+08:00",
        "temperature_k": "0.018", "power_dbm": "-112",
        "reference_plane": "QPU package input", "notes": "example source trace",
    }
    created = client.post(
        "/api/measurements", data=fields,
        files={"file": ("rabi_raw.csv", raw, "text/csv")},
    )
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["artifact_sha"] == hashlib.sha256(raw).hexdigest()
    assert record["temperature_k"] == 0.018
    assert record["power_dbm"] == -112
    assert record["measured_at"] == "2026-12-09T02:30:00Z"
    assert record["simulation_run_id"] is None
    assert client.get("/api/measurements?sample_id=SQ01-A01").json()["items"][0]["id"] == record["id"]
    assert client.get(f"/api/artifacts/{record['artifact_sha']}/download").content == raw
    assert client.post("/api/samples", json={
        "id": "SQ01-A01", "object_id": "chip", "serial_number": "duplicate",
    }).status_code == 409
    invalid = fields | {"object_id": "hemt"}
    assert client.post(
        "/api/measurements", data=invalid,
        files={"file": ("outside.csv", raw, "text/csv")},
    ).status_code == 422
    invalid = fields | {"measured_at": "2026-12-09T10:30:00"}
    assert client.post(
        "/api/measurements", data=invalid,
        files={"file": ("nozone.csv", raw, "text/csv")},
    ).status_code == 422


def test_measurement_cannot_claim_unreviewed_drawing(tmp_path):
    client = TestClient(create_app(tmp_path))
    client.post("/api/samples", json={
        "id": "SQ01-A02", "object_id": "chip", "serial_number": "wafer-7-die-4",
    })
    revision = client.post(
        "/api/drawings/SQ01-D-001/revisions", data={"source_revision": "external-A"},
        files={"file": ("design.dwg", b"unreviewed", "application/acad")},
    ).json()
    response = client.post(
        "/api/measurements",
        data={
            "sample_id": "SQ01-A02", "object_id": "q1", "kind": "spectroscopy",
            "measured_at": "2026-12-09T10:30:00Z", "temperature_k": "0.02",
            "reference_plane": "chip port", "drawing_revision_id": revision["id"],
        },
        files={"file": ("spectrum.csv", b"frequency,power\n", "text/csv")},
    )
    assert response.status_code == 422
