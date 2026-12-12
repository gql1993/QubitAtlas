"""Tests for external design delivery upload and semantic validation."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "delivery.db"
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


def _create_delivery(client):
    response = client.post(
        "/v1/design-deliveries",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-JJA",
            "name": "API JJ 交付",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(client, delivery_id, external_revision="A", layer_ok=True):
    layer_table = {"layers": [{"number": 1, "purpose": "JJ", "polarity": "positive"}]}
    port_list = {"ports": [{"name": "JJ_A", "direction": "input"}]}
    return client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": external_revision,
            "exported_at": "2026-12-11T02:00:00Z",
            "responsible": "chip team",
            "units": "mm",
            "topcell": "SQ01_TOP",
            "layer_table": json.dumps(layer_table if layer_ok else {}),
            "port_list": json.dumps(port_list),
            "diff_note": "test delivery",
        },
        files=[
            ("files", ("sq01.gds", b"GDSII test bytes", "application/octet-stream")),
            ("files", ("jj.dwg", b"DWG test bytes", "application/acad")),
        ],
    )


def test_design_delivery_upload_and_accept(tmp_path):
    client = _client(tmp_path)
    delivery_id = _create_delivery(client)

    uploaded = _upload(client, delivery_id)
    assert uploaded.status_code == 201, uploaded.text
    revision = uploaded.json()
    assert revision["revision_no"] == 1
    assert revision["status"] == "candidate"
    assert len(revision["files"]) == 2
    assert {item["role"] for item in revision["files"]} == {"gds", "dwg"}
    revision_id = revision["id"]

    checks = {
        "source": "pass",
        "units": "pass",
        "layers": "pass",
        "topcell": "pass",
        "ports": "pass",
        "diff": "pass",
    }
    validated = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/validate",
        json={"decision": "accept", "checks": checks, "note": "核验通过"},
    )
    assert validated.status_code == 201, validated.text
    assert validated.json()["delivery_status"] == "verified"

    detail = client.get(f"/v1/design-deliveries/{delivery_id}")
    assert detail.status_code == 200
    assert detail.json()["delivery"]["current_revision_id"] == revision_id
    assert detail.json()["delivery"]["status"] == "verified"
    assert len(detail.json()["revisions"][0]["files"]) == 2

    stored_checks = client.get(
        f"/v1/design-delivery-revisions/{revision_id}/checks"
    )
    assert stored_checks.status_code == 200, stored_checks.text
    reviews = stored_checks.json()["reviews"]
    assert len(reviews) == 1
    assert reviews[0]["decision"] == "accept"
    assert reviews[0]["note"] == "核验通过"
    assert reviews[0]["checks"] == checks
    assert {
        item["code"] for item in reviews[0]["items"]
    } == set(checks)
    assert client.get(
        "/v1/design-delivery-revisions/DREV-MISSING/checks"
    ).status_code == 404


def test_design_delivery_partial_checks_and_reject(tmp_path):
    client = _client(tmp_path)
    delivery_id = _create_delivery(client)
    first = _upload(client, delivery_id).json()

    # Missing GDS/TOPCELL can be accepted with explicit fail/na checks, but the
    # failure is preserved in check_items for downstream gating.
    partial = client.post(
        f"/v1/design-delivery-revisions/{first['id']}/validate",
        json={
            "decision": "accept",
            "checks": {
                "source": "pass",
                "units": "pass",
                "layers": "fail",
                "topcell": "na",
                "ports": "na",
                "diff": "pass",
            },
            "note": "缺 GDS 层表，仅接受 DWG/PDF 草案",
        },
    )
    assert partial.status_code == 201, partial.text
    assert partial.json()["delivery_status"] == "verified"

    second = _upload(client, delivery_id, external_revision="B").json()
    rejected = client.post(
        f"/v1/design-delivery-revisions/{second['id']}/validate",
        json={
            "decision": "reject",
            "checks": {
                "source": "fail",
                "units": "na",
                "layers": "na",
                "topcell": "na",
                "ports": "na",
                "diff": "fail",
            },
            "note": "来源与差异不通过",
        },
    )
    assert rejected.status_code == 201, rejected.text
    assert rejected.json()["revision_status"] == "rejected"

    detail = client.get(f"/v1/design-deliveries/{delivery_id}")
    assert detail.json()["delivery"]["current_revision_id"] == first["id"]
    assert [item["status"] for item in detail.json()["revisions"]] == [
        "verified",
        "rejected",
    ]


def test_design_delivery_validation_rules(tmp_path):
    client = _client(tmp_path)
    delivery_id = _create_delivery(client)

    bad_json = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={"external_revision": "BAD", "layer_table": "{not json"},
        files=[("files", ("bad.gds", b"x", "application/octet-stream"))],
    )
    assert bad_json.status_code == 422

    revision = _upload(client, delivery_id).json()
    missing_checks = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/validate",
        json={"decision": "accept", "checks": {"source": "pass"}},
    )
    assert missing_checks.status_code == 422

    source_fail = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/validate",
        json={
            "decision": "accept",
            "checks": {
                "source": "fail",
                "units": "pass",
                "layers": "pass",
                "topcell": "pass",
                "ports": "pass",
                "diff": "pass",
            },
        },
    )
    assert source_fail.status_code == 422
