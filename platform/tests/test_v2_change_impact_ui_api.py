"""Change-request list and assessment listing endpoints for the impact workbench."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "change_impact.db"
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


def test_change_request_list_and_assessment_lifecycle(tmp_path):
    client = _client(tmp_path)
    requirement = client.post(
        "/v1/requirements",
        json={
            "id": "REQ-IMP-001",
            "project_id": "PRJ-SQ01",
            "owner_object_id": "OBJ-Q1",
            "title": "影响分析需求",
        },
    )
    assert requirement.status_code == 201, requirement.text

    created = client.post(
        "/v1/change-requests",
        json={
            "project_id": "PRJ-SQ01",
            "change_type": "requirement",
            "entity_type": "requirement",
            "entity_id": "REQ-IMP-001",
            "scope": "target_range",
            "reason": "验收目标调整",
        },
    )
    assert created.status_code == 201, created.text
    change_id = created.json()["id"]

    listed = client.get(
        "/v1/change-requests", params={"project_id": "PRJ-SQ01"}
    )
    assert listed.status_code == 200
    assert any(item["id"] == change_id for item in listed.json()["items"])
    assert client.get(
        "/v1/change-requests", params={"project_id": "PRJ-OTHER"}
    ).json()["items"] == []

    detail = client.get(f"/v1/change-requests/{change_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "draft"

    impact = client.post(
        f"/v1/change-requests/{change_id}/impact",
        json={
            "field_diff": {
                "target_min": {"old": 4.0, "new": 4.5, "unit": "GHz"}
            }
        },
    )
    assert impact.status_code == 201, impact.text
    assessment = impact.json()
    assert assessment["status"] == "calculated"
    assert [item["target_id"] for item in assessment["items"]] == [
        "REQ-IMP-001"
    ]
    assert assessment["items"][0]["classification"] == "review"
    assert assessment["items"][0]["causal_path"]

    assessments = client.get(
        "/v1/impact-assessments", params={"change_id": change_id}
    )
    assert assessments.status_code == 200, assessments.text
    assert [item["id"] for item in assessments.json()["items"]] == [
        assessment["id"]
    ]

    confirmed = client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "影响范围确认"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert all(item["confirmed"] for item in confirmed.json()["items"])

    refreshed = client.get(
        "/v1/impact-assessments", params={"change_id": change_id}
    ).json()["items"]
    assert refreshed[0]["status"] == "confirmed"
    assert refreshed[0]["confirmed_by"]

    item = confirmed.json()["items"][0]
    override = client.post(
        f"/v1/impact-items/{item['id']}/override",
        json={"classification": "valid", "note": "人工确认无需重算"},
    )
    assert override.status_code == 200, override.text
    overridden = override.json()
    assert overridden["classification"] == "valid"
    assert overridden["original_classification"] == "review"
    assert overridden["overridden_by"] == refreshed[0]["confirmed_by"]
    assert overridden["override_note"] == "人工确认无需重算"
    assert client.post(
        f"/v1/impact-items/{item['id']}/override",
        json={"classification": "valid"},
    ).status_code == 422
    assert client.post(
        "/v1/impact-items/IMP-MISSING/override",
        json={"classification": "valid", "note": "missing"},
    ).status_code == 404

    audit = client.get(
        "/v1/audit-events",
        params={"action": "confirm_impact", "entity_id": assessment["id"]},
    )
    assert audit.status_code == 200, audit.text
    events = audit.json()["items"]
    assert events and events[0]["entity_id"] == assessment["id"]
    assert events[0]["actor_id"] == refreshed[0]["confirmed_by"]
    override_events = client.get(
        "/v1/audit-events",
        params={"action": "override_impact_item", "entity_id": item["id"]},
    ).json()["items"]
    assert override_events and "review->valid" in override_events[0]["reason"]

    assert client.get(
        "/v1/impact-assessments", params={"change_id": "CHG-MISSING"}
    ).json()["items"] == []
