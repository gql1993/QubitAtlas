"""Test recipe creation, revision and review APIs."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "recipes.db"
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


def test_test_recipe_lifecycle(tmp_path):
    client = _client(tmp_path)
    created = client.post(
        "/v1/test-recipes",
        json={
            "id": "RCP-API-001",
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-WAVE",
            "name": "API Rabi 配方",
            "kind": "rabi",
            "content": {"steps": [{"name": "drive", "duration_ns": 200}]},
            "drawing_revision_id": "REV-TEST-D-001-A",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "active"
    assert body["revision"]["status"] == "candidate"
    assert body["candidate_revision_id"] == body["revision"]["id"]
    first_revision_id = body["candidate_revision_id"]

    listed = client.get(
        "/v1/test-recipes", params={"project_id": "PRJ-SQ01"}
    )
    assert listed.status_code == 200
    assert "RCP-API-001" in {
        item["id"] for item in listed.json()["items"]
    }

    reviewed = client.post(
        f"/v1/test-recipe-revisions/{first_revision_id}/review",
        json={"decision": "accept", "note": "配方确认"},
    )
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["revision_status"] == "current"
    assert (
        reviewed.json()["recipe_current_revision_id"] == first_revision_id
    )

    second = client.post(
        "/v1/test-recipes/RCP-API-001/revisions",
        json={
            "content": {"steps": [{"name": "drive", "duration_ns": 300}]},
            "drawing_revision_id": "REV-TEST-D-001-A",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["revision_no"] == 2
    accepted_second = client.post(
        f"/v1/test-recipe-revisions/{second.json()['id']}/review",
        json={"decision": "accept"},
    )
    assert accepted_second.status_code == 201

    detail = client.get("/v1/test-recipes/RCP-API-001")
    assert detail.status_code == 200
    assert [item["status"] for item in detail.json()["revisions"]] == [
        "superseded",
        "current",
    ]
    assert (
        detail.json()["recipe"]["current_revision_id"] == second.json()["id"]
    )

    third = client.post(
        "/v1/test-recipes/RCP-API-001/revisions",
        json={"content": {"steps": []}},
    )
    rejected = client.post(
        f"/v1/test-recipe-revisions/{third.json()['id']}/review",
        json={"decision": "reject", "note": "不采用"},
    )
    assert rejected.status_code == 201
    assert rejected.json()["revision_status"] == "rejected"
    assert (
        rejected.json()["recipe_current_revision_id"] == second.json()["id"]
    )

    assert client.post(
        "/v1/test-recipes",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-MISSING",
            "name": "无效配方",
            "kind": "rabi",
        },
    ).status_code == 422
    assert client.post(
        "/v1/test-recipes",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-WAVE",
            "name": "无效图纸配方",
            "kind": "rabi",
            "drawing_revision_id": "REV-MISSING",
        },
    ).status_code == 422
    assert client.get("/v1/test-recipes/RCP-MISSING").status_code == 404
