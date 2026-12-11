from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from io import BytesIO

from app.main import create_app


def test_transmon_run_is_real_and_traceable(tmp_path):
    client = TestClient(create_app(tmp_path))
    payload = {
        "kind": "transmon", "object_id": "q1",
        "parameters": {"EJ_GHz": 15, "EC_GHz": 0.25, "ncut": 30},
    }
    response = client.post("/api/simulations", json=payload)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "completed"
    assert run["result"]["solver"] == "scqubits"
    assert 4.0 < run["result"]["f01_GHz"] < 6.0
    assert run["result"]["anharmonicity_MHz"] < 0
    assert len(run["input_sha256"]) == 64
    assert client.get(f"/api/simulations/{run['id']}").json()["input_sha256"] == run["input_sha256"]
    assert client.get("/api/simulations").json()["items"][0]["id"] == run["id"]
    assert client.post("/api/simulations", json=payload).json()["input_sha256"] == run["input_sha256"]


def test_rabi_solution_and_invalid_parameters(tmp_path):
    client = TestClient(create_app(tmp_path))
    response = client.post("/api/simulations", json={
        "kind": "rabi", "object_id": "q1",
        "parameters": {"drive_MHz": 20, "duration_ns": 50, "points": 101},
    })
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert result["solver"] == "QuTiP"
    assert result["p_excited"][0] == pytest.approx(0, abs=1e-9)
    assert result["p_excited"][50] == pytest.approx(1, abs=0.02)
    assert result["p_excited"][-1] == pytest.approx(0, abs=0.02)
    assert client.post("/api/simulations", json={
        "kind": "transmon", "object_id": "q1", "parameters": {"EJ_GHz": -1, "EC_GHz": 0.25},
    }).status_code == 422


def test_summary_and_actual_workspace_dxf_draft(tmp_path):
    client = TestClient(create_app(tmp_path))
    summary = client.post("/api/drawings/TEST-D-001/summary-pdf")
    assert summary.status_code == 200, summary.text
    assert summary.content.startswith(b"%PDF")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(summary.content)).pages)
    assert "非 CAD 几何图" in text

    source = Path(__file__).resolve().parents[2] / "rabi_timing.dxf"
    if not source.is_file():
        pytest.skip("workspace reference DXF unavailable")
    content = source.read_bytes()
    uploaded = client.post(
        "/api/drawings/TEST-D-001/revisions",
        data={"source_revision": "workspace-reference", "notes": "unverified source"},
        files={"file": (source.name, content, "application/dxf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["artifact_sha"] == hashlib.sha256(content).hexdigest()
    draft = client.post("/api/drawings/TEST-D-001/dxf-draft-pdf")
    assert draft.status_code == 200, draft.text
    assert draft.content.startswith(b"%PDF")
    assert len(PdfReader(BytesIO(draft.content)).pages) >= 1
