"""Tests for benchmark case approval and deviation checking."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "benchmark.db"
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


def _transmon_run(client):
    response = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _case(client, reference, tolerance):
    return client.post(
        "/v1/benchmark-cases",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "name": "Transmon f01 benchmark",
            "model_kind": "transmon",
            "inputs": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
            "reference_outputs": {"f01_GHz": reference},
            "tolerance": {"f01_GHz": tolerance},
        },
    )


def test_seeded_reference_benchmarks_meet_tolerance(tmp_path):
    client = _client(tmp_path)
    cases = client.get(
        "/v1/benchmark-cases", params={"project_id": "PRJ-SQ01"}
    ).json()["items"]
    assert {case["id"] for case in cases} == {
        "BMK-TRANSMON-A",
        "BMK-TRANSMON-B",
        "BMK-RABI-001",
    }
    for case in cases:
        result = client.post(
            f"/v1/benchmark-cases/{case['id']}/run", json={}
        )
        assert result.status_code == 201, result.text
        body = result.json()
        assert body["passed"] is True, (case["id"], body)
        for deviation in body["deviations"].values():
            assert deviation["relative_deviation"] <= deviation["tolerance"]


def test_benchmark_pass_fail_and_approval(tmp_path):
    client = _client(tmp_path)
    run = _transmon_run(client)
    f01 = run["result"]["f01_GHz"]

    created = _case(client, f01, 0.01)
    assert created.status_code == 201, created.text
    case_id = created.json()["id"]

    unapproved = client.post(
        f"/v1/benchmark-cases/{case_id}/run",
        json={"simulation_run_id": run["id"]},
    )
    assert unapproved.status_code == 409

    approved = client.post(f"/v1/benchmark-cases/{case_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    passed = client.post(
        f"/v1/benchmark-cases/{case_id}/run",
        json={"simulation_run_id": run["id"]},
    )
    assert passed.status_code == 201, passed.text
    assert passed.json()["passed"] is True
    deviation = passed.json()["deviations"]["f01_GHz"]
    assert deviation["reference"] == f01
    assert deviation["relative_deviation"] <= 0.01

    strict = _case(client, f01 + 1.0, 0.001).json()
    client.post(f"/v1/benchmark-cases/{strict['id']}/approve")
    failed = client.post(
        f"/v1/benchmark-cases/{strict['id']}/run",
        json={"simulation_run_id": run["id"]},
    )
    assert failed.status_code == 201
    assert failed.json()["passed"] is False


def test_benchmark_can_execute_case_inputs(tmp_path):
    client = _client(tmp_path)
    run = _transmon_run(client)
    case = _case(client, run["result"]["f01_GHz"], 0.01).json()
    client.post(f"/v1/benchmark-cases/{case['id']}/approve")

    executed = client.post(
        f"/v1/benchmark-cases/{case['id']}/run", json={}
    )
    assert executed.status_code == 201, executed.text
    assert executed.json()["passed"] is True
    assert executed.json()["run_id"] != run["id"]


def test_benchmark_missing_tolerance_is_rejected(tmp_path):
    client = _client(tmp_path)
    run = _transmon_run(client)
    created = client.post(
        "/v1/benchmark-cases",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "name": "Missing tolerance",
            "model_kind": "transmon",
            "inputs": {"EJ_GHz": 15.0, "EC_GHz": 0.25},
            "reference_outputs": {"f01_GHz": run["result"]["f01_GHz"]},
            "tolerance": {},
        },
    ).json()
    client.post(f"/v1/benchmark-cases/{created['id']}/approve")
    response = client.post(
        f"/v1/benchmark-cases/{created['id']}/run",
        json={"simulation_run_id": run["id"]},
    )
    assert response.status_code == 422
