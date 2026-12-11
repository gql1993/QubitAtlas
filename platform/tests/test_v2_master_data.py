"""Requirements, allocations, configurations and BOM APIs."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base, DependencyEdge, Object as ObjectModel, Project, Requirement
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "master_data.db"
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


def test_requirement_revision_review_and_allocation(tmp_path):
    client = _client(tmp_path)
    created = client.post(
        "/v1/requirements",
        json={
            "id": "REQ-API-001",
            "project_id": "PRJ-SQ01",
            "owner_object_id": "OBJ-Q1",
            "title": "Q1 单比特频率",
            "source_ref": "p7",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "draft"

    revision = client.post(
        "/v1/requirements/REQ-API-001/revisions",
        json={
            "target_min": 4.5,
            "target_max": 6.0,
            "unit": "GHz",
            "condition": {"temperature_k": 0.02},
            "acceptance_rule": "工作点落在区间内",
            "source_page": "p7",
        },
    )
    assert revision.status_code == 201, revision.text
    revision_id = revision.json()["id"]

    reviewed = client.post(
        f"/v1/requirement-revisions/{revision_id}/review",
        json={"decision": "accept", "note": "需求确认"},
    )
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["requirement_status"] == "active"

    allocation = client.post(
        f"/v1/requirement-revisions/{revision_id}/allocations",
        json={
            "object_id": "OBJ-Q1",
            "allocation_type": "target",
            "condition": {"temperature_k": 0.02},
        },
    )
    assert allocation.status_code == 201, allocation.text
    assert client.post(
        f"/v1/requirement-revisions/{revision_id}/allocations",
        json={
            "object_id": "OBJ-Q1",
            "allocation_type": "target",
            "condition": {"temperature_k": 0.02},
        },
    ).status_code == 409

    detail = client.get("/v1/requirements/REQ-API-001")
    assert detail.status_code == 200
    assert detail.json()["requirement"]["current_revision_id"] == revision_id
    assert detail.json()["allocations"][0]["object_id"] == "OBJ-Q1"

    with client.app.state.sessions() as session:
        edges = session.scalars(
            select(DependencyEdge).where(
                DependencyEdge.source_id == "REQ-API-001",
                DependencyEdge.edge_type == "requirement_allocation",
            )
        ).all()
        assert len(edges) == 1
        assert edges[0].target_id == "OBJ-Q1"


def test_requirement_validation_and_reject_keeps_current(tmp_path):
    client = _client(tmp_path)
    created = client.post(
        "/v1/requirements",
        json={
            "project_id": "PRJ-SQ01",
            "owner_object_id": "OBJ-Q1",
            "title": "Q1 频率",
        },
    ).json()
    requirement_id = created["id"]
    bad = client.post(
        f"/v1/requirements/{requirement_id}/revisions",
        json={"target_min": 6, "target_max": 4, "unit": "GHz"},
    )
    assert bad.status_code == 422

    first = client.post(
        f"/v1/requirements/{requirement_id}/revisions",
        json={"target_value": 5.0, "unit": "GHz"},
    ).json()
    client.post(
        f"/v1/requirement-revisions/{first['id']}/review",
        json={"decision": "accept"},
    )
    second = client.post(
        f"/v1/requirements/{requirement_id}/revisions",
        json={"target_value": 5.5, "unit": "GHz"},
    ).json()
    rejected = client.post(
        f"/v1/requirement-revisions/{second['id']}/review",
        json={"decision": "reject", "note": "不采用"},
    )
    assert rejected.status_code == 201
    with client.app.state.sessions() as session:
        requirement = session.get(Requirement, requirement_id)
        assert requirement.current_revision_id == first["id"]
        assert requirement.status == "active"


def test_configuration_and_bom(tmp_path):
    client = _client(tmp_path)
    configuration = client.post(
        "/v1/configurations",
        json={
            "id": "CFG-API-001",
            "project_id": "PRJ-SQ01",
            "name": "QPU 装配态",
            "state": "manufacturing",
        },
    )
    assert configuration.status_code == 201, configuration.text
    assert client.post(
        "/v1/configurations",
        json={
            "project_id": "PRJ-SQ01",
            "name": "QPU 装配态",
            "state": "manufacturing",
        },
    ).status_code == 409

    listed = client.get(
        "/v1/configurations", params={"project_id": "PRJ-SQ01"}
    )
    assert listed.status_code == 200
    assert any(item["id"] == "CFG-API-001" for item in listed.json()["items"])

    bom = client.post(
        "/v1/bom-items",
        json={
            "configuration_id": "CFG-API-001",
            "parent_object_id": "OBJ-CHIP",
            "child_object_id": "OBJ-Q1",
            "quantity": 1,
            "unit": "ea",
            "serial_number": "Q1-001",
        },
    )
    assert bom.status_code == 201, bom.text
    assert bom.json()["quantity"] == 1.0

    items = client.get(
        "/v1/bom-items", params={"configuration_id": "CFG-API-001"}
    )
    assert items.status_code == 200
    assert len(items.json()["items"]) == 1

    invalid = client.post(
        "/v1/bom-items",
        json={
            "configuration_id": "CFG-API-001",
            "parent_object_id": "OBJ-CHIP",
            "child_object_id": "OBJ-DOES-NOT-EXIST",
            "quantity": 1,
            "unit": "ea",
        },
    )
    assert invalid.status_code == 422


def test_bom_duplicate_project_and_cycle_validation(tmp_path):
    client = _client(tmp_path)
    created = client.post(
        "/v1/configurations",
        json={
            "id": "CFG-BOM-001",
            "project_id": "PRJ-SQ01",
            "name": "BOM 校验配置",
            "state": "design",
        },
    )
    assert created.status_code == 201, created.text
    item = {
        "configuration_id": "CFG-BOM-001",
        "parent_object_id": "OBJ-CHIP",
        "child_object_id": "OBJ-Q1",
        "quantity": 1,
        "unit": "ea",
    }
    assert client.post("/v1/bom-items", json=item).status_code == 201
    assert client.post("/v1/bom-items", json=item).status_code == 409
    assert client.post(
        "/v1/bom-items", json={**item, "serial_number": "Q1-002"}
    ).status_code == 201

    cycle = {
        **item,
        "parent_object_id": "OBJ-Q1",
        "child_object_id": "OBJ-CHIP",
    }
    assert client.post("/v1/bom-items", json=cycle).status_code == 422

    with client.app.state.sessions() as session:
        session.add(Project(id="PRJ-OTHER", code="PRJ-OTHER", name="其他项目"))
        session.add(
            ObjectModel(
                id="OBJ-OTHER",
                project_id="PRJ-OTHER",
                parent_id=None,
                level=0,
                kind="器件",
                name="其他项目器件",
                configuration_id="CFG-SQ01-DESIGN",
                lifecycle_status="draft",
            )
        )
        session.commit()

    mismatch = {**item, "child_object_id": "OBJ-OTHER"}
    assert client.post("/v1/bom-items", json=mismatch).status_code == 422


def test_object_definition_and_instance(tmp_path):
    client = _client(tmp_path)
    definition = client.post(
        "/v1/object-definitions",
        json={
            "id": "DEF-API-001",
            "project_id": "PRJ-SQ01",
            "name": "Transmon 模板",
            "kind": "器件",
            "attributes": {"EJ_GHz": 15, "EC_GHz": 0.25},
        },
    )
    assert definition.status_code == 201, definition.text

    created = client.post(
        "/v1/objects",
        json={
            "id": "OBJ-DEF-INST-1",
            "project_id": "PRJ-SQ01",
            "parent_id": "OBJ-CHIP",
            "kind": "器件",
            "name": "Q2 实例",
            "configuration_id": "CFG-SQ01-DESIGN",
            "definition_id": "DEF-API-001",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["object"]["definition_id"] == "DEF-API-001"

    detail = client.get("/v1/object-definitions/DEF-API-001")
    assert detail.status_code == 200
    assert [item["id"] for item in detail.json()["instances"]] == ["OBJ-DEF-INST-1"]

    invalid = client.post(
        "/v1/objects",
        json={
            "project_id": "PRJ-SQ01",
            "parent_id": "OBJ-CHIP",
            "kind": "器件",
            "name": "无效实例",
            "configuration_id": "CFG-SQ01-DESIGN",
            "definition_id": "DEF-DOES-NOT-EXIST",
        },
    )
    assert invalid.status_code == 422
