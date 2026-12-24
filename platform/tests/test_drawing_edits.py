"""A01 recognition → intent → actual CAD output → two-grid feedback → candidate, on temporary data."""
from hashlib import sha256
import io
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2 import device_solver, models as m
from app.v2.api import create_v2_app
from app.v2.device_concept import DIRECTORY, FILES
from app.v2.seed import seed_golden_cases
from scripts import sq01_geometry as geo
from scripts.build_sq01_cad import write_json


BASE = "/v1/drawing-edits"
DRAFTS = "/v1/drawing-drafts"
PROJECT = {"project_id": "PRJ-SQ01"}
TARGET = {**PROJECT, "object_id": "OBJ-Q1"}
A01 = {**PROJECT, "revision_id": None, "page": 1}
EDITOR = {"Authorization": "Bearer designer"}
PEER = {"Authorization": "Bearer peer"}
TESTER = {"Authorization": "Bearer tester"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "designer": {"principal_id": "AUTHOR", "roles": ["chip_designer"]},
        "peer": {"principal_id": "PEER", "roles": ["chip_designer"]},
        "tester": {"principal_id": "AUTHOR", "roles": ["test_engineer"]},
    }))
    for key in ("QUBITATLAS_DRAFT_MODEL_URL", "QUBITATLAS_DRAFT_MODEL", "QUBITATLAS_DRAFT_MODEL_KEY"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "reference" / DIRECTORY
    root.mkdir(parents=True)
    model = geo.geometry()
    model["sources"] = {"pdf": {"pages": {"3": "fixture", "11": "fixture"}}}
    write_json(root / FILES["manifest"][0], model)
    geo.export_gds(model, root / FILES["gds"][0])
    geo.export_dxf(model, root / FILES["dxf"][0])
    write_json(root / "checksums.json", {f.name: sha256(f.read_bytes()).hexdigest() for f in root.iterdir()})
    app = create_v2_app("sqlite:///" + (tmp_path / "edits.db").as_posix(), data_dir=tmp_path)
    try:
        with app.state.sessions() as db:
            seed_golden_cases(db)
        with TestClient(app) as c:
            yield c
    finally:
        app.state.engine.dispose()


def post(c, action, body):
    response = c.post(BASE + "/" + action, json=body, headers=EDITOR)
    assert response.status_code == 200, response.text[:512]
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def counts(c):
    with c.app.state.sessions() as db:
        return {t: db.scalar(select(func.count()).select_from(t)) for t in (
            m.Drawing, m.DrawingRevision, m.Artifact, m.ArtifactLink, m.AuditEvent, m.ProvenanceEdge,
            m.DrawingRelease, m.ReviewRecord, m.SimulationRun, m.DesignDelivery)}


def plan_request(source, prompt="把 R1 与 Q1 的间隙增加 30 微米"):
    return {**source["source"], "fingerprint": source["fingerprint"], "prompt": prompt, "use_model": False}


def test_layout_feedback_is_for_the_downloaded_cad_and_saved_candidate(client, tmp_path):
    c = client
    root = tmp_path / "reference" / DIRECTORY
    baseline = {p.name: p.read_bytes() for p in root.iterdir()}
    initial = counts(c)
    source = post(c, "recognize", A01)
    assert source["mode"] == "layout" and source["value"] == 130 and source["object_id"] == "OBJ-Q1"
    assert source["dxf_sha256"] == sha256(baseline[FILES["dxf"][0]]).hexdigest()
    plan = post(c, "plan", plan_request(source))
    intent = plan["intent"]
    assert intent["operation"] == "increase" and intent["before"] == 130 and intent["target"] == 160
    assert intent["parameter"] == "gap_um" and intent["engine"] == "local_classifier"
    preview = post(c, "execute", {**PROJECT, "plan_id": plan["plan_id"], "grid": 512})
    assert preview["object_id"] == "OBJ-Q1" and set(preview["files"]) == {"dxf", "zip", "json"}
    edit = preview["edit"]
    assert edit["intent"] == intent and edit["before_sha256"] == source["dxf_sha256"]
    assert edit["readback"]["gap_checked_nm"] == 160000
    assert [l["layer"] for l in edit["readback"]["layers"]] == ["D904_R1"]
    feedback = edit["feedback"]
    assert feedback["kind"] == "layout" and feedback["evidence_kind"] == "concept"
    assert feedback["status"] == "mesh_sensitive" and feedback["warnings"]
    assert feedback["sha256"] == device_solver.digest({k: v for k, v in feedback.items() if k != "sha256"})
    assert feedback["before"]["gds_sha256"] == sha256(baseline[FILES["gds"][0]]).hexdigest()
    assert feedback["after"]["gap_um"] == 160 and feedback["delta"]["gap_um"] == 30
    assert feedback["delta"]["f01_mhz"] == pytest.approx(
        1000 * (feedback["after"]["f01_ghz"] - feedback["before"]["f01_ghz"]))
    path = f"{DRAFTS}/{preview['preview_id']}/files/"
    assert c.get(path + "json", headers=PEER).status_code == 410
    assert c.get(path + "json", headers=TESTER).status_code == 403
    raw = {ext: c.get(path + ext, headers=EDITOR).content for ext in preview["files"]}
    assert json.loads(raw["json"]) == edit
    assert sha256(raw["json"]).hexdigest() == preview["report_sha256"]
    assert sha256(raw["dxf"]).hexdigest() == preview["sha256"] == edit["after_sha256"]
    assert sha256(raw["zip"]).hexdigest() == edit["package_sha256"]
    with ZipFile(io.BytesIO(raw["zip"])) as bundle:
        trial = json.loads(bundle.read("report.json"))["trial"]
        assert bundle.read(trial + ".dxf") == raw["dxf"]
        assert sha256(bundle.read(trial + ".gds")).hexdigest() == feedback["after"]["gds_sha256"]
    assert counts(c) == initial and not any(c.app.state.storage.root.iterdir())

    body = {**TARGET, "preview_id": preview["preview_id"]}
    saved = c.post(DRAFTS + "/save", json=body, headers=EDITOR)
    assert saved.status_code == 201, saved.text
    rid = saved.json()["revision_id"]
    assert saved.json()["status"] == "candidate" and saved.json()["sha256"] == preview["sha256"]
    recipe = c.get(f"{DRAFTS}/revisions/{rid}", params=PROJECT, headers=EDITOR).json()
    assert recipe["edit"] == edit and recipe["report_sha256"] == preview["report_sha256"]
    with c.app.state.sessions() as db:
        links = list(db.scalars(select(m.ArtifactLink.artifact_sha).where(
            m.ArtifactLink.owner_type == "drawing_revision", m.ArtifactLink.owner_id == rid)))
        assert set(links) == {sha256(data).hexdigest() for data in raw.values()}
    for digest in links:
        assert c.app.state.storage.path_for(digest).read_bytes() in raw.values()
    reloaded = post(c, "recognize", {**A01, "revision_id": rid})
    assert reloaded["mode"] == "layout" and reloaded["value"] == 160
    assert reloaded["dxf_sha256"] == preview["sha256"] and reloaded["fingerprint"] != source["fingerprint"]
    after = counts(c)
    for table in (m.DrawingRelease, m.ReviewRecord, m.SimulationRun, m.DesignDelivery):
        assert after[table] == initial[table]
    assert {p.name: p.read_bytes() for p in root.iterdir()} == baseline


def test_saved_layout_is_the_next_origin_and_requires_an_unchanged_source(client):
    c = client
    original = c.post(DRAFTS + "/preview", headers=EDITOR, json={
        **TARGET, "spec": {"kind": "layout", "title": "已有 A01 变体", "nodes": [], "parameters": {"gap_um": 160}}})
    assert original.status_code == 200, original.text[:512]
    source = original.json()
    saved = c.post(DRAFTS + "/save", headers=EDITOR, json={**TARGET, "preview_id": source["preview_id"]})
    assert saved.status_code == 201, saved.text
    rid = saved.json()["revision_id"]
    old = post(c, "recognize", {**A01, "revision_id": rid})
    plan = post(c, "plan", plan_request(old, "间隙增加 15 微米"))
    assert plan["intent"]["target"] == 175
    candidate = post(c, "execute", {**PROJECT, "plan_id": plan["plan_id"], "grid": 512})
    edit = candidate["edit"]
    assert edit["inputs"][0]["revision_id"] == rid and edit["before_sha256"] == source["sha256"]
    assert edit["reference_package_sha256"] == source["package_sha256"]
    before = edit["feedback"]["before"]
    assert before["gap_um"] == 160 and edit["feedback"]["delta"]["gap_um"] == 15
    package = c.app.state.storage.path_for(source["package_sha256"])
    archived = package.read_bytes()
    with ZipFile(io.BytesIO(archived)) as bundle:
        trial = json.loads(bundle.read("report.json"))["trial"]
        assert sha256(bundle.read(trial + ".gds")).hexdigest() == before["gds_sha256"]

    body = {**TARGET, "preview_id": candidate["preview_id"]}
    initial = counts(c)
    package.write_bytes(archived[:-1] + bytes([archived[-1] ^ 1]))
    assert c.get(f"{DRAFTS}/{candidate['preview_id']}/files/json", headers=EDITOR).status_code == 409
    assert c.get(f"{BASE}/{candidate['preview_id']}/native", headers=EDITOR).status_code == 409
    assert c.post(DRAFTS + "/save", headers=EDITOR, json=body).status_code == 409
    assert counts(c) == initial
    package.write_bytes(archived)
    update = c.post(DRAFTS + "/save", headers=EDITOR, json=body)
    assert update.status_code == 201, update.text
    assert update.json()["id"] != saved.json()["id"]
    with c.app.state.sessions() as db:
        edge = db.scalars(select(m.ProvenanceEdge).where(
            m.ProvenanceEdge.output_id == update.json()["revision_id"],
            m.ProvenanceEdge.input_type == "drawing_revision")).one()
        assert edge.input_id == rid and edge.artifact_sha == source["sha256"]
        assert db.get(m.Drawing, saved.json()["id"]).candidate_revision_id == rid
        assert db.get(m.DrawingRevision, rid).artifact_sha == source["sha256"]


def test_fingerprint_role_plan_ownership_and_source_rechecks(client, tmp_path):
    c = client
    initial = counts(c)
    assert c.post(BASE + "/recognize", json=A01).status_code == 401
    assert c.post(BASE + "/recognize", json=A01, headers=TESTER).status_code == 403
    ctx = post(c, "recognize", A01)
    payload = plan_request(ctx)
    assert c.post(BASE + "/plan", headers=EDITOR, json={**payload, "fingerprint": "0"*64}).status_code == 409
    for prompt in ("把间隙改成 999 微米", "把脉宽改成 32 ns", "间隙改成 160 微米并改线宽 20 微米"):
        assert c.post(BASE + "/plan", headers=EDITOR, json={**payload, "prompt": prompt}).status_code == 422
    plan = post(c, "plan", payload)
    execute = {**PROJECT, "plan_id": plan["plan_id"], "grid": 512}
    assert c.post(BASE + "/execute", headers=PEER, json=execute).status_code == 410
    assert c.post(BASE + "/execute", headers=TESTER, json=execute).status_code == 403
    assert c.post(BASE + "/execute", headers=EDITOR, json={**execute, "project_id": "OTHER"}).status_code == 409
    assert c.post(BASE + "/execute", headers=EDITOR, json={**execute, "target": 180}).status_code == 422
    assert c.post(BASE + "/execute", headers=EDITOR, json={**execute, "grid": 256}).status_code == 422
    (tmp_path / "reference" / DIRECTORY / FILES["dxf"][0]).write_bytes(b"stale")
    assert c.post(BASE + "/execute", headers=EDITOR, json=execute).status_code == 409
    assert counts(c) == initial and not any(c.app.state.storage.root.iterdir())
