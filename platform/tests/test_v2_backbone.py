"""Tests for the V0.2 engineering backbone: objects, ports and contracts."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base, Connection, DeliveryEdge, ObjectRevision
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "backbone.db"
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


def _accept(client, revision_id):
    response = client.post(
        f"/v1/object-revisions/{revision_id}/review",
        json={"decision": "accept", "note": "object checked"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _accept_port(client, revision_id):
    response = client.post(
        f"/v1/port-revisions/{revision_id}/review",
        json={"decision": "accept", "note": "port checked"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _accept_contract(client, revision_id):
    response = client.post(
        f"/v1/model-contract-revisions/{revision_id}/review",
        json={"decision": "accept", "note": "contract checked"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_object_create_revision_and_review(tmp_path):
    client = _client(tmp_path)

    created = client.post(
        "/v1/objects",
        json={
            "id": "OBJ-API-JJ-C",
            "project_id": "PRJ-SQ01",
            "parent_id": "OBJ-SQUID",
            "kind": "元件",
            "name": "API 测试结 C",
            "configuration_id": "CFG-SQ01-DESIGN",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["object"]["level"] == 5
    assert body["revision"]["status"] == "candidate"
    object_id = body["object"]["id"]
    first_revision_id = body["revision"]["id"]

    accepted = _accept(client, first_revision_id)
    assert accepted["revision_status"] == "current"
    assert accepted["object_status"] == "active"

    second = client.post(
        f"/v1/objects/{object_id}/revisions",
        json={"name": "API 测试结 C v2", "summary": "修订", "attributes": {"Ic_A": 1e-5}},
    )
    assert second.status_code == 201, second.text
    second_revision_id = second.json()["id"]
    assert second.json()["revision_no"] == 2

    accepted_second = _accept(client, second_revision_id)
    assert accepted_second["revision_status"] == "current"

    detail = client.get(f"/v1/objects/{object_id}")
    assert detail.status_code == 200
    assert detail.json()["object"]["current_revision_id"] == second_revision_id

    listed = client.get(f"/v1/objects/{object_id}/revisions")
    assert listed.status_code == 200, listed.text
    assert [
        (item["revision_no"], item["status"])
        for item in listed.json()["items"]
    ] == [(1, "superseded"), (2, "current")]
    assert client.get("/v1/objects/OBJ-MISSING/revisions").status_code == 404

    with client.app.state.sessions() as session:
        revisions = session.scalars(
            select(ObjectRevision)
            .where(ObjectRevision.object_id == object_id)
            .order_by(ObjectRevision.revision_no)
        ).all()
        assert [item.status for item in revisions] == ["superseded", "current"]

    third = client.post(
        f"/v1/objects/{object_id}/revisions",
        json={"name": "API 测试结 C v3"},
    )
    rejected = client.post(
        f"/v1/object-revisions/{third.json()['id']}/review",
        json={"decision": "reject", "note": "不采用"},
    )
    assert rejected.status_code == 201
    assert rejected.json()["revision_status"] == "rejected"

    too_deep = client.post(
        "/v1/objects",
        json={
            "project_id": "PRJ-SQ01",
            "parent_id": "OBJ-JJA",
            "kind": "元件",
            "name": "越级对象",
            "configuration_id": "CFG-SQ01-DESIGN",
        },
    )
    assert too_deep.status_code == 422


def _create_port(client, object_id, name, direction, unit="V"):
    response = client.post(
        "/v1/ports",
        json={
            "object_id": object_id,
            "name": name,
            "direction": direction,
            "medium": "microwave",
            "quantity": "voltage",
            "unit": unit,
            "reference_plane": "API test plane",
            "temperature_min_k": 0.01,
            "temperature_max_k": 300.0,
            "power_min_dbm": -140.0,
            "power_max_dbm": -80.0,
            "frequency_min_hz": 4e9,
            "frequency_max_hz": 8e9,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    _accept_port(client, body["revision"]["id"])
    detail = client.get(f"/v1/ports/{body['id']}")
    assert detail.status_code == 200
    current = detail.json()["port"]["current_revision_id"]
    assert current
    return body["id"], current


def test_object_children_endpoint(tmp_path):
    client = _client(tmp_path)
    children = client.get("/v1/objects/OBJ-Q1/children")
    assert children.status_code == 200, children.text
    assert [item["id"] for item in children.json()["items"]] == ["OBJ-SQUID"]
    assert children.json()["items"][0]["level"] == 4

    assert client.get("/v1/objects/OBJ-JJA/children").json()["items"] == []
    assert client.get("/v1/objects/OBJ-MISSING/children").status_code == 404


def test_model_contract_and_delivery_edge_overview(tmp_path):
    client = _client(tmp_path)
    contracts = client.get(
        "/v1/model-contracts", params={"project_id": "PRJ-SQ01"}
    )
    assert contracts.status_code == 200, contracts.text
    items = contracts.json()["items"]
    assert len(items) == 6
    by_id = {item["id"]: item for item in items}
    assert by_id["MC-JJA-IC"]["owner_object_name"] == "JJ-A 约瑟夫森结"
    assert by_id["MC-JJA-IC"]["revision"]["outputs"]

    edges = client.get(
        "/v1/delivery-edges", params={"project_id": "PRJ-SQ01"}
    )
    assert edges.status_code == 200, edges.text
    edge_items = edges.json()["items"]
    assert len(edge_items) == 5
    first = {item["id"]: item for item in edge_items}["DE-JJA-SQUID"]
    assert first["from"]["contract_name"] == "JJ-A 等效参数"
    assert first["to"]["contract_name"] == "SQUID 有效 EJ"
    assert first["from"]["object_name"] == "JJ-A 约瑟夫森结"

    chains = client.get(
        "/v1/delivery-chains", params={"project_id": "PRJ-SQ01"}
    )
    assert chains.status_code == 200, chains.text
    chain_list = chains.json()["chains"]
    assert len(chain_list) == 1
    assert [node["contract_id"] for node in chain_list[0]] == [
        "MC-JJA-IC",
        "MC-SQUID-EJ",
        "MC-Q1-F01",
        "MC-CHIP-IND",
        "MC-QPU-CAP",
        "MC-QC-BUDGET",
    ]
    assert chain_list[0][0]["object_name"] == "JJ-A 约瑟夫森结"
    assert chain_list[0][-1]["contract_name"] == "整机预算"

    assert client.get(
        "/v1/model-contracts", params={"project_id": "PRJ-OTHER"}
    ).json()["items"] == []
    assert client.get(
        "/v1/delivery-edges", params={"project_id": "PRJ-OTHER"}
    ).json()["items"] == []
    assert client.get(
        "/v1/delivery-chains", params={"project_id": "PRJ-OTHER"}
    ).json()["chains"] == []


def test_interface_overview_resolves_ports_objects_and_links(tmp_path):
    client = _client(tmp_path)
    overview = client.get(
        "/v1/interfaces", params={"project_id": "PRJ-SQ01"}
    )
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert len(data["ports"]) == 12
    assert data["connections"]
    assert data["transfers"]

    port_names = {item["object_name"] for item in data["ports"]}
    assert "SQ-01 单比特芯片" in port_names
    connection = data["connections"][0]
    assert connection["from"]["object_name"]
    assert connection["from"]["port_name"]
    assert connection["from"]["unit"]
    assert connection["to"]["object_name"]
    transfer = data["transfers"][0]
    assert transfer["from"]["object_id"] == transfer["to"]["object_id"]
    assert transfer["model_kind"]

    empty = client.get(
        "/v1/interfaces", params={"project_id": "PRJ-OTHER"}
    )
    assert empty.status_code == 200
    assert empty.json() == {"ports": [], "connections": [], "transfers": []}


def test_ports_connections_and_stale_detection(tmp_path):
    client = _client(tmp_path)
    wave_out_id, wave_out_rev = _create_port(client, "OBJ-WAVE", "API.WAVE.OUT", "output")
    cin_in_id, cin_in_rev = _create_port(client, "OBJ-CRYO-IN", "API.CIN.IN", "input")

    connection = client.post(
        "/v1/connections",
        json={
            "from_port_revision_id": wave_out_rev,
            "to_port_revision_id": cin_in_rev,
            "note": "API connection",
        },
    )
    assert connection.status_code == 201, connection.text
    connection_id = connection.json()["id"]
    assert connection.json()["status"] == "recorded"

    verified = client.post(f"/v1/connections/{connection_id}/verify")
    assert verified.status_code == 200
    assert verified.json()["status"] == "verified"

    new_revision = client.post(
        f"/v1/ports/{wave_out_id}/revisions",
        json={
            "direction": "output",
            "medium": "microwave",
            "quantity": "voltage",
            "unit": "V",
            "reference_plane": "new API plane",
        },
    )
    assert new_revision.status_code == 201, new_revision.text
    _accept_port(client, new_revision.json()["id"])

    with client.app.state.sessions() as session:
        stored = session.get(Connection, connection_id)
        assert stored is not None
        assert stored.status == "stale"

    stale = client.get(
        "/v1/interfaces/stale", params={"project_id": "PRJ-SQ01"}
    )
    assert stale.status_code == 200, stale.text
    stale_connection = next(
        item for item in stale.json()["connections"] if item["id"] == connection_id
    )
    assert stale_connection["status"] == "stale"
    assert stale_connection["from"]["port_name"] == "API.WAVE.OUT"
    assert stale_connection["to"]["object_id"] == "OBJ-CRYO-IN"

    # Cross-object connection with a different unit is rejected.
    bad_port_id, bad_rev = _create_port(client, "OBJ-CRYO-IN", "API.CIN.BAD", "input", unit="A")
    bad = client.post(
        "/v1/connections",
        json={
            "from_port_revision_id": new_revision.json()["id"],
            "to_port_revision_id": bad_rev,
        },
    )
    assert bad.status_code == 422

    # A transfer must use two ports on one object.
    transfer = client.post(
        "/v1/internal-transfers",
        json={
            "from_port_revision_id": cin_in_rev,
            "to_port_revision_id": new_revision.json()["id"],
            "model_kind": "attenuation_db",
            "value": 20.0,
        },
    )
    assert transfer.status_code == 422


def test_internal_transfer_within_one_object(tmp_path):
    client = _client(tmp_path)
    in_id, in_rev = _create_port(client, "OBJ-WAVE", "API.WAVE.IN", "input")
    out_id, out_rev = _create_port(client, "OBJ-WAVE", "API.WAVE.TRANS_OUT", "output")

    transfer = client.post(
        "/v1/internal-transfers",
        json={
            "from_port_revision_id": in_rev,
            "to_port_revision_id": out_rev,
            "model_kind": "attenuation_db",
            "value": 20.0,
            "uncertainty": 0.5,
        },
    )
    assert transfer.status_code == 201, transfer.text
    transfer_id = transfer.json()["id"]
    assert transfer.json()["status"] == "recorded"
    verified = client.post(f"/v1/internal-transfers/{transfer_id}/verify")
    assert verified.status_code == 200
    assert verified.json()["status"] == "verified"


def _create_contract(client, object_id, name, inputs, outputs):
    response = client.post(
        "/v1/model-contracts",
        json={
            "owner_object_id": object_id,
            "name": name,
            "inputs": inputs,
            "outputs": outputs,
            "solver_method": "test",
            "calibration_status": "uncalibrated",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    _accept_contract(client, body["revision"]["id"])
    detail = client.get(f"/v1/model-contracts/{body['id']}")
    current = detail.json()["contract"]["current_revision_id"]
    assert current
    return body["id"], current


def test_model_contracts_and_delivery_edge_staleness(tmp_path):
    client = _client(tmp_path)
    source_id, source_rev = _create_contract(
        client,
        "OBJ-JJA",
        "API JJ contract",
        [],
        [{"name": "Ic", "unit": "A"}],
    )
    target_id, target_rev = _create_contract(
        client,
        "OBJ-SQUID",
        "API SQUID contract",
        [{"name": "Ic", "unit": "A"}],
        [{"name": "EJ_eff", "unit": "GHz"}],
    )

    edge = client.post(
        "/v1/delivery-edges",
        json={
            "from_contract_revision_id": source_rev,
            "to_contract_revision_id": target_rev,
            "condition": {"flux_phi0": 0.5},
        },
    )
    assert edge.status_code == 201, edge.text
    edge_id = edge.json()["id"]
    assert edge.json()["status"] == "recorded"
    verified = client.post(f"/v1/delivery-edges/{edge_id}/verify")
    assert verified.status_code == 200
    assert verified.json()["status"] == "verified"

    new_revision = client.post(
        f"/v1/model-contracts/{source_id}/revisions",
        json={
            "inputs": [],
            "outputs": [{"name": "Ic", "unit": "A", "value": 1.2e-5}],
            "solver_method": "test-v2",
            "calibration_status": "partial",
        },
    )
    assert new_revision.status_code == 201, new_revision.text
    _accept_contract(client, new_revision.json()["id"])

    with client.app.state.sessions() as session:
        stored = session.get(DeliveryEdge, edge_id)
        assert stored is not None
        assert stored.status == "stale"

    # A delivery edge may not reference a superseded revision.
    bad_edge = client.post(
        "/v1/delivery-edges",
        json={
            "from_contract_revision_id": source_rev,
            "to_contract_revision_id": target_rev,
        },
    )
    assert bad_edge.status_code == 422

    detail = client.get(f"/v1/model-contracts/{source_id}")
    assert detail.status_code == 200
    assert len(detail.json()["revisions"]) == 2
    assert detail.json()["revisions"][0]["status"] == "superseded"
    assert detail.json()["revisions"][1]["status"] == "current"
