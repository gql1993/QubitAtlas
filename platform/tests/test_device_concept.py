"""An optional local review package must never become measured geometry."""

from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from app.v2.api import create_v2_app
from app.v2.device_concept import DIRECTORY, FILES, referenced_pages
from app.v2.seed import seed_golden_cases
from scripts import sq01_geometry as geo
from scripts.build_sq01_cad import PDF_SHA, prepare, write_json

PROJECT = {"project_id": "PRJ-SQ01"}
BASE = "/v1/device"


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    app = create_v2_app(f"sqlite:///{(tmp_path/'case.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    root = tmp_path / "reference" / DIRECTORY
    root.mkdir(parents=True)
    with TestClient(app) as c:
        yield c, root
    app.state.engine.dispose()


def _fixtures(folder):
    model = geo.geometry()
    model.update(sources={"pdf": {"sha256": "f"*64}}, target_ranges={})
    write_json(folder / FILES["manifest"][0], model)
    geo.export_gds(model, folder / FILES["gds"][0])
    geo.export_dxf(model, folder / FILES["dxf"][0])
    for key in ["zip", "pdf", "dwg"]:
        (folder / FILES[key][0]).write_bytes(b"fixture")
    write_json(folder / "checksums.json", {f.name: sha256(f.read_bytes()).hexdigest() for f in folder.iterdir()})
    return model


def test_separate_review_package_and_digest_checks(sandbox, monkeypatch):
    client, folder = sandbox
    assert client.get(BASE, params=PROJECT).json()["concept"] is None
    assert client.get(BASE+"/concept/gds", params=PROJECT).status_code == 404
    model = _fixtures(folder)
    data = client.get(BASE, params=PROJECT).json()
    assert not data["layouts"] and not data["bindings"] and not data["runs"]
    assert data["concept"]["groups"] == model["groups"]
    assert "历史草案" in data["concept"]["warnings"][0]
    assert len(data["concept"]["files"]) == len(FILES)
    for key, (name, _) in FILES.items():
        res = client.get(BASE+"/concept/"+key, params=PROJECT)
        assert res.content == (folder / name).read_bytes()
        assert name in res.headers["content-disposition"] and res.headers["cache-control"] == "no-store"
    assert client.get(BASE+"/concept/other", params=PROJECT).status_code == 404
    assert client.get(BASE+"/concept/pdf", params={"project_id": "PRJ-OTHER"}).status_code == 422
    (folder / FILES["pdf"][0]).write_bytes(b"changed")
    assert client.get(BASE+"/concept/pdf", params=PROJECT).status_code == 409
    data = client.get(BASE, params=PROJECT).json()
    assert "pdf" not in {f["key"] for f in data["concept"]["files"]}
    (folder / FILES["manifest"][0]).write_text("{}", encoding="utf8")
    data = client.get(BASE, params=PROJECT).json()
    assert data["concept"] is None and data["warnings"]
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    assert client.get(BASE+"/concept/gds", params=PROJECT).status_code == 401


def test_reuploading_the_proposal_does_not_authorize_binding(sandbox):
    client, folder = sandbox
    _fixtures(folder)
    resp = client.post("/v1/design-deliveries", json={**PROJECT, "object_id": "OBJ-CHIP", "name": "fixture"})
    payload = (folder / FILES["gds"][0]).read_bytes()
    res = client.post(f"/v1/design-deliveries/{resp.json()['id']}/revisions",
                      data={"external_revision": "fixture", "units": "um", "topcell": geo.TOP},
                      files={"files": ("renamed.gds", payload, "application/octet-stream")})
    assert res.status_code == 201, res.text
    data = client.get(BASE, params=PROJECT).json()
    assert not data["bindings"] and not data["layouts"]
    assert any("概念补绘" in msg for msg in data["warnings"])
    assert client.post(BASE+"/parameters", json={
        **PROJECT, "key": "ic1_na", "value": 20, "unit": "nA", "source_kind": "layout",
        "source_id": "A01_JJA", "source_ref": "fixture",
    }).status_code == 422


def test_revised_source_requires_review(tmp_path):
    (tmp_path/"原理图6.pdf").write_bytes(b"changed")
    (tmp_path/"超导量子工程设计与仿真平台-指标要求.md").write_text("changed", encoding="utf8")
    with pytest.raises(ValueError, match="摘要变化"):
        prepare(tmp_path)


def test_only_cited_pages_can_link_to_proposal(sandbox):
    client, folder = sandbox
    model = _fixtures(folder)
    manifest = folder / FILES["manifest"][0]
    model["sources"]["pdf"] = {"sha256": PDF_SHA, "pages": {"3": "readout", "4": "XY"}}
    write_json(manifest, model)
    write_json(folder / "checksums.json", {manifest.name: sha256(manifest.read_bytes()).hexdigest()})
    index = {**PROJECT, "book": {"sha256": PDF_SHA}, "sheets": [{"page": p} for p in [2, 3, 4, 5]]}
    assert referenced_pages(client.app.state.storage, index) == [3, 4]
    index["book"]["sha256"] = "f"*64
    assert not referenced_pages(client.app.state.storage, index)


def test_changed_port_label_is_detected(tmp_path):
    from klayout import db

    m = geo.geometry()
    gds, dxf = tmp_path/"CAD.gds", tmp_path/"CAD.dxf"
    geo.export_gds(m, gds)
    geo.export_dxf(m, dxf)
    layout = db.Layout()
    layout.read_bytes(gds.read_bytes())
    layout.top_cell().shapes(layout.find_layer(998, 0)).insert(db.Text("WRONG", 0, 0))
    layout.write(str(gds))
    with pytest.raises(ValueError, match="端口"):
        geo.verify(m, gds, dxf)
