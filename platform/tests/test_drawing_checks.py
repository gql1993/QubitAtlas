"""Prechecks use an isolated project and a synthetic, digest-bound form 08."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2 import drawing_checks, drawing_guide, models as m, seed
from app.v2.api import create_v2_app

URL = "/v1/objects/OBJ-Q1/drawing-checks"
PROJECT = {"project_id": "PRJ-SQ01"}
REV = "OREV-OBJ-Q1"
FIRST = {**PROJECT, "revision_id": REV, "check_id": "CK-01", "previous_id": None,
         "result": "missing", "note": "  待提供控制文件  "}


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / "reference"
    root.mkdir()
    data = ("检查ID,用途,类别,检查内容\r\nCK-01,通用,示例,对照控制文件\r\nCK-02,设计,示例,核对版本\r\n"
            ).encode("utf-8-sig")
    (root / "form-08.csv").write_bytes(data)
    catalog = json.dumps({"form-08": {"group": "form", "title": "合成测试", "filename": "test.csv",
                                     "bytes": len(data), "sha256": sha256(data).hexdigest()}}).encode()
    (root / "catalog.json").write_bytes(catalog)
    monkeypatch.setattr(drawing_guide, "ROOT", root)
    monkeypatch.setattr(drawing_guide, "CATALOG_SHA256", sha256(catalog).hexdigest())
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "author": {"principal_id": "USR-ARCH", "roles": ["architect"]},
        "review": {"principal_id": "USR-REVIEWER", "roles": ["reviewer"]},
        "engineer": {"principal_id": "NEW-TEST", "roles": ["test_engineer"]},
    }))
    app = create_v2_app(f"sqlite:///{(tmp_path/'checks.db').as_posix()}", data_dir=tmp_path)
    try:
        with app.state.sessions() as db:
            seed.seed_golden_cases(db)
        with TestClient(app, headers={"Authorization": "Bearer author"}) as c:
            yield c
    finally:
        app.state.engine.dispose()


def read(c, **extra):
    r = c.get(URL, params={**PROJECT, **extra})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def post(c, status=201, **changes):
    r = c.post(URL, json={**FIRST, **changes})
    assert r.status_code == status, r.text
    return r.json()


def test_precheck_never_releases_and_preserves_each_result(client):
    before = read(client)
    assert before["can_edit"] and before["revision_id"] == REV and before["items"] == []
    one = post(client)
    assert one["note"] == "待提供控制文件" and one["actor_id"] == "USR-ARCH"
    assert one["result"] == "missing" and one["definition"]["item"] == "对照控制文件"
    assert one["created_at"].endswith(("+00:00", "Z"))
    client.headers["Authorization"] = "Bearer engineer"
    two = post(client, result="fail", note="附件版本不符", previous_id=one["id"])
    three = post(client, result="na", note="无替代修订", check_id="CK-02")
    four = post(client, result="pass", note="附件 A 及摘要已复核", previous_id=two["id"])
    assert four["actor_id"] == "NEW-TEST"
    doc = read(client)
    assert doc["history"] == [four, three, two, one]
    assert doc["items"] == [four, three]
    with client.app.state.sessions() as db:
        reviews = db.scalars(select(m.ReviewRecord).where(
            m.ReviewRecord.entity_type == drawing_checks.ENTITY)).all()
        assert len(reviews) == 4 and all(r.decision == "return" for r in reviews)
        assert all(r.entity_id == REV and r.checks["precheck_only"] for r in reviews)
        check = db.scalar(select(m.CheckItem).where(m.CheckItem.review_id == one["id"]))
        assert check.result == "fail" and check.details["reported_result"] == "missing"
        events = db.scalars(select(m.AuditEvent).where(m.AuditEvent.action == "record_drawing_precheck")).all()
        assert {e.metadata_["review_id"] for e in events} == {r.id for r in reviews}
        assert db.get(m.Object, "OBJ-Q1").current_revision_id == REV
        assert db.get(m.ObjectRevision, REV).reviewed_by is None


def test_invalid_inputs_and_history_still_readable_without_guide(client):
    for change in ({"note": " \t "}, {"note": "x\x00"}, {"result": "approve"}, {"check_id": "CK-99"},
                   {"reviewer": "USR-REVIEWER"}, {"previous_id": ""}):
        post(client, 422, **change)
    assert client.post(URL, json={k:v for k, v in FIRST.items() if k != "previous_id"}).status_code == 422
    first = post(client)
    post(client, 409)
    post(client, 409, check_id="CK-02", previous_id=first["id"])
    post(client, 409, revision_id="OREV-OBJ-JJA")
    post(client, 404, project_id="OTHER")
    assert client.get(URL, params={"project_id": "OTHER"}).status_code == 404
    assert client.get(URL, params={**PROJECT, "revision_id":"OREV-OBJ-JJA"}).status_code == 404
    (drawing_guide.ROOT / "form-08.csv").write_bytes(b"changed")
    post(client, 503, previous_id=first["id"])
    assert not read(client)["can_edit"]
    (drawing_guide.ROOT / "catalog.json").unlink()
    post(client, 503, previous_id=first["id"])
    after = read(client)
    assert not after["can_edit"] and not after["checklist_available"]
    assert after["history"] == after["items"] == [first]


def test_current_revision_and_read_only_history(client):
    first = post(client)
    with client.app.state.sessions() as db:
        db.get(m.ObjectRevision, REV).status = "superseded"
        db.add(m.ObjectRevision(id="NEWREV", object_id="OBJ-Q1", revision_no=2, status="current",
                                name="unit-test", created_by="USR-SYSTEM"))
        db.get(m.Object, "OBJ-Q1").current_revision_id = "NEWREV"
        db.commit()
    assert not read(client)["items"] and not read(client)["history"]
    old = read(client, revision_id=REV)
    assert old["items"] == [first] and not old["can_edit"]
    post(client, 409, previous_id=first["id"])
    post(client, 409, revision_id="NEWREV", previous_id=first["id"])
    second = post(client, revision_id="NEWREV")
    assert read(client)["history"] == [second]
    with client.app.state.sessions() as db:
        db.get(m.Object, "OBJ-Q1").lifecycle_status = "deprecated"
        db.commit()
    assert not read(client)["can_edit"]
    post(client, 409, revision_id="NEWREV", previous_id=second["id"])


def test_project_access_and_disabled_or_revoked_accounts(client):
    client.headers.pop("Authorization")
    assert client.get(URL, params=PROJECT).status_code == 401
    post(client, 401)
    client.headers["Authorization"] = "Bearer review"
    assert not read(client)["can_edit"]
    post(client, 403)
    client.headers["Authorization"] = "Bearer author"
    with client.app.state.sessions() as db:
        db.add(m.RoleAssignment(id="grant", principal_id="USR-ARCH", role_id="architect",
                                granted_by="USR-SYSTEM", **PROJECT))
        db.commit()
    assert read(client)["can_edit"]
    with client.app.state.sessions() as db:
        db.get(m.RoleAssignment, "grant").revoked_at = datetime.now(timezone.utc)
        db.get(m.Principal, "USR-REVIEWER").status = "disabled"
        db.commit()
    for token in ("author", "review"):
        client.headers["Authorization"] = "Bearer " + token
        assert client.get(URL, params=PROJECT).status_code == 403
        post(client, 403)


def test_concurrent_first_entry_and_update_cannot_fork(client):
    previous = None
    for _ in range(2):
        def submit(value):
            return client.post(URL, json={**FIRST, "note":value, "previous_id":previous}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(submit, ("A", "B"))) == [201, 409]
        previous = read(client)["items"][0]["id"]
    log = read(client)
    assert len(log["items"]) == 1 and len(log["history"]) == 2
    assert log["history"][0]["previous_id"] == log["history"][1]["id"]
