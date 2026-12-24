"""Material API checks on disposable databases; no workshop or uploaded data required."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.v2 import models as m
from app.v2.material_api import router
from app.v2.seed import seed_golden_cases
from scripts.check_v2_audit import MATERIAL_TABLES, inspect as inspect_copy

PLATFORM = Path(__file__).resolve().parents[1]
URL = "/v1/objects/OBJ-JJA/materials"
REVISION = "OREV-OBJ-JJA"
USE = {
    "revision_id": REVISION, "material": "材料甲", "spec_no": "TEST-M01", "grade": "G1",
    "process_no": "TEST-P01", "process": "试验工序", "position": "底层", "layer_order": 1,
    "batch_no": "TEST-B01", "sample_id": "SMP-TEST-CHIP", "witness": "TEST-W01",
    "source": "临时库测试凭据", "inspection_status": "received", "note": "接收不代表通过",
}


def _seed_other_project(session):
    session.add(m.Project(id="OTHER", code="OTHER", name="隔离项目"))
    session.flush()
    session.add(m.Configuration(id="CFG-OTHER", project_id="OTHER", name="设计", state="design"))
    session.flush()
    session.add(m.Object(id="OBJ-OTHER", name="另一个项目的对象", project_id="OTHER",
        level=0, kind="样件", lifecycle_status="active",
        configuration_id="CFG-OTHER", current_revision_id="OREV-OTHER"))
    session.flush()
    session.add_all([
        m.ObjectRevision(id="OREV-OTHER", object_id="OBJ-OTHER", revision_no=1,
            name="其他", created_by="USR-SYSTEM", status="current"),
        m.Sample(id="SMP-OTHER", project_id="OTHER", object_id="OBJ-OTHER", serial_number="OTHER-01"),
        m.Sample(id="SMP-TEST-CHIP", project_id="PRJ-SQ01", object_id="OBJ-CHIP", serial_number="CHIP-01"),
        m.Sample(id="SMP-PEER", project_id="PRJ-SQ01", object_id="OBJ-JJB", serial_number="PEER-01"),
        m.Sample(id="SMP-RETIRED", project_id="PRJ-SQ01", object_id="OBJ-JJA",
                 serial_number="OLD-01", status="retired"),
    ])
    session.commit()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("PLATFORM_V2_AUTH_REQUIRED", raising=False)
    monkeypatch.delenv("PLATFORM_V2_TOKENS", raising=False)
    engine = create_engine("sqlite:///" + (tmp_path/"test.db").as_posix(),
                           connect_args={"check_same_thread": False})
    m.Base.metadata.create_all(engine)
    app = FastAPI()
    app.state.sessions = sessionmaker(engine, expire_on_commit=False)
    app.include_router(router)
    with app.state.sessions() as session:
        seed_golden_cases(session)
        _seed_other_project(session)
    with TestClient(app) as c:
        yield c
    engine.dispose()


def post(c, data, code=201, url=URL):
    response = c.post(url, json=data)
    assert response.status_code == code, response.text
    return response.json()


def test_optional_material_fields_and_cross_object_catalogue(client):
    c = client
    empty = c.get(URL)
    assert empty.status_code == 200 and empty.headers["cache-control"] == "no-store"
    body = empty.json()
    assert body["revision_id"] == REVISION and body["can_edit"]
    for key in ("items", "history", "specifications", "processes", "batches"):
        assert body[key] == []
    assert [s["id"] for s in body["samples"]] == ["SMP-TEST-CHIP"]
    first = post(c, USE)
    simple = post(c, {"revision_id": REVISION, "material": "  材料乙  ", "layer_order": 0, "grade": " "})
    assert simple["material"] == "材料乙" and simple["grade"] is None
    assert simple["inspection_status"] == "unverified"
    assert simple["batch_id"] is None and simple["source"] is None
    assert [entry["id"] for entry in c.get(URL).json()["items"]] == [simple["id"], first["id"]]
    url = URL.replace("JJA", "JJB")
    reuse = post(c, {"revision_id": "OREV-OBJ-JJB", "spec_no": "TEST-M01", "process_no": "TEST-P01",
                     "batch_no": "TEST-B01"}, url=url)
    assert all(reuse[key] == first[key] for key in (
        "material", "spec_id", "grade", "process_id", "process", "batch_id", "batch_no"))
    assert reuse["sample_id"] is None and reuse["source"] is None
    assert reuse["inspection_status"] == "unverified"
    assert c.get(url).json()["items"] == [reuse]
    assert len(c.get(URL).json()["batches"]) == 1
    assert len(c.get(URL).json()["processes"]) == 1


def test_project_boundaries_sample_linkage_reject_false_approval_and_rollback(client):
    c = client
    first = post(c, USE)
    for changes, code in [
        ({"material": "错误名称"}, 409), ({"grade": "错误牌号"}, 409),
        ({"spec_no": "WOULD-ROLLBACK", "process": "同号不同工序"}, 409),
        ({"sample_id": "SMP-PEER"}, 422), ({"sample_id": "SMP-OTHER"}, 422),
        ({"sample_id": "SMP-SQ01-A01"}, 422),
        ({"sample_id": "SMP-RETIRED"}, 422), ({"revision_id": "OREV-OBJ-JJB"}, 422),
        ({"project_id": "OTHER"}, 404), ({"source": " "}, 422),
        ({"inspection_status": "approved"}, 422), ({"inspection_status": "passed"}, 422),
        ({"actor_id": "fake"}, 422), ({"layer_order": True}, 422), ({"layer_order": -1}, 422),
    ]:
        post(c, {**USE, **changes}, code)
    other = "/v1/objects/OBJ-OTHER/materials"
    assert c.get(other).json()["specifications"] == []
    assert c.get(URL, params={"project_id": "OTHER"}).status_code == 404
    post(c, {"revision_id": "OREV-OTHER", "spec_no": "TEST-M01"}, 422, other)
    independent = post(c, {"revision_id": "OREV-OTHER", "spec_no": "TEST-M01", "material": "材料丙"}, url=other)
    assert independent["spec_id"] != first["spec_id"]
    view = c.get(URL).json()
    assert len(view["specifications"]) == 1 and view["items"] == [first]
    assert view["history"] == [first]


def test_correction_and_withdrawal_keep_revision_evidence_and_audit(client):
    c = client
    first = post(c, USE)
    correction = {**USE, "action": "correct", "supersedes_id": first["id"],
                  "batch_no": "TEST-B02", "inspection_status": "failed"}
    post(c, correction, 422)
    correction["reason"] = "更正批号"
    second = post(c, correction)
    assert second["batch_id"] != first["batch_id"]
    assert second["inspection_status"] == "failed"
    post(c, correction, 409)
    assert c.get(URL).json()["items"] == [second]
    withdrawal = {"action": "withdraw", "supersedes_id": second["id"], "revision_id": REVISION, "reason": "撤回"}
    post(c, {**withdrawal, "revision_id": "OREV-OBJ-JJB"}, 422, URL.replace("JJA", "JJB"))
    post(c, {**withdrawal, "source": "伪造新来源"}, 422)
    third = post(c, withdrawal)
    assert third["status"] == "withdrawn" and third["batch_no"] == "TEST-B02"
    post(c, withdrawal, 409)
    post(c, {**withdrawal, "supersedes_id": third["id"]}, 409)
    view = c.get(URL).json()
    assert view["items"] == []
    assert [e["status"] for e in view["history"]] == ["withdrawn", "superseded", "superseded"]
    assert view["history"][2]["batch_no"] == "TEST-B01"
    with c.app.state.sessions() as s:
        events = list(s.scalars(select(m.AuditEvent).where(
            m.AuditEvent.entity_type == "material_record").order_by(m.AuditEvent.occurred_at)))
        assert [e.action for e in events] == ["material_add", "material_correct", "material_withdraw"]
        assert all(e.metadata_["revision_id"] == REVISION for e in events)
        assert events[-1].before_revision == second["id"] and events[-1].after_revision == third["id"]
        assert s.scalar(select(func.count()).select_from(m.MaterialRecord)) == 3


def test_retired_and_historical_revisions_are_read_only(client):
    c = client
    original = post(c, USE)
    with c.app.state.sessions() as session:
        session.get(m.ObjectRevision, REVISION).status = "superseded"
        session.get(m.Object, "OBJ-JJA").current_revision_id = "ALT"
        session.add(m.ObjectRevision(id="ALT", object_id="OBJ-JJA", revision_no=2,
            name="新修订", created_by="USR-SYSTEM", status="current"))
        session.commit()
    assert c.get(URL).json()["items"] == []
    assert c.get(URL).json()["history"] == [original]
    old = c.get(URL, params={"revision_id": REVISION}).json()
    assert old["items"] == [original] and not old["can_edit"]
    post(c, USE, 409)
    post(c, {**USE, "revision_id": "ALT", "action": "correct",
             "supersedes_id": original["id"], "reason": "跨修订"}, 422)
    with c.app.state.sessions() as session:
        session.get(m.Object, "OBJ-JJA").lifecycle_status = "deprecated"
        session.commit()
    assert not c.get(URL).json()["can_edit"]
    post(c, {**USE, "revision_id": "ALT"}, 409)


def test_project_grants_and_inactive_principal(client, monkeypatch):
    c = client
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "design": {"principal_id": "USR-ARCH", "roles": ["architect"]},
        "read": {"principal_id": "USR-REVIEWER", "roles": ["reviewer"]},
    }))
    assert c.get(URL).status_code == 401
    post(c, USE, 401)
    c.headers["Authorization"] = "Bearer read"
    assert not c.get(URL).json()["can_edit"]
    post(c, USE, 403)
    with c.app.state.sessions() as s:
        s.merge(m.Role(id="architect", name="架构师"))
        s.flush()
        s.add(m.RoleAssignment(id="G1", principal_id="USR-ARCH", role_id="architect",
            project_id="PRJ-SQ01", granted_by="USR-SYSTEM"))
        s.commit()
    c.headers["Authorization"] = "Bearer design"
    assert post(c, USE)["actor_id"] == "USR-ARCH"
    assert c.get("/v1/objects/OBJ-OTHER/materials").status_code == 403
    with c.app.state.sessions() as s:
        s.get(m.RoleAssignment, "G1").revoked_at = datetime.now(timezone.utc)
        s.commit()
    assert c.get(URL).status_code == 403
    post(c, USE, 403)
    with c.app.state.sessions() as s:
        s.get(m.Principal, "USR-REVIEWER").status = "disabled"
        s.commit()
    c.headers["Authorization"] = "Bearer read"
    assert c.get(URL).status_code == 403


def test_concurrent_corrections_do_not_fork(client):
    c = client
    first = post(c, USE)
    data = {**USE, "action": "correct", "supersedes_id": first["id"], "reason": "校正部位"}
    with ThreadPoolExecutor(max_workers=2) as executor:
        codes = list(executor.map(lambda loc: c.post(URL, json={**data, "position": loc}).status_code, ["A", "B"]))
    assert sorted(codes) == [201, 409]
    assert len(c.get(URL).json()["items"]) == 1
    assert len(c.get(URL).json()["history"]) == 2


@pytest.mark.parametrize("automatic", [True, False])
def test_migrate_pre_material_schema_and_refuse_data_loss(tmp_path, monkeypatch, automatic):
    db = tmp_path / "migration.db"
    url = "sqlite:///" + db.as_posix()
    monkeypatch.setenv("PLATFORM_DATABASE_URL", url)
    cfg = Config(str(PLATFORM / "alembic.ini"))
    cfg.set_main_option("script_location", str(PLATFORM / "migrations"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0008_impact_override")
    engine = create_engine(url)
    try:
        assert not MATERIAL_TABLES.intersection(inspect(engine).get_table_names())
        if automatic:
            m.Base.metadata.create_all(engine)
        command.upgrade(cfg, "head")
        assert MATERIAL_TABLES.issubset(inspect(engine).get_table_names())
        with Session(engine) as s:
            assert s.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009_material_records"
            s.add(m.MaterialSpecification(id="SPEC", project_id="PRJ-SQ01", material="测试材料"))
            s.commit()
        with pytest.raises(RuntimeError, match="Refusing to discard"):
            command.downgrade(cfg, "0008_impact_override")
        with Session(engine) as s:
            assert s.get(m.MaterialSpecification, "SPEC").material == "测试材料"
    finally:
        engine.dispose()


def test_pre_material_unversioned_rehearsal_accepts_only_known_schema(tmp_path):
    db = tmp_path / "old.db"
    engine = create_engine("sqlite:///" + db.as_posix())
    m.Base.metadata.create_all(engine, tables=[t for t in m.Base.metadata.sorted_tables if t.name not in MATERIAL_TABLES])
    with Session(engine) as s:
        seed_golden_cases(s)
    engine.dispose()
    before = db.read_bytes()
    rehearsal = inspect_copy(db, rehearse=True)["rehearsal"]
    assert db.read_bytes() == before
    assert rehearsal["added_empty_tables"] == sorted(MATERIAL_TABLES)
    assert rehearsal["business_tables"] == 56 and rehearsal["restored_business_tables"] == 60
    assert rehearsal["row_counts_match"] and rehearsal["update_rejected"] and rehearsal["delete_rejected"]
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE unrecognised(id TEXT PRIMARY KEY)"))
    engine.dispose()
    before = db.read_bytes()
    with pytest.raises(ValueError, match="Unknown unversioned layout"):
        inspect_copy(db, rehearse=True)
    assert db.read_bytes() == before
