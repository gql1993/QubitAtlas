from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from app.main import create_app


def test_structure_and_seed_drawings(tmp_path):
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/health").json()["status"] == "ok"

    structure = client.get("/api/structure").json()
    nodes = {node["id"]: node for node in structure["nodes"]}
    assert nodes["qc"]["level"] == 0
    assert nodes["jja"]["level"] == 5
    assert nodes["jja"]["parent_id"] == "squid"
    assert any(edge["from_port"] == "WAVE.XY_OUT" for edge in structure["connections"])
    assert any(edge["id"] == "DEL-02" for edge in structure["deliveries"])

    drawings = client.get("/api/drawings").json()["items"]
    assert len(drawings) == 4
    assert all(drawing["current_revision"] is None for drawing in drawings)
    assert drawings[0]["status"] == "source_unverified"


def test_create_child_object_respects_six_levels(tmp_path):
    client = TestClient(create_app(tmp_path))
    created = client.post("/api/objects", json={
        "id": "jja_contact", "parent_id": "jja", "name": "结电极接触层",
    })
    assert created.status_code == 422
    created = client.post("/api/objects", json={
        "id": "filter_xy_01", "parent_id": "cryo_in", "name": "XY 滤波器",
        "summary": "待补充端口合同",
    })
    assert created.status_code == 201, created.text
    assert created.json()["level"] == 3
    assert created.json()["kind"] == "器件"
    assert any(item["id"] == "filter_xy_01" for item in client.get("/api/objects/cryo_in").json()["children"])
    assert client.post("/api/objects", json={
        "id": "filter_xy_01", "parent_id": "cryo_in", "name": "重复",
    }).status_code == 409


def test_drawing_change_keeps_immutable_artifacts_and_candidate_state(tmp_path):
    client = TestClient(create_app(tmp_path))
    created = client.post(
        "/api/drawings",
        json={
            "number": "TEST-NEW-001",
            "title": "新增读出时序图",
            "kind": "test_timing",
            "object_id": "wave",
        },
    )
    assert created.status_code == 201, created.text
    drawing = created.json()
    assert drawing["tool_route"] == "测控图纸工具"
    drawing_id = drawing["id"]

    original_bytes = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
    original = client.post(
        f"/api/drawings/{drawing_id}/revisions",
        data={"source_revision": "external-A", "notes": "raw DXF for review"},
        files={"file": ("timing_A.dxf", original_bytes, "application/dxf")},
    )
    assert original.status_code == 201, original.text
    first = original.json()
    assert first["status"] == "candidate_unverified"
    assert first["artifact_sha"] == hashlib.sha256(original_bytes).hexdigest()
    assert client.get(f"/api/artifacts/{first['artifact_sha']}/download").content == original_bytes

    assert client.post(
        f"/api/drawings/{drawing_id}/changes",
        json={"scope": "timing", "reason": "候选版尚未核验"},
    ).status_code == 409
    reviewed = client.post(
        f"/api/drawings/{drawing_id}/revisions/{first['id']}/review",
        json={"decision": "accept", "reviewer": "Engineer A",
              "checks": {"source": True, "units": True, "geometry": True, "interfaces": True}},
    )
    assert reviewed.status_code == 201, reviewed.text
    assert client.post(
        f"/api/drawings/{drawing_id}/revisions",
        data={"source_revision": "untracked"},
        files={"file": ("bypass.dxf", b"bypass", "application/dxf")},
    ).status_code == 409

    change = client.post(
        f"/api/drawings/{drawing_id}/changes",
        json={"scope": "timing", "reason": "调整读出窗口"},
    )
    assert change.status_code == 201, change.text
    change_data = change.json()
    assert change_data["status"] == "awaiting_delivery"
    assert change_data["base_revision_id"] == first["id"]
    assert client.post(
        f"/api/drawings/{drawing_id}/changes",
        json={"scope": "timing", "reason": "并行更改"},
    ).status_code == 409

    revised_bytes = original_bytes + b"999\n"
    returned = client.post(
        f"/api/changes/{change_data['id']}/deliveries",
        data={"source_revision": "external-B", "notes": "external CAD return"},
        files={"file": ("timing_B.dxf", revised_bytes, "application/dxf")},
    )
    assert returned.status_code == 201, returned.text
    candidate = returned.json()
    assert candidate["parent_revision_id"] == first["id"]
    assert candidate["artifact_sha"] != first["artifact_sha"]
    assert candidate["status"] == "candidate_unverified"

    detail = client.get(f"/api/drawings/{drawing_id}").json()
    assert len(detail["revisions"]) == 2
    assert detail["drawing"]["current_revision"] == first["id"]
    assert detail["drawing"]["candidate_revision"] == candidate["id"]
    assert detail["changes"][0]["status"] == "candidate_review"
    assert client.get(f"/api/artifacts/{first['artifact_sha']}/download").content == original_bytes
    assert client.get(f"/api/artifacts/{candidate['artifact_sha']}/download").content == revised_bytes
    assert client.post(
        f"/api/changes/{change_data['id']}/deliveries",
        data={"source_revision": "external-C"},
        files={"file": ("timing_C.dxf", b"third", "application/dxf")},
    ).status_code == 409


def test_chip_route_and_input_validation(tmp_path):
    client = TestClient(create_app(tmp_path))
    chip = client.get("/api/drawings/SQ01-D-001").json()["drawing"]
    assert chip["tool_route"] == "外部专用芯片设计工具"
    change = client.post(
        "/api/drawings/SQ01-D-001/changes",
        json={"scope": "geometry", "reason": "端口位置复核"},
    ).json()
    assert change["route"] == "外部专用芯片设计工具"
    assert client.post(
        "/api/drawings",
        json={
            "number": "SQ01-D-001", "title": "重复图号",
            "kind": "other", "object_id": "chip",
        },
    ).status_code == 409
    assert client.post(
        "/api/drawings",
        json={"title": "无效对象", "kind": "other", "object_id": "does-not-exist"},
    ).status_code == 422
    assert client.get("/api/artifacts/not-a-hash/download").status_code == 404


def test_review_accept_and_reject_preserve_history(tmp_path):
    client = TestClient(create_app(tmp_path))
    first = client.post(
        "/api/drawings/TEST-D-001/revisions",
        data={"source_revision": "A"},
        files={"file": ("a.dxf", b"first source", "application/dxf")},
    ).json()
    endpoint = f"/api/drawings/TEST-D-001/revisions/{first['id']}/review"
    assert client.post(endpoint, json={
        "decision": "accept", "reviewer": "Engineer A",
        "checks": {"source": True, "units": True, "geometry": False, "interfaces": True},
    }).status_code == 422
    accepted = client.post(endpoint, json={
        "decision": "accept", "reviewer": "Engineer A", "note": "manual checks",
        "checks": {"source": True, "units": True, "geometry": True, "interfaces": True},
    })
    assert accepted.status_code == 201, accepted.text
    assert client.post(endpoint, json={
        "decision": "accept", "reviewer": "Engineer B",
        "checks": {"source": True, "units": True, "geometry": True, "interfaces": True},
    }).status_code == 409
    change = client.post(
        "/api/drawings/TEST-D-001/changes",
        json={"scope": "timing", "reason": "window adjustment"},
    ).json()
    second = client.post(
        f"/api/changes/{change['id']}/deliveries",
        data={"source_revision": "B"},
        files={"file": ("b.dxf", b"second source", "application/dxf")},
    ).json()
    rejected = client.post(
        f"/api/drawings/TEST-D-001/revisions/{second['id']}/review",
        json={"decision": "reject", "reviewer": "Engineer B", "checks": {}, "note": "units unclear"},
    )
    assert rejected.status_code == 201, rejected.text
    detail = client.get("/api/drawings/TEST-D-001").json()
    assert detail["drawing"]["current_revision"] == first["id"]
    assert detail["drawing"]["candidate_revision"] is None
    assert [item["status"] for item in detail["revisions"]] == ["reviewed", "rejected"]
    assert detail["changes"][0]["status"] == "rejected"
    assert len(detail["reviews"]) == 2
    assert client.get(f"/api/artifacts/{second['artifact_sha']}/download").content == b"second source"
