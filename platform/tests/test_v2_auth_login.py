"""Local login, signed bearer tokens and LDAP group mapping."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.auth import (
    hash_password,
    issue_token,
    roles_from_groups,
    verify_password,
)
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path, monkeypatch, users):
    db_path = tmp_path / "auth_login.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as session:
        seed_golden_cases(session)
    engine.dispose()

    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", "{}")
    monkeypatch.setenv("PLATFORM_V2_TOKEN_SECRET", "test-secret")
    monkeypatch.setenv("PLATFORM_V2_USERS", json.dumps(users))
    monkeypatch.delenv("PLATFORM_V2_LDAP_URL", raising=False)

    app = create_v2_app(
        database_url=f"sqlite:///{db_path.as_posix()}",
        auto_create=False,
        data_dir=tmp_path / "data",
    )
    return TestClient(app)


def _login(client, username, password):
    return client.post(
        "/v1/auth/login",
        json={"username": username, "password": password},
    )


def test_login_issues_signed_token_with_role_gate(tmp_path, monkeypatch):
    users = {
        "alice": {
            "principal_id": "USR-ALICE",
            "roles": ["reviewer"],
            "password_hash": hash_password("s3cret"),
        },
        "bob": {
            "principal_id": "USR-BOB",
            "roles": ["architect"],
            "password_hash": hash_password("b0b-pass"),
        },
    }
    client = _client(tmp_path, monkeypatch, users)

    assert _login(client, "alice", "wrong").status_code == 401
    assert _login(client, "nobody", "s3cret").status_code == 401

    response = _login(client, "alice", "s3cret")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["token_type"] == "bearer"
    assert data["principal_id"] == "USR-ALICE"
    assert data["roles"] == ["reviewer"]
    assert data["access_token"].startswith("v2.")
    assert data["expires_in"] >= 60

    headers = {"Authorization": f"Bearer {data['access_token']}"}
    me = client.get("/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == {
        "principal_id": "USR-ALICE",
        "roles": ["reviewer"],
        "authenticated": True,
    }
    assert client.get("/v1/audit-events", headers=headers).status_code == 200
    assert client.get("/v1/audit-events").status_code == 401

    revision = client.post(
        "/v1/objects/OBJ-Q1/revisions",
        json={"name": "登录用户修订", "summary": "auth login"},
    )
    assert revision.status_code == 201, revision.text
    review = client.post(
        f"/v1/object-revisions/{revision.json()['id']}/review",
        json={"decision": "accept", "note": "登录用户核验"},
        headers=headers,
    )
    assert review.status_code == 201, review.text
    assert review.json()["revision_status"] == "current"

    bob = _login(client, "bob", "b0b-pass").json()
    bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}
    assert client.get("/v1/audit-events", headers=bob_headers).status_code == 403
    assert client.get("/v1/auth/me", headers=bob_headers).status_code == 200

    token = data["access_token"]
    tampered = token[:-1] + ("A" if not token.endswith("A") else "B")
    assert (
        client.get(
            "/v1/auth/me",
            headers={"Authorization": f"Bearer {tampered}"},
        ).status_code
        == 401
    )

    expired = issue_token("USR-ALICE", ["reviewer"], ttl_seconds=-5)
    assert (
        client.get(
            "/v1/auth/me",
            headers={"Authorization": f"Bearer {expired}"},
        ).status_code
        == 401
    )

    monkeypatch.setenv(
        "PLATFORM_V2_TOKENS",
        json.dumps(
            {"service-token": {"principal_id": "USR-SVC", "roles": ["reviewer"]}}
        ),
    )
    service = client.get(
        "/v1/auth/me",
        headers={"Authorization": "Bearer service-token"},
    )
    assert service.status_code == 200
    assert service.json()["principal_id"] == "USR-SVC"


def test_login_without_backend_returns_503(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, {})
    response = _login(client, "alice", "s3cret")
    assert response.status_code == 503
    assert "no identity backend" in response.json()["detail"]


def test_password_hash_roundtrip():
    encoded = hash_password("p@ssw0rd")
    assert encoded.startswith("pbkdf2_sha256$")
    assert verify_password("p@ssw0rd", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("p@ssw0rd", "not-a-hash")


def test_ldap_group_role_mapping():
    groups = [
        "CN=Quantum-Reviewers,OU=Groups,DC=example,DC=org",
        "cn=architects,ou=groups,dc=example,dc=org",
        "CN=Everyone,OU=Groups,DC=example,DC=org",
    ]
    mapping = {
        "Quantum-Reviewers": ["reviewer"],
        "cn=architects": ["architect"],
        "CN=Everyone,OU=Groups,DC=example,DC=org": ["test_engineer"],
    }
    assert roles_from_groups(groups, mapping) == {
        "reviewer",
        "architect",
        "test_engineer",
    }
    assert roles_from_groups([], mapping) == frozenset()
