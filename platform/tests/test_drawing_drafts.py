"""Exercise the draft → candidate workflow with disposable project data and real CAD."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from zipfile import ZipFile

import ezdxf
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2 import drawing_drafts as drafts, drawing_guide, models as m
from app.v2.api import create_v2_app
from app.v2.device_concept import DIRECTORY, FILES
from app.v2.seed import seed_golden_cases


BASE = "/v1/drawing-drafts"
TARGET = {"project_id": "PRJ-SQ01", "object_id": "OBJ-Q1"}
CHAIN = {"kind": "chain", "title": "测量链路", "nodes": ["输入", "Q1", "采集卡"], "parameters": {}}
LAYOUT = {"kind": "layout", "title": "A01 间隙试改", "nodes": [], "parameters": {"gap_um": 160}}
EDITOR = {"Authorization": "Bearer designer"}
PEER = {"Authorization": "Bearer peer"}
REVIEWER = {"Authorization": "Bearer review"}
TESTER = {"Authorization": "Bearer tester"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "designer": {"principal_id": "AUTHOR", "roles": ["chip_designer"]},
        "peer": {"principal_id": "PEER", "roles": ["chip_designer"]},
        "review": {"principal_id": "REVIEWER", "roles": ["reviewer"]},
        "tester": {"principal_id": "AUTHOR", "roles": ["test_engineer"]},
    }))
    for key in ("QUBITATLAS_DRAFT_MODEL_URL", "QUBITATLAS_DRAFT_MODEL", "QUBITATLAS_DRAFT_MODEL_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(drawing_guide, "ROOT", tmp_path / "guide")
    app = create_v2_app("sqlite:///" + (tmp_path / "draft.db").as_posix(), data_dir=tmp_path)
    try:
        with app.state.sessions() as db:
            seed_golden_cases(db)
        with TestClient(app) as c:
            yield c
    finally:
        app.state.engine.dispose()


def counts(client):
    with client.app.state.sessions() as db:
        return {t: db.scalar(select(func.count()).select_from(t)) for t in (
            m.Drawing, m.DrawingRevision, m.Artifact, m.ArtifactLink, m.AuditEvent, m.ProvenanceEdge,
            m.Principal, m.ReviewRecord, m.DrawingRelease, m.DesignDelivery, m.SimulationRun)}


def preview(c, **options):
    response = c.post(BASE + "/preview", json={**TARGET, **options}, headers=EDITOR)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def save(c, draft, headers=EDITOR, **extra):
    return c.post(BASE + "/save", headers=headers, json={**TARGET, "preview_id": draft["preview_id"], **extra})


def file_url(draft, ext="dxf"):
    return f"{BASE}/{draft['preview_id']}/files/{ext}"


def test_instructions_edit_and_exact_candidate_source_roundtrip(client):
    c = client
    before = counts(c)
    cap = c.get(BASE + "/capabilities", headers=EDITOR)
    assert cap.json()["cad"].startswith("ezdxf ") and not cap.json()["model_available"]
    first = preview(c, prompt="画 Rabi 时序图，脉宽 40 ns，延迟 100 ns，读出 0.5 μs")
    updated = preview(c, spec=first["spec"], prompt="脉宽改成 0.064 µs", number="T-16")
    assert updated["spec"]["parameters"] == {"pulse_ns": 64, "delay_ns": 100, "readout_ns": 500}
    assert updated["engine"] == "local_classifier" and updated["checks"]
    assert updated["preview_id"] != first["preview_id"] and updated["sha256"] != first["sha256"]
    assert b"<svg" in base64.b64decode(updated["image"].split(",", 1)[1], validate=True)
    response = c.get(file_url(updated), headers=EDITOR)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    raw, digest = response.content, updated["sha256"]
    assert sha256(raw).hexdigest() == digest
    assert not ezdxf.read(io.StringIO(raw.decode("utf-8"))).audit().errors
    assert c.get(file_url(updated, "zip"), headers=EDITOR).status_code == 404
    assert counts(c) == before and not any(c.app.state.storage.root.iterdir())
    assert save(c, updated, spec=CHAIN).status_code == 422
    assert save(c, updated, object_id="OBJ-R1").status_code == 409
    assert save(c, updated, project_id="OTHER").status_code == 409
    assert counts(c) == before

    saved = save(c, updated)
    assert saved.status_code == 201, saved.text
    rid, did = saved.json()["revision_id"], saved.json()["id"]
    assert saved.json()["sha256"] == digest and saved.json()["status"] == "candidate"
    assert c.get(f"/v1/artifacts/{digest}/download", headers=EDITOR).content == raw
    listed = c.get("/v1/drawings", params={"project_id": "PRJ-SQ01"}, headers=EDITOR).json()["items"]
    dossier = c.get("/v1/objects/OBJ-Q1/dossier", headers=EDITOR).json()
    for entries in (listed, dossier["drawings"]):
        rec = next(item for item in entries if item["id"] == did)
        assert rec["evidence_kind"] == "generated" and rec["kind"] == "test_timing"
        assert rec["candidate_revision_id"] == rid and rec["current_revision_id"] is None
    assert not any(item["id"] == did for item in dossier["geometry"])
    recipe = f"{BASE}/revisions/{rid}"
    assert c.get(recipe, params={"project_id": "OTHER"}, headers=REVIEWER).status_code == 404
    info = c.get(recipe, params={"project_id": "PRJ-SQ01"}, headers=REVIEWER).json()
    assert info["package_sha256"] is None and info["spec"] == updated["spec"]
    assert info["number"] == "T-16" and info["sha256"] == digest
    with c.app.state.sessions() as db:
        assert db.get(m.Drawing, did).status == "submitted"
        rev = db.get(m.DrawingRevision, rid)
        assert rev.created_by == "AUTHOR" and rev.status == "candidate" and rev.revision_no == 1
        link = db.scalars(select(m.ArtifactLink).where(m.ArtifactLink.owner_id == rid)).one()
        assert link.created_by == "AUTHOR" and link.role == "source" and link.artifact_sha == digest
        edge = db.scalars(select(m.ProvenanceEdge).where(m.ProvenanceEdge.output_id == rid)).one()
        assert edge.artifact_sha == digest and edge.relation == "produced_from"
        assert edge.input_id == "OBJ-Q1" and edge.input_revision == "OREV-OBJ-Q1"
        event = db.scalars(select(m.AuditEvent).where(m.AuditEvent.entity_id == rid)).one()
        assert event.actor_id == "AUTHOR" and event.actor_role == "chip_designer"
        assert event.action == drafts.ACTION and event.metadata_["spec"] == updated["spec"]
        assert event.metadata_["sha256"] == digest and "prompt" not in event.metadata_
    after = counts(c)
    for table in (m.ReviewRecord, m.DrawingRelease, m.DesignDelivery, m.SimulationRun):
        assert after[table] == before[table]


def test_model_opt_in_and_plate_review(client, monkeypatch):
    calls = []
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL", "test-plate")
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL_URL", "http://127.0.0.1:1234/v1/chat/completions")

    def model(prompt, current):
        calls.append((prompt, current))
        return {**current, "parameters": {**current["parameters"], "hole_mm": 3.2}}

    monkeypatch.setattr(drafts.draft_assist, "_model", model)
    first = preview(client, prompt="画 40×30 mm 四孔封装底板，孔径 4 mm，孔中心距边 5 mm")
    assert not calls and first["model"] is None
    prompt = "改成 3.2 mm 小孔"
    result = preview(client, use_model=True, prompt=prompt, spec=first["spec"])
    assert calls == [(prompt, first["spec"])]
    assert result["model"] == "test-plate" and result["engine"] == "local_model"
    raw = client.get(file_url(result), headers=EDITOR).content
    doc = ezdxf.read(io.StringIO(raw.decode("utf-8")))
    holes = doc.blocks["QA_PLATE"].query("CIRCLE")
    assert len(holes) == 4 and all(e.dxf.radius == 1.6 for e in holes)
    candidate = save(client, result).json()
    path = f"/v1/drawing-revisions/{candidate['revision_id']}/review"
    approval = {"decision": "accept", "checks": dict(source=True, units=True, geometry=True, interfaces=True)}
    assert client.post(path, json=approval, headers=EDITOR).status_code == 403
    with client.app.state.sessions() as db:
        db.add(m.Principal(id="REVIEWER", username="review", display_name="审核员"))
        db.commit()
    assert client.post(path, json={"decision": "accept"}, headers=REVIEWER).status_code == 422
    assert client.post(path, json=approval, headers=REVIEWER).status_code == 201
    info = client.get("/v1/drawings/" + candidate["id"], headers=REVIEWER).json()["drawing"]
    assert info["status"] == "verified" and info["current_revision_id"] == candidate["revision_id"]
    assert not info["candidate_revision_id"]
    recipe = client.get(f"{BASE}/revisions/{candidate['revision_id']}", params={"project_id": "PRJ-SQ01"},
                        headers=REVIEWER).json()
    assert recipe["model"] == "test-plate" and prompt not in json.dumps(recipe, ensure_ascii=False)
    reused = preview(client, spec=recipe["spec"], prompt="把孔径改成 3 mm")
    assert reused["spec"]["parameters"]["hole_mm"] == 3 and len(calls) == 1


def test_corrupt_archive_does_not_register_candidate(client):
    draft = preview(client, spec=CHAIN)
    before = counts(client)
    path = client.app.state.storage.path_for(draft["sha256"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"corrupt")
    assert save(client, draft).status_code == 409
    assert counts(client) == before and path.read_bytes() == b"corrupt"


def test_manual_upload_cannot_claim_generated_origin(client):
    created = client.post("/v1/drawings", headers=EDITOR, json={
        **TARGET, "title": "外部绘图", "kind": "measurement_diagram",
    })
    assert created.status_code == 201
    did = created.json()["id"]
    url = f"/v1/drawings/{did}/revisions"
    upload = {"file": ("manual.dxf", b"example", "image/vnd.dxf")}
    reserved = {"source_revision": "  " + drafts.SOURCE + "  "}
    before = counts(client)
    assert client.post(url, headers=EDITOR, data=reserved, files=upload).status_code == 422
    assert counts(client) == before
    accepted = client.post(url, headers=EDITOR, data={"source_revision": "A01"}, files=upload)
    assert accepted.status_code == 201 and accepted.json()["evidence_kind"] == "uploaded"
    rev = accepted.json()["id"]
    with client.app.state.sessions() as db:
        db.add(m.Principal(id="REVIEWER", username="review", display_name="审核员"))
        db.commit()
    review = client.post(f"/v1/drawing-revisions/{rev}/review", headers=REVIEWER, json={
        "decision": "accept", "checks": dict(source=True, units=True, geometry=True, interfaces=True),
    })
    assert review.status_code == 201
    change = client.post("/v1/drawing-changes", headers=EDITOR, json={
        "project_id": TARGET["project_id"], "drawing_id": did, "base_revision_id": rev,
        "scope": "链路", "reason": "调整节点",
    })
    assert change.status_code == 201
    url = f"/v1/drawing-changes/{change.json()['id']}/deliveries"
    before = counts(client)
    assert client.post(url, headers=EDITOR, data=reserved, files=upload).status_code == 422
    assert counts(client) == before


def test_concurrent_repeat_and_duplicate_number_commit_once(client):
    draft = preview(client, spec=CHAIN, number="SIM-1")
    other = preview(client, spec={**CHAIN, "title": "另一版"}, number="SIM-1")
    before = counts(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda d: save(client, d).status_code, [draft, draft]))
    assert sorted(statuses) == [201, 409]
    assert save(client, other).status_code == 409
    after = counts(client)
    for table in (m.Drawing, m.DrawingRevision, m.Artifact, m.ArtifactLink, m.AuditEvent, m.ProvenanceEdge):
        assert after[table] == before[table] + 1
    assert not client.app.state.storage.path_for(other["sha256"]).exists()


def test_auth_scope_rechecked_at_each_step(client):
    c = client
    payload = {**TARGET, "spec": CHAIN}
    assert c.get(BASE + "/capabilities").status_code == 401
    assert c.post(BASE + "/preview", json=payload).status_code == 401
    assert c.post(BASE + "/preview", json=payload, headers=REVIEWER).status_code == 403
    assert c.post(BASE + "/preview", json={**payload, "project_id": "OTHER"}, headers=EDITOR).status_code == 404
    draft = preview(c, spec=CHAIN)
    resume = BASE + "/resume/" + draft["preview_id"]
    assert c.get(resume, params=TARGET, headers=PEER).status_code == 410
    assert c.get(resume, params={"project_id": "OTHER"}, headers=EDITOR).status_code == 409
    resumed = c.get(resume, params=TARGET, headers=EDITOR)
    assert resumed.headers["cache-control"] == "no-store"
    for key in ("sha256", "preview_id", "spec", "object_id", "files"):
        assert resumed.json()[key] == draft[key]
    assert c.post(BASE + "/klayout", json={**TARGET, "preview_id": draft["preview_id"]},
                  headers=EDITOR).status_code == 422
    assert c.get(file_url(draft), headers=PEER).status_code == 410
    assert save(c, draft, headers=PEER).status_code == 410
    with c.app.state.sessions() as db:
        db.add(m.Principal(id="AUTHOR", username="designer", display_name="绘图员"))
        db.add(m.Project(id="OTHER", code="OTHER", name="其他项目"))
        db.flush()
        db.add(m.RoleAssignment(id="GRANT", role_id="chip_designer", principal_id="AUTHOR",
                                project_id="OTHER", granted_by="USR-SYSTEM"))
        db.commit()
    for mode in ("other-project", "revoked", "disabled"):
        with c.app.state.sessions() as db:
            grant = db.get(m.RoleAssignment, "GRANT")
            if mode != "other-project":
                grant.project_id = "PRJ-SQ01"
                grant.revoked_at = datetime.now(timezone.utc) if mode == "revoked" else None
            if mode == "disabled":
                db.get(m.Principal, "AUTHOR").status = "disabled"
            db.commit()
        assert c.post(BASE + "/preview", json=payload, headers=EDITOR).status_code == 403
        assert c.get(file_url(draft), headers=EDITOR).status_code == 403
        assert c.get(resume, params=TARGET, headers=EDITOR).status_code == 403
        assert save(c, draft).status_code == 403


def test_object_revision_freeze_and_expiration(client, monkeypatch):
    draft = preview(client, spec=CHAIN)
    before = counts(client)
    with client.app.state.sessions() as db:
        obj = db.get(m.Object, "OBJ-Q1")
        obj.current_revision_id = None
        db.commit()
        assert save(client, draft).status_code == 409
        assert client.get(file_url(draft), headers=EDITOR).status_code == 409
        obj.current_revision_id = draft["object_revision_id"]
        db.get(m.Configuration, obj.configuration_id).status = "frozen"
        db.commit()
        assert save(client, draft).status_code == 409
        db.get(m.Configuration, obj.configuration_id).status = "active"
        db.commit()
    expired = drafts.monotonic() + drafts.TTL + 1
    monkeypatch.setattr(drafts, "monotonic", lambda: expired)
    assert save(client, draft).status_code == 410
    assert client.get(file_url(draft), headers=EDITOR).status_code == 410
    assert counts(client) == before


def test_invalid_instructions_geometry_and_model_outputs_do_not_reach_cad(client, monkeypatch):
    def no_render(*args, **kwargs):
        pytest.fail("invalid drawing was sent to CAD")

    monkeypatch.setattr(drafts.draft_cad, "render_draft", no_render)
    monkeypatch.setattr(drafts, "_layout", no_render)
    plate = {"kind": "plate", "title": "封装", "nodes": [],
             "parameters": {"width_mm": 40, "height_mm": 30, "hole_mm": 5, "edge_mm": 2}}
    timing = {"kind": "timing", "title": "时序", "nodes": [],
              "parameters": {"pulse_ns": 0, "delay_ns": 50, "readout_ns": 500}}
    before = counts(client)
    for body in [
        {}, {"prompt": " "}, {"prompt": "画链路", "use_model": True}, {"spec": CHAIN, "use_model": True},
        {"prompt": "画链路", "use_model": "false"},
        {"spec": CHAIN, "engine": "forged"}, {"spec": {**CHAIN, "nodes": ["缺节点"]}},
        {"spec": {**CHAIN, "nodes": ["a", "b%%d"]}}, {"spec": {**CHAIN, "title": "a\nb"}},
        {"spec": {**CHAIN, "parameters": {"x": 0}}}, {"spec": plate}, {"spec": timing},
        {"spec": LAYOUT, "object_id": "OBJ-JJA"},
        *({"spec": {**LAYOUT, "parameters": {"gap_um": v}}} for v in ("150", True, 130, 260, 120.5)),
    ]:
        response = client.post(BASE + "/preview", json={**TARGET, **body}, headers=EDITOR)
        assert response.status_code == 422, body
    for spec in (plate, {**CHAIN, "command": "unexpected"}):
        monkeypatch.setattr(drafts.draft_assist, "assist", lambda *a: {"spec": spec, "engine": "local_model", "notes": []})
        assert client.post(BASE + "/preview", json={**TARGET, "prompt": "辅助绘制", "use_model": True},
                           headers=EDITOR).status_code == 422
    assert not client.app.state.draft_previews and counts(client) == before


def test_layout_attaches_checked_bundle_without_changing_reference(client, tmp_path, monkeypatch):
    from scripts import sq01_geometry as geo
    from scripts.build_sq01_cad import write_json

    c = client
    payload = {**TARGET, "spec": LAYOUT}
    assert c.post(BASE + "/preview", json=payload, headers=TESTER).status_code == 403
    assert c.post(BASE + "/preview", json=payload, headers=EDITOR).status_code == 409
    root = tmp_path / "reference" / DIRECTORY
    root.mkdir(parents=True)
    model = geo.geometry()
    model["sources"] = {"pdf": {"pages": {"3": "test", "11": "test"}}}
    write_json(root / FILES["manifest"][0], model)
    geo.export_gds(model, root / FILES["gds"][0])
    geo.export_dxf(model, root / FILES["dxf"][0])
    write_json(root / "checksums.json", {p.name: sha256(p.read_bytes()).hexdigest() for p in root.iterdir()})
    baseline = {p.name: p.read_bytes() for p in root.iterdir()}
    draft = preview(c, spec=LAYOUT)
    from app.v2 import draft_klayout
    conversion = {**TARGET, "preview_id": draft["preview_id"]}
    assert c.post(BASE + "/klayout", json=conversion, headers=TESTER).status_code == 403
    assert c.post(BASE + "/klayout", json=conversion, headers=PEER).status_code == 410
    assert c.post(BASE + "/klayout", json={**conversion, "object_id": "OBJ-R1"},
                  headers=EDITOR).status_code == 409
    with monkeypatch.context() as mp:
        mp.setattr(draft_klayout, "_program", lambda: None)
        assert c.post(BASE + "/klayout", json=conversion, headers=EDITOR).status_code == 503
    if draft_klayout.available():
        converted = c.post(BASE + "/klayout", json=conversion, headers=EDITOR)
        assert converted.status_code == 200, converted.text[:140]
        out = converted.json()
        assert out["layers"] == 8 and out["image"].startswith("data:image/png;base64,")
        assert out["sha256"] == sha256(base64.b64decode(out["oas"])).hexdigest()
    assert draft["reference_sha256"] == sha256(baseline[FILES["manifest"][0]]).hexdigest()
    assert save(c, draft, headers=TESTER).status_code == 403
    assert c.get(file_url(draft, "zip"), headers=TESTER).status_code == 403
    raw = c.get(file_url(draft, "zip"), headers=EDITOR).content
    with ZipFile(io.BytesIO(raw)) as z:
        report = json.loads(z.read("report.json"))
        assert report["gap_checked_nm"] == 160000 and report["changed_layers"] == ["D904_R1"]
        assert z.read(report["trial"] + ".dxf") == c.get(file_url(draft), headers=EDITOR).content
    result = save(c, draft)
    assert result.status_code == 201, result.text
    rid = result.json()["revision_id"]
    recipe = c.get(f"{BASE}/revisions/{rid}", params={"project_id": "PRJ-SQ01"}, headers=EDITOR).json()
    package = sha256(raw).hexdigest()
    assert recipe["package_sha256"] == package
    assert c.get(f"/v1/artifacts/{package}/download", headers=EDITOR).content == raw
    assert {p.name: p.read_bytes() for p in root.iterdir()} == baseline
