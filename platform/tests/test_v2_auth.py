"""Bearer-token authentication and reviewer/admin role gates."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import AuditEvent, Base
from app.v2.seed import seed_golden_cases


REVIEWER_TOKEN = "reviewer-token"
ARCHITECT_TOKEN = "architect-token"
ADMIN_TOKEN = "admin-token"


def _client(tmp_path, monkeypatch):
    db_path = tmp_path / "auth.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as session:
        data = seed_golden_cases(session)
    engine.dispose()

    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv(
        "PLATFORM_V2_TOKENS",
        json.dumps(
            {
                REVIEWER_TOKEN: {
                    "principal_id": "USR-REVIEWER",
                    "roles": ["reviewer"],
                },
                ARCHITECT_TOKEN: {
                    "principal_id": "USR-ARCH",
                    "roles": ["architect"],
                },
                ADMIN_TOKEN: {
                    "principal_id": "USR-SYSTEM",
                    "roles": ["admin"],
                },
            }
        ),
    )
    app = create_v2_app(
        database_url=f"sqlite:///{db_path.as_posix()}",
        auto_create=False,
        data_dir=tmp_path / "data",
    )
    return TestClient(app), data


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _release_with_pdf(client):
    baseline = client.post(
        "/v1/input-baselines",
        json={
            "project_id": "PRJ-SQ01",
            "configuration_id": "CFG-SQ01-DESIGN",
            "state": "design",
            "items": [
                {
                    "entity_type": "drawing",
                    "entity_id": "DWG-TEST-D-001",
                    "revision_id": "REV-TEST-D-001-A",
                }
            ],
        },
    ).json()
    client.post(f"/v1/input-baselines/{baseline['id']}/freeze")
    release = client.post(
        "/v1/drawing-releases",
        json={
            "drawing_id": "DWG-TEST-D-001",
            "source_revision_id": "REV-TEST-D-001-A",
            "input_baseline_id": baseline["id"],
        },
    ).json()
    client.post(
        f"/v1/drawing-releases/{release['id']}/pdf",
        files={"file": ("auth.pdf", b"%PDF-1.4 auth test", "application/pdf")},
    )
    return release["id"]


def test_publish_requires_reviewer_role(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    release_id = _release_with_pdf(client)

    anonymous = client.post(f"/v1/drawing-releases/{release_id}/publish")
    assert anonymous.status_code == 401

    wrong_role = client.post(
        f"/v1/drawing-releases/{release_id}/publish",
        headers=_headers(ARCHITECT_TOKEN),
    )
    assert wrong_role.status_code == 403

    published = client.post(
        f"/v1/drawing-releases/{release_id}/publish",
        headers=_headers(REVIEWER_TOKEN),
    )
    assert published.status_code == 200, published.text
    assert published.json()["approved_by"] == "USR-REVIEWER"

    with client.app.state.sessions() as session:
        event = session.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "publish_drawing_release",
                AuditEvent.entity_id == release_id,
            )
        )
        assert event is not None
        assert event.actor_id == "USR-REVIEWER"

    assert client.post(
        f"/v1/drawing-releases/{release_id}/withdraw",
        json={"note": "anonymous"},
    ).status_code == 401
    assert client.post(
        f"/v1/drawing-releases/{release_id}/withdraw",
        json={"note": "architect"},
        headers=_headers(ARCHITECT_TOKEN),
    ).status_code == 403
    withdrawn = client.post(
        f"/v1/drawing-releases/{release_id}/withdraw",
        json={"note": "发布后发现单位错误"},
        headers=_headers(REVIEWER_TOKEN),
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "withdrawn"
    with client.app.state.sessions() as session:
        event = session.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "withdraw_drawing_release",
                AuditEvent.entity_id == release_id,
            )
        )
        assert event is not None
        assert event.reason == "发布后发现单位错误"


def test_impact_confirmation_requires_reviewer_role(tmp_path, monkeypatch):
    client, data = _client(tmp_path, monkeypatch)
    case = next(item for item in data["cases"] if item["id"] == "G1")
    assessment = client.post(
        f"/v1/change-requests/{case['change']['id']}/impact",
        json={"field_diff": case["change"]["field_diff"]},
    ).json()

    assert client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "no token"},
    ).status_code == 401
    assert client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "architect"},
        headers=_headers(ARCHITECT_TOKEN),
    ).status_code == 403

    confirmed = client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "reviewer"},
        headers=_headers(REVIEWER_TOKEN),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["confirmed_by"] == "USR-REVIEWER"


def test_audit_query_requires_reviewer(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    assert client.get("/v1/audit-events").status_code == 401
    assert (
        client.get(
            "/v1/audit-events", headers=_headers(ARCHITECT_TOKEN)
        ).status_code
        == 403
    )
    response = client.get(
        "/v1/audit-events",
        params={"limit": 2000},
        headers=_headers(REVIEWER_TOKEN),
    )
    assert response.status_code == 200, response.text
    assert isinstance(response.json()["items"], list)
    assert (
        client.get(
            "/v1/audit-events", headers=_headers(ADMIN_TOKEN)
        ).status_code
        == 200
    )


def test_provenance_coverage_requires_reviewer(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    assert client.get("/v1/provenance/coverage").status_code == 401
    assert (
        client.get(
            "/v1/provenance/coverage", headers=_headers(ARCHITECT_TOKEN)
        ).status_code
        == 403
    )
    for token in (REVIEWER_TOKEN, ADMIN_TOKEN):
        response = client.get(
            "/v1/provenance/coverage", headers=_headers(token)
        )
        assert response.status_code == 200, response.text
        assert response.json()["coverage"] is None


def test_tool_registration_requires_admin(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    payload = {
        "name": "Auth CAD",
        "version": "1.0",
        "input_schema": "drawing-v1",
        "output_schema": "pdf-v1",
        "capabilities": ["dwg-to-pdf"],
    }
    assert client.post("/v1/tools", json=payload).status_code == 401
    assert client.post(
        "/v1/tools", json=payload, headers=_headers(ARCHITECT_TOKEN)
    ).status_code == 403
    created = client.post(
        "/v1/tools", json=payload, headers=_headers(ADMIN_TOKEN)
    )
    assert created.status_code == 201, created.text
