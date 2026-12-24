"""Tests for the V0.2 simulation-run API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base, RunInputSnapshot
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "simulation.db"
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


def test_transmon_run_is_persisted_with_snapshot(tmp_path):
    client = _client(tmp_path)
    response = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "contract_revision_id": "MCREV-Q1-F01-0001",
            "kind": "transmon",
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        },
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "completed"
    assert run["solver"] == "scqubits"
    assert run["solver_version"]
    assert len(run["input_sha256"]) == 64
    assert 4.0 < run["result"]["f01_GHz"] < 6.0
    assert run["result"]["anharmonicity_MHz"] < 0
    assert any(item["name"] == "f01_GHz" for item in run["outputs"])

    detail = client.get(f"/v1/simulation-runs/{run['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == run["id"]

    listed = client.get("/v1/simulation-runs", params={"object_id": "OBJ-Q1"})
    assert listed.status_code == 200
    assert any(item["id"] == run["id"] for item in listed.json()["items"])

    with client.app.state.sessions() as session:
        snapshots = session.scalars(
            select(RunInputSnapshot).where(RunInputSnapshot.run_id == run["id"])
        ).all()
        assert len(snapshots) == 1
        assert snapshots[0].sha256 == run["input_sha256"]

    before = client.get("/v1/provenance/coverage").json()
    assert before["coverage"] is None
    assert before["simulation_runs"]["total"] == 1
    assert before["simulation_runs"]["issues"] == []
    with client.app.state.sessions() as session:
        session.delete(session.get(RunInputSnapshot, snapshots[0].id))
        session.commit()
    after = client.get("/v1/provenance/coverage").json()
    assert after["simulation_runs"]["issues"] == [{"run_id": run["id"], "missing": ["input_snapshot"]}]


def test_rabi_run_and_invalid_parameters(tmp_path):
    client = _client(tmp_path)
    response = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "rabi",
            "parameters": {"drive_MHz": 20.0, "duration_ns": 50.0, "points": 101},
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert result["solver"] == "QuTiP"
    assert result["p_excited"][0] == pytest.approx(0, abs=1e-9)
    assert result["p_excited"][50] == pytest.approx(1, abs=0.02)

    invalid = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "parameters": {"EJ_GHz": -1, "EC_GHz": 0.25},
        },
    )
    assert invalid.status_code == 422

    unknown = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-DOES-NOT-EXIST",
            "kind": "transmon",
            "parameters": {"EJ_GHz": 15, "EC_GHz": 0.25},
        },
    )
    assert unknown.status_code == 422
