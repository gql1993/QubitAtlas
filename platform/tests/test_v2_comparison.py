"""Condition-mapped prediction-versus-measurement comparison."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "comparison.db"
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


def _contract(client):
    created = client.post(
        "/v1/model-contracts",
        json={
            "owner_object_id": "OBJ-Q1",
            "name": "Comparison contract",
            "inputs": [],
            "outputs": [{"name": "f01", "unit": "GHz"}],
            "conditions": {
                "temperature_k": 0.018,
                "power_dbm": -112.0,
                "reference_plane": "QPU input",
            },
            "calibration_status": "uncalibrated",
        },
    )
    assert created.status_code == 201, created.text
    revision_id = created.json()["revision"]["id"]
    reviewed = client.post(
        f"/v1/model-contract-revisions/{revision_id}/review",
        json={"decision": "accept"},
    )
    assert reviewed.status_code == 201, reviewed.text
    return revision_id


def _run(client, contract_revision_id):
    response = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "contract_revision_id": contract_revision_id,
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _sample(client):
    response = client.post(
        "/v1/samples",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-CHIP",
            "serial_number": "CMP-SQ01-A01",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _measurement(
    client,
    sample_id,
    run_id,
    *,
    temperature="0.018",
    power="-112",
    reference="QPU input",
    flux=None,
):
    data = {
        "sample_id": sample_id,
        "object_id": "OBJ-Q1",
        "kind": "spectroscopy",
        "measured_at": "2026-12-11T04:00:00+00:00",
        "temperature_k": temperature,
        "reference_plane": reference,
        "simulation_run_id": run_id,
    }
    if power is not None:
        data["power_dbm"] = power
    if flux is not None:
        data["flux_phi0"] = flux
    response = client.post(
        "/v1/measurement-runs",
        data=data,
        files={"file": ("spectrum.csv", b"freq,p\n4.8,0.1\n", "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_matching_conditions_allow_comparison(tmp_path):
    client = _client(tmp_path)
    run_id = _run(client, _contract(client))
    measurement_id = _measurement(client, _sample(client), run_id)

    comparison = client.get(
        f"/v1/measurement-runs/{measurement_id}/comparison"
    )
    assert comparison.status_code == 200, comparison.text
    body = comparison.json()
    assert body["comparison_allowed"] is True
    assert body["mapping_required"] == []
    assert body["condition_match"] == {
        "temperature_k": True,
        "power_dbm": True,
        "reference_plane": True,
    }
    assert body["prediction"]["f01_GHz"] > 0


def test_mismatched_temperature_requires_mapping(tmp_path):
    client = _client(tmp_path)
    run_id = _run(client, _contract(client))
    measurement_id = _measurement(
        client, _sample(client), run_id, temperature="0.030"
    )

    blocked = client.get(f"/v1/measurement-runs/{measurement_id}/comparison")
    assert blocked.json()["comparison_allowed"] is False
    assert "temperature_k" in blocked.json()["mapping_required"]

    mapped = client.post(
        f"/v1/measurement-runs/{measurement_id}/comparison",
        json={"temperature_offset_k": 0.012},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["comparison_allowed"] is True
    assert mapped.json()["condition_match"]["temperature_k"] is True


def test_missing_power_and_reference_mapping(tmp_path):
    client = _client(tmp_path)
    run_id = _run(client, _contract(client))
    sample_id = _sample(client)

    no_power = _measurement(client, sample_id, run_id, power=None)
    blocked = client.get(f"/v1/measurement-runs/{no_power}/comparison")
    assert blocked.json()["comparison_allowed"] is False
    assert "power_dbm" in blocked.json()["mapping_required"]

    other_reference = _measurement(
        client, sample_id, run_id, reference="package input"
    )
    blocked_reference = client.get(
        f"/v1/measurement-runs/{other_reference}/comparison"
    )
    assert blocked_reference.json()["comparison_allowed"] is False
    assert "reference_plane" in blocked_reference.json()["mapping_required"]

    mapped = client.post(
        f"/v1/measurement-runs/{other_reference}/comparison",
        json={"reference_plane": "QPU input"},
    )
    assert mapped.json()["comparison_allowed"] is True


def test_flux_condition_and_mapping(tmp_path):
    client = _client(tmp_path)
    contract = client.post(
        "/v1/model-contracts",
        json={
            "owner_object_id": "OBJ-Q1",
            "name": "Flux comparison contract",
            "inputs": [],
            "outputs": [{"name": "f01", "unit": "GHz"}],
            "conditions": {
                "temperature_k": 0.018,
                "power_dbm": -112.0,
                "flux_phi0": 0.5,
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
    run = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "contract_revision_id": revision_id,
            "parameters": {"EJ_GHz": 15.0, "EC_GHz": 0.25, "ncut": 30, "levels": 4},
        },
    ).json()
    sample_id = _sample(client)

    matching = _measurement(client, sample_id, run["id"], flux="0.5")
    detail = client.get(f"/v1/measurement-runs/{matching}")
    assert detail.status_code == 200
    assert any(
        condition["name"] == "flux_phi0" and condition["value"] == 0.5
        for condition in detail.json()["conditions"]
    )
    comparison = client.get(f"/v1/measurement-runs/{matching}/comparison")
    assert comparison.json()["comparison_allowed"] is True
    assert comparison.json()["condition_match"]["flux_phi0"] is True

    shifted = _measurement(client, sample_id, run["id"], flux="0.52")
    blocked = client.get(f"/v1/measurement-runs/{shifted}/comparison")
    assert blocked.json()["comparison_allowed"] is False
    assert "flux_phi0" in blocked.json()["mapping_required"]

    mapped = client.post(
        f"/v1/measurement-runs/{shifted}/comparison",
        json={"flux_offset_phi0": 0.02},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["comparison_allowed"] is True
    assert mapped.json()["condition_match"]["flux_phi0"] is True


def test_measurement_condition_upsert_and_delete(tmp_path):
    client = _client(tmp_path)
    run_id = _run(client, _contract(client))
    measurement_id = _measurement(client, _sample(client), run_id)

    created = client.post(
        f"/v1/measurement-runs/{measurement_id}/conditions",
        json={"name": "flux_phi0", "value": 0.5, "unit": "Phi0", "source": "test"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["value"] == 0.5

    listed = client.get(f"/v1/measurement-runs/{measurement_id}/conditions")
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    updated = client.post(
        f"/v1/measurement-runs/{measurement_id}/conditions",
        json={"name": "flux_phi0", "value": 0.52, "unit": "Phi0"},
    )
    assert updated.status_code == 201
    assert updated.json()["value"] == 0.52
    listed = client.get(f"/v1/measurement-runs/{measurement_id}/conditions")
    assert len(listed.json()["items"]) == 1
    assert listed.json()["items"][0]["value"] == 0.52

    deleted = client.delete(
        f"/v1/measurement-runs/{measurement_id}/conditions/flux_phi0"
    )
    assert deleted.status_code == 200
    listed = client.get(f"/v1/measurement-runs/{measurement_id}/conditions")
    assert listed.json()["items"] == []
