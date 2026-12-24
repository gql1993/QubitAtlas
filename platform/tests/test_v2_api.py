"""Smoke tests for the minimal V0.2 /v1 API."""

from __future__ import annotations

import io
import shutil

import ezdxf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import AuditEvent, Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "v2_api.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as session:
        data = seed_golden_cases(session)
    engine.dispose()

    app = create_v2_app(
        database_url=f"sqlite:///{db_path.as_posix()}",
        auto_create=False,
        data_dir=tmp_path / "data",
    )
    return TestClient(app), data


def test_project_list_and_detail(tmp_path):
    client, _ = _client(tmp_path)
    listed = client.get("/v1/projects")
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert [item["id"] for item in items] == ["PRJ-SQ01"]
    project = items[0]
    assert project["object_count"] == 15
    assert project["drawing_count"] == 4
    assert project["requirement_count"] == 1
    assert project["configuration_count"] == 3

    detail = client.get("/v1/projects/PRJ-SQ01")
    assert detail.status_code == 200
    assert detail.json() == project
    assert client.get("/v1/projects/PRJ-MISSING").status_code == 404
    assert (
        client.get("/v1/projects", params={"status": "archived"}).json()["items"]
        == []
    )


def test_readiness_reports_database_and_storage(tmp_path):
    client, _ = _client(tmp_path)
    ready = client.get("/v1/ready")
    assert ready.status_code == 200, ready.text
    body = ready.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"database": "ok", "storage": "ok"}

    storage_tmp = client.app.state.storage.tmp
    shutil.rmtree(storage_tmp)
    degraded = client.get("/v1/ready")
    assert degraded.status_code == 503
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["checks"]["storage"].startswith("error:")
    assert degraded.json()["checks"]["database"] == "ok"


def test_drawing_preview_renders_dxf_and_rejects_dwg(tmp_path):
    client, _ = _client(tmp_path)

    document = ezdxf.new("R2010")
    msp = document.modelspace()
    msp.add_line((0, 0), (10, 0))
    msp.add_text("Rabi timing", dxfattribs={"height": 1})
    stream = io.StringIO()
    document.write(stream)

    drawing = client.post(
        "/v1/drawings",
        json={
            "project_id": "PRJ-SQ01",
            "title": "预览测试时序图",
            "kind": "test_timing",
            "object_id": "OBJ-WAVE",
        },
    ).json()
    upload = client.post(
        f"/v1/drawings/{drawing['id']}/revisions",
        data={"source_revision": "A"},
        files={
            "file": (
                "rabi_preview.dxf",
                stream.getvalue().encode("utf-8"),
                "application/dxf",
            )
        },
    )
    assert upload.status_code == 201, upload.text
    revision_id = upload.json()["id"]
    preview = client.get(
        f"/v1/drawings/{drawing['id']}/revisions/{revision_id}/preview"
    )
    assert preview.status_code == 200, preview.text
    assert preview.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in preview.content

    dwg_drawing = client.post(
        "/v1/drawings",
        json={
            "project_id": "PRJ-SQ01",
            "title": "DWG 预览测试",
            "kind": "measurement_diagram",
            "object_id": "OBJ-ACQ",
        },
    ).json()
    dwg_upload = client.post(
        f"/v1/drawings/{dwg_drawing['id']}/revisions",
        data={"source_revision": "A"},
        files={"file": ("part.dwg", b"AC1015", "application/acad")},
    )
    assert dwg_upload.status_code == 201, dwg_upload.text
    assert client.get(
        f"/v1/drawings/{dwg_drawing['id']}/revisions/{dwg_upload.json()['id']}/preview"
    ).status_code == 415

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    pdf_buffer = io.BytesIO()
    pdf_canvas = canvas.Canvas(pdf_buffer, pagesize=A4)
    pdf_canvas.drawString(100, 700, "SQ-01 measurement schematic")
    pdf_canvas.save()

    pdf_drawing = client.post(
        "/v1/drawings",
        json={
            "project_id": "PRJ-SQ01",
            "title": "PDF 预览测试",
            "kind": "measurement_diagram",
            "object_id": "OBJ-ACQ",
        },
    ).json()
    pdf_upload = client.post(
        f"/v1/drawings/{pdf_drawing['id']}/revisions",
        data={"source_revision": "A"},
        files={
            "file": (
                "schematic.pdf",
                pdf_buffer.getvalue(),
                "application/pdf",
            )
        },
    )
    assert pdf_upload.status_code == 201, pdf_upload.text
    pdf_preview = client.get(
        f"/v1/drawings/{pdf_drawing['id']}/revisions/{pdf_upload.json()['id']}/preview"
    )
    assert pdf_preview.status_code == 200, pdf_preview.text
    assert pdf_preview.headers["content-type"].startswith("image/png")
    assert pdf_preview.content.startswith(b"\x89PNG")


def test_health_and_golden_impact(tmp_path):
    client, data = _client(tmp_path)
    assert client.get("/v1/health").json()["status"] == "ok"

    case = next(item for item in data["cases"] if item["id"] == "G1")
    response = client.post(
        f"/v1/change-requests/{case['change']['id']}/impact",
        json={"field_diff": case["change"]["field_diff"]},
    )
    assert response.status_code == 201, response.text
    assessment = response.json()
    assert assessment["status"] == "calculated"
    assert assessment["items"]

    items = {(item["target_type"], item["target_id"]): item for item in assessment["items"]}
    squid = items[("simulation_run", "SIM-SQUID-001")]
    assert squid["classification"] == "recompute"
    assert squid["causal_path"][:3] == [
        "OBJ-JJA.Ic",
        "MC-JJA-IC",
        "MC-SQUID-EJ",
    ]

    fetched = client.get(f"/v1/impact-assessments/{assessment['id']}")
    assert fetched.status_code == 200
    assert len(fetched.json()["items"]) == len(assessment["items"])


def test_create_change_and_impact(tmp_path):
    client, _ = _client(tmp_path)
    created = client.post(
        "/v1/change-requests",
        json={
            "project_id": "PRJ-SQ01",
            "change_type": "drawing",
            "entity_type": "drawing",
            "entity_id": "DWG-SQ01-D-001",
            "base_revision_id": "REV-SQ01-D-001-A",
            "scope": "titleblock",
            "reason": "仅图签更新",
        },
    )
    assert created.status_code == 201, created.text
    change = created.json()
    assert change["status"] == "draft"

    impact = client.post(
        f"/v1/change-requests/{change['id']}/impact",
        json={"field_diff": {"titleblock": {"old": "A", "new": "B"}}},
    )
    assert impact.status_code == 201, impact.text
    body = impact.json()
    assert body["change_id"] == change["id"]
    # The change entity itself is always reviewed; no physical dependency is hit.
    self_items = [
        item
        for item in body["items"]
        if item["target_type"] == "drawing"
        and item["target_id"] == "DWG-SQ01-D-001"
    ]
    assert self_items
    assert self_items[0]["classification"] == "review"
    assert self_items[0]["causal_path"] == ["DWG-SQ01-D-001.titleblock"]


def test_object_trace_for_jj_a(tmp_path):
    client, _ = _client(tmp_path)
    response = client.get("/v1/objects/OBJ-JJA/trace")
    assert response.status_code == 200, response.text
    trace = response.json()

    assert [item["id"] for item in trace["ancestors"]] == [
        "OBJ-QC",
        "OBJ-QPU",
        "OBJ-CHIP",
        "OBJ-Q1",
        "OBJ-SQUID",
    ]
    assert any(item["id"] == "MC-JJA-IC" for item in trace["model_contracts"])
    assert any(item["id"] == "DWG-SQ01-D-002" for item in trace["drawings"])
    assert any(item["id"] == "SIM-JJA-001" for item in trace["simulations"])
    assert any(item["id"] == "MEA-JJA-001" for item in trace["measurements"])
    assert trace["provenance"]["complete"] is True
    assert trace["provenance"]["missing"] == []
    assert client.get("/v1/objects/OBJ-DOES-NOT-EXIST/trace").status_code == 404


def test_object_and_drawing_queries(tmp_path):
    client, _ = _client(tmp_path)

    objects = client.get("/v1/objects", params={"project_id": "PRJ-SQ01", "level": 5})
    assert objects.status_code == 200
    ids = {item["id"] for item in objects.json()["items"]}
    assert ids == {"OBJ-JJA", "OBJ-JJB"}

    children = client.get(
        "/v1/objects", params={"project_id": "PRJ-SQ01", "parent_id": "OBJ-CHIP"}
    )
    assert children.status_code == 200
    assert {item["id"] for item in children.json()["items"]} == {"OBJ-Q1", "OBJ-R1"}

    drawings = client.get("/v1/drawings", params={"project_id": "PRJ-SQ01"})
    assert drawings.status_code == 200
    assert len(drawings.json()["items"]) == 4

    detail = client.get("/v1/drawings/DWG-TEST-D-001")
    assert detail.status_code == 200
    body = detail.json()
    assert body["drawing"]["number"] == "TEST-D-001"
    assert body["revisions"][0]["id"] == "REV-TEST-D-001-A"


def test_confirm_impact_marks_items_and_writes_audit(tmp_path):
    client, data = _client(tmp_path)
    case = next(item for item in data["cases"] if item["id"] == "G1")
    assessment = client.post(
        f"/v1/change-requests/{case['change']['id']}/impact",
        json={"field_diff": case["change"]["field_diff"]},
    ).json()

    confirmed = client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "系统工程确认影响清单"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "confirmed"
    assert body["confirmed_by"] == "USR-SYSTEM"
    assert all(item["confirmed"] for item in body["items"])

    with client.app.state.sessions() as session:
        events = session.scalars(
            select(AuditEvent).where(AuditEvent.entity_id == assessment["id"])
        ).all()
        assert len(events) == 1
        assert events[0].action == "confirm_impact"
        assert events[0].result == "success"

    again = client.post(
        f"/v1/impact-assessments/{assessment['id']}/confirm",
        json={"note": "重复确认"},
    )
    assert again.status_code == 409


def test_drawing_lifecycle_upload_change_review_and_release(tmp_path):
    client, _ = _client(tmp_path)

    created = client.post(
        "/v1/drawings",
        json={
            "project_id": "PRJ-SQ01",
            "title": "API 测试时序图",
            "kind": "test_timing",
            "object_id": "OBJ-WAVE",
        },
    )
    assert created.status_code == 201, created.text
    drawing = created.json()
    drawing_id = drawing["id"]
    assert drawing["status"] == "draft"

    uploaded = client.post(
        f"/v1/drawings/{drawing_id}/revisions",
        data={"source_revision": "A", "notes": "initial source"},
        files={"file": ("timing_A.dxf", b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", "application/dxf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    first = uploaded.json()
    assert first["revision_no"] == 1
    assert first["status"] == "candidate"
    assert len(first["artifact_sha"]) == 64

    listed = client.get(
        "/v1/drawings", params={"project_id": "PRJ-SQ01"}
    ).json()["items"]
    listed_drawing = next(item for item in listed if item["id"] == drawing_id)
    assert listed_drawing["preview_revision_id"] == first["id"]
    assert listed_drawing["preview_filename"] == "timing_A.dxf"

    inspected = client.get(
        f"/v1/drawings/{drawing_id}/revisions/{first['id']}/inspection"
    )
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["inspection"]["format"] == "dxf"
    assert inspected.json()["filename"] == "timing_A.dxf"
    assert (
        client.get(
            f"/v1/drawings/DWG-MISSING/revisions/{first['id']}/inspection"
        ).status_code
        == 404
    )

    downloaded = client.get(
        f"/v1/artifacts/{first['artifact_sha']}/download"
    )
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"0\nSECTION")
    assert "timing_A.dxf" in downloaded.headers.get("content-disposition", "")

    checks = {
        "source": True,
        "units": True,
        "geometry": True,
        "interfaces": True,
    }
    reviewed = client.post(
        f"/v1/drawing-revisions/{first['id']}/review",
        json={"decision": "accept", "checks": checks, "note": "工程核对"},
    )
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["drawing_status"] == "verified"

    change = client.post(
        "/v1/drawing-changes",
        json={
            "project_id": "PRJ-SQ01",
            "drawing_id": drawing_id,
            "scope": "timing",
            "reason": "调整读出窗口",
        },
    )
    assert change.status_code == 201, change.text
    change_body = change.json()
    assert change_body["base_revision_id"] == first["id"]

    delivered = client.post(
        f"/v1/drawing-changes/{change_body['id']}/deliveries",
        data={"source_revision": "B", "notes": "external return"},
        files={"file": ("timing_B.dxf", b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\nB\n", "application/dxf")},
    )
    assert delivered.status_code == 201, delivered.text
    second = delivered.json()
    assert second["revision_no"] == 2
    assert second["change_id"] == change_body["id"]

    reviewed_second = client.post(
        f"/v1/drawing-revisions/{second['id']}/review",
        json={"decision": "accept", "checks": checks, "note": "变更核对"},
    )
    assert reviewed_second.status_code == 201, reviewed_second.text

    baseline = client.post(
        "/v1/input-baselines",
        json={
            "project_id": "PRJ-SQ01",
            "configuration_id": "CFG-SQ01-DESIGN",
            "state": "design",
            "items": [
                {
                    "entity_type": "drawing",
                    "entity_id": drawing_id,
                    "revision_id": second["id"],
                    "artifact_sha": second["artifact_sha"],
                    "role": "source",
                }
            ],
        },
    )
    assert baseline.status_code == 201, baseline.text
    baseline_body = baseline.json()
    assert baseline_body["status"] == "draft"

    frozen = client.post(f"/v1/input-baselines/{baseline_body['id']}/freeze")
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "frozen"

    release = client.post(
        "/v1/drawing-releases",
        json={
            "drawing_id": drawing_id,
            "source_revision_id": second["id"],
            "input_baseline_id": baseline_body["id"],
        },
    )
    assert release.status_code == 201, release.text
    release_body = release.json()
    assert release_body["status"] == "draft"

    premature = client.post(f"/v1/drawing-releases/{release_body['id']}/publish")
    assert premature.status_code == 422

    with_pdf = client.post(
        f"/v1/drawing-releases/{release_body['id']}/pdf",
        files={"file": ("timing_B.pdf", b"%PDF-1.4 review copy", "application/pdf")},
    )
    assert with_pdf.status_code == 200, with_pdf.text
    assert with_pdf.json()["pdf_filename"] == "timing_B.pdf"

    published = client.post(f"/v1/drawing-releases/{release_body['id']}/publish")
    assert published.status_code == 200, published.text
    published_body = published.json()
    assert published_body["status"] == "published"
    assert published_body["approved_by"] == "USR-SYSTEM"
    assert published_body["pdf_artifact_sha"]

    provenance = client.get(
        f"/v1/provenance/drawing_release/{release_body['id']}"
    )
    assert provenance.status_code == 200
    assert provenance.json()["complete"] is True
    assert len(provenance.json()["edges"]) >= 3

    coverage = client.get("/v1/provenance/coverage")
    assert coverage.status_code == 200, coverage.text
    coverage_body = coverage.json()
    assert coverage_body["total"] >= 1
    assert coverage_body["missing"] == 0
    assert coverage_body["coverage"] == 1.0
    assert any(
        item["release_id"] == release_body["id"] and item["complete"]
        for item in coverage_body["items"]
    )

    # A missing or changed file is a traceability defect even while the DB
    # still has all of the metadata and links for that release.
    pdf = client.app.state.storage.path_for(published_body["pdf_artifact_sha"])
    original = pdf.read_bytes()
    pdf.write_bytes(b"unexpected file")
    damaged = client.get("/v1/provenance/coverage").json()
    assert damaged["coverage"] == 0 and damaged["missing"] == 1
    assert "pdf_file" in damaged["items"][0]["missing"]
    pdf.write_bytes(original)

    withdrawn = client.post(
        f"/v1/drawing-releases/{release_body['id']}/withdraw",
        json={"note": "发布后发现单位错误"},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "withdrawn"
    assert client.post(
        f"/v1/drawing-releases/{release_body['id']}/withdraw",
        json={"note": "重复撤回"},
    ).status_code == 409

    coverage_after = client.get("/v1/provenance/coverage").json()
    assert coverage_after["total"] == 0
    assert coverage_after["coverage"] is None
    assert coverage_after["status"] == "no_publications"

    detail = client.get(f"/v1/drawings/{drawing_id}")
    assert detail.status_code == 200
    assert len(detail.json()["revisions"]) == 2
    assert detail.json()["drawing"]["current_revision_id"] == second["id"]


def test_unknown_resources_return_404_and_unknown_project_422(tmp_path):
    client, _ = _client(tmp_path)
    assert client.post(
        "/v1/change-requests/CHG-DOES-NOT-EXIST/impact",
        json={"field_diff": {}},
    ).status_code == 404
    assert client.get("/v1/impact-assessments/IMP-DOES-NOT-EXIST").status_code == 404
    assert client.post(
        "/v1/change-requests",
        json={
            "project_id": "PRJ-UNKNOWN",
            "change_type": "drawing",
            "entity_type": "drawing",
            "entity_id": "DWG-X",
            "scope": "titleblock",
            "reason": "test",
        },
    ).status_code == 422


def test_v2_ui_is_served(tmp_path):
    client, _ = _client(tmp_path)
    page = client.get("/ui/")
    assert page.status_code == 200
    assert "V0.2 工程工作台" in page.text
    assert client.get("/ui/app.js").status_code == 200
    assert client.get("/ui/styles.css").status_code == 200


def test_release_list_recovers_draft_release(tmp_path):
    client, _ = _client(tmp_path)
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

    listed = client.get(
        "/v1/drawing-releases",
        params={"project_id": "PRJ-SQ01", "drawing_id": "DWG-TEST-D-001"},
    )
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["items"]) == 1
    item = listed.json()["items"][0]
    assert item["id"] == release["id"]
    assert item["status"] == "draft"
    assert item["source_revision_id"] == "REV-TEST-D-001-A"
