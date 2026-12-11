from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def _port(client, port_id, object_id, direction, unit="V"):
    response = client.post("/api/ports", json={
        "id": port_id, "object_id": object_id, "direction": direction,
        "medium": "microwave", "quantity": "voltage", "unit": unit,
        "reference_plane": "named connector face",
        "temperature_min_k": 0.01, "temperature_max_k": 300,
    })
    assert response.status_code == 201, response.text
    return response.json()


def _review(client, port_id, revision_id):
    response = client.post(f"/api/ports/{port_id}/revisions/{revision_id}/review", json={
        "decision": "accept", "reviewer": "interface engineer", "note": "checked",
    })
    assert response.status_code == 201, response.text


def test_connections_pin_reviewed_port_revisions_and_detect_staleness(tmp_path):
    client = TestClient(create_app(tmp_path))
    source = _port(client, "WAVE.XY_OUT", "wave", "output")
    target = _port(client, "CIN.XY_IN", "cryo_in", "input")
    payload = {
        "id": "XY-NEW-01", "from_port_revision_id": source["id"],
        "to_port_revision_id": target["id"],
    }
    assert client.post("/api/interface-connections", json=payload).status_code == 422
    _review(client, "WAVE.XY_OUT", source["id"])
    _review(client, "CIN.XY_IN", target["id"])
    created = client.post("/api/interface-connections", json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "recorded_unverified"
    contract = client.get("/api/interfaces").json()
    assert contract["connections"][0]["stale"] is False
    assert {item["reviewer"] for item in contract["reviews"]} == {"interface engineer"}

    revised = client.post("/api/ports/WAVE.XY_OUT/revisions", json={
        "direction": "output", "medium": "microwave", "quantity": "voltage",
        "unit": "V", "reference_plane": "new connector face",
    })
    assert revised.status_code == 201, revised.text
    assert client.get("/api/interfaces").json()["connections"][0]["stale"] is False
    _review(client, "WAVE.XY_OUT", revised.json()["id"])
    assert client.get("/api/interfaces").json()["connections"][0]["stale"] is True
    assert client.post("/api/interface-connections", json=payload).status_code == 409


def test_connection_validates_contract_units_and_direction(tmp_path):
    client = TestClient(create_app(tmp_path))
    source = _port(client, "WAVE.BAD_OUT", "wave", "input")
    target = _port(client, "CIN.BAD_IN", "cryo_in", "input", unit="A")
    _review(client, "WAVE.BAD_OUT", source["id"])
    _review(client, "CIN.BAD_IN", target["id"])
    response = client.post("/api/interface-connections", json={
        "id": "BAD-01", "from_port_revision_id": source["id"],
        "to_port_revision_id": target["id"],
    })
    assert response.status_code == 422
    assert client.post("/api/ports", json={
        "id": "BAD.TEMP", "object_id": "wave", "direction": "output",
        "medium": "microwave", "quantity": "voltage", "unit": "V",
        "reference_plane": "connector", "temperature_min_k": 300,
        "temperature_max_k": 0.01,
    }).status_code == 422

    hot = client.post("/api/ports", json={
        "id": "WAVE.HOT_OUT", "object_id": "wave", "direction": "output",
        "medium": "microwave", "quantity": "voltage", "unit": "V",
        "reference_plane": "room port", "temperature_min_k": 290,
        "temperature_max_k": 310,
    }).json()
    cold = client.post("/api/ports", json={
        "id": "CIN.COLD_IN", "object_id": "cryo_in", "direction": "input",
        "medium": "microwave", "quantity": "voltage", "unit": "V",
        "reference_plane": "cold port", "temperature_min_k": 0.01,
        "temperature_max_k": 4,
    }).json()
    _review(client, "WAVE.HOT_OUT", hot["id"])
    _review(client, "CIN.COLD_IN", cold["id"])
    # A cable may cross thermal stages; endpoint operating ranges need not overlap.
    assert client.post("/api/interface-connections", json={
        "id": "THERMAL-BRIDGE-01", "from_port_revision_id": hot["id"],
        "to_port_revision_id": cold["id"],
    }).status_code == 201


def test_internal_transfer_is_separate_from_cross_object_connection(tmp_path):
    client = TestClient(create_app(tmp_path))
    source = _port(client, "CIN.XY_ROOM_IN", "cryo_in", "input")
    target = _port(client, "CIN.XY_COLD_OUT", "cryo_in", "output")
    _review(client, "CIN.XY_ROOM_IN", source["id"])
    _review(client, "CIN.XY_COLD_OUT", target["id"])
    payload = {
        "id": "CIN-ATTEN-01", "from_port_revision_id": source["id"],
        "to_port_revision_id": target["id"], "model_kind": "attenuation_db",
        "value": 60.0, "uncertainty": 1.5,
    }
    assert client.post("/api/interface-connections", json={
        "id": "WRONG-01", "from_port_revision_id": source["id"],
        "to_port_revision_id": target["id"],
    }).status_code == 422
    created = client.post("/api/internal-transfers", json=payload)
    assert created.status_code == 201, created.text
    assert client.get("/api/interfaces").json()["transfers"][0]["stale"] is False
    assert client.post("/api/internal-transfers", json=payload).status_code == 409
    revised = client.post("/api/ports/CIN.XY_COLD_OUT/revisions", json={
        "direction": "output", "medium": "microwave", "quantity": "voltage",
        "unit": "V", "reference_plane": "new cold output",
    }).json()
    _review(client, "CIN.XY_COLD_OUT", revised["id"])
    assert client.get("/api/interfaces").json()["transfers"][0]["stale"] is True


def test_rejected_initial_port_can_be_resubmitted_without_losing_history(tmp_path):
    client = TestClient(create_app(tmp_path))
    first = _port(client, "CIN.RETRY_IN", "cryo_in", "input")
    rejected = client.post(
        f"/api/ports/CIN.RETRY_IN/revisions/{first['id']}/review",
        json={"decision": "reject", "reviewer": "engineer", "note": "wrong plane"},
    )
    assert rejected.status_code == 201
    second = client.post("/api/ports/CIN.RETRY_IN/revisions", json={
        "direction": "input", "medium": "microwave", "quantity": "voltage",
        "unit": "V", "reference_plane": "corrected connector face",
    })
    assert second.status_code == 201, second.text
    assert second.json()["parent_revision_id"] == first["id"]
    revisions = client.get("/api/interfaces").json()["revisions"]
    assert {item["status"] for item in revisions} == {"rejected", "candidate_unverified"}
