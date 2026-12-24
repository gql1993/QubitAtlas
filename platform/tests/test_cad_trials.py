"""Exercise the same local API used by browser and MCP, without private engineering files."""

import hashlib
import io
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.v2.api import create_v2_app
from app.v2.device_concept import DIRECTORY, FILES
from scripts import sq01_geometry as geo
from scripts.build_sq01_cad import write_json

BASE = "/v1/device/cad"
PROJECT = {"project_id": "PRJ-SQ01"}


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("trial")
    app = create_v2_app(f"sqlite:///{(root/'test.db').as_posix()}", data_dir=root)
    dest = root/"reference"/DIRECTORY
    dest.mkdir(parents=True)
    model = geo.geometry()
    model["sources"] = {"pdf": {"pages": {"3": "test", "11": "test"}}}
    write_json(dest/FILES["manifest"][0], model)
    geo.export_gds(model, dest/FILES["gds"][0])
    geo.export_dxf(model, dest/FILES["dxf"][0])
    write_json(dest/"checksums.json", {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in dest.iterdir()})
    with TestClient(app) as c:
        yield c, dest
    app.state.engine.dispose()


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")


def upload(c, name, raw):
    return c.post(BASE+"/compare", params=PROJECT, files={"file": (name, raw)})


def test_roundtrip_and_download(sample):
    c, dest = sample
    baseline = {f.name: f.read_bytes() for f in dest.iterdir()}
    info = c.get(BASE+"/info", params=PROJECT).json()
    assert info["gap_um"] == 130 and info["reference_pages"] == [3, 11]
    check = c.get(BASE+"/check", params=PROJECT).json()
    assert check["status"] == "match" and check["contours"] == 24
    assert check["reference_sha256"] == hashlib.sha256(baseline[FILES["dxf"][0]]).hexdigest()
    assert check["checks"]["checked_layers"] == 10 and check["checks"]["different_layers"] == 0
    for gap in (50, 160, 250):
        response = c.post(BASE+"/trial", json={**PROJECT, "gap_um": gap})
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["gap_checked_nm"] == gap*1000
        assert report["changed_layers"] == ["D904_R1"]
        assert report["checks"]["different_layers"] == 0 and report["checks"]["ports_checked"] == 4
        payload = c.get(BASE+"/trial/"+report["trial_id"], params=PROJECT)
        assert hashlib.sha256(payload.content).hexdigest() == report["trial_id"]
        with ZipFile(io.BytesIO(payload.content)) as z:
            assert z.testzip() is None and len(z.namelist()) == 4
            data = json.loads(z.read("report.json"))
            for name, expected in data["sha256"].items():
                assert hashlib.sha256(z.read(name)).hexdigest() == expected
            dxf = z.read(report["trial"]+".dxf")
            assert f"GAP {gap} um".encode() in dxf
            returned = upload(c, "drawing.DXF", dxf).json()
            assert returned["status"] == "changed" and returned["dimensions_preserved"]
            assert [v for v in returned["layers"] if not v["match"]] == report["layer_differences"]
    assert {f.name: f.read_bytes() for f in dest.iterdir()} == baseline


def test_offline_replay_and_target_choice(sample, tmp_path):
    from scripts import cad_replay

    c, dest = sample
    check = c.get(BASE+"/check", params=PROJECT).json()
    trial = c.post(BASE+"/trial", json={**PROJECT, "gap_um": 160}).json()
    payload = c.get(BASE+"/trial/"+trial["trial_id"], params=PROJECT).content
    for name in (cad_replay.BASE, cad_replay.STREAM):
        (tmp_path/name).write_bytes((dest/name).read_bytes())
    (tmp_path/trial["filename"]).write_bytes(payload)
    write_json(tmp_path/"MCP-check.json", {"roundtrip": check, "trial": trial})
    back = tmp_path/"return.dxf"
    with ZipFile(io.BytesIO(payload)) as z:
        back.write_bytes(z.read(cad_replay.TRIAL+".dxf"))
    result = cad_replay.replay(tmp_path, back, 160)
    assert result["comparison"]["status"] == "match"
    assert [result[k]["gap_nm"] for k in ("baseline", "trial")] == [130000, 160000]
    assert cad_replay.replay(tmp_path, back, 130)["comparison"]["status"] == "changed"
    (tmp_path/cad_replay.STREAM).write_bytes(b"replaced")
    with pytest.raises(ValueError, match="摘要"):
        cad_replay.replay(tmp_path)


def test_bad_inputs_and_permissions(sample, monkeypatch):
    c, _ = sample
    for bad in [1, 130, 251, 148.1, True, "156"]:
        assert c.post(BASE+"/trial", json={**PROJECT, "gap_um": bad}).status_code == 422
    assert upload(c, "invalid.exe", b"x").status_code == 422
    assert upload(c, "big.dxf", b"x"*(2*1024**2+1)).status_code == 413
    assert upload(c, "bad.dxf", b"bad").json()["status"] == "incompatible"
    assert c.get(BASE+"/info", params={"project_id": "OTHER"}).status_code == 422
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "review": {"principal_id": "ONE", "roles": ["reviewer"]},
        "designer": {"principal_id": "TWO", "roles": ["chip_designer"]},
    }))
    assert c.get(BASE+"/check", params=PROJECT).status_code == 401
    payload = {**PROJECT, "gap_um": 160}
    review = {"Authorization": "Bearer review"}
    author = {"Authorization": "Bearer designer"}
    assert c.post(BASE+"/trial", json=payload, headers=review).status_code == 403
    tid = c.post(BASE+"/trial", json=payload, headers=author).json()["trial_id"]
    assert c.get(BASE+"/trial/"+tid, params=PROJECT, headers=review).status_code == 404
    assert c.get(BASE+"/trial/"+tid, params=PROJECT, headers=author).status_code == 200


def test_corrupt_reference_unavailable(sample):
    client, dest = sample
    source = dest/FILES["dxf"][0]
    previous = source.read_bytes()
    try:
        source.write_bytes(b"bad")
        assert client.get(BASE+"/check", params=PROJECT).status_code == 409
        assert client.post(BASE+"/trial", json={**PROJECT, "gap_um": 160}).status_code == 409
    finally:
        source.write_bytes(previous)
