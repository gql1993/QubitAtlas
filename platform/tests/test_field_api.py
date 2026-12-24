"""Exercise the authenticated, read-only field route using synthetic files."""
from contextlib import contextmanager
from hashlib import sha256
import json

from fastapi.testclient import TestClient
import gdstk
import numpy as np
import pytest
from sqlalchemy import event

from app.v2 import device_concept, device_solver, field_geometry
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from scripts import sq01_geometry as geo


BASE = "/v1/device"
FIELD = BASE + "/field"
PROJECT = {"project_id": "PRJ-SQ01"}
READER = {"Authorization": "Bearer test-reader"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "test-reader": {"principal_id": "USR-TEST-R", "roles": ["reviewer"]},
    }))
    app = create_v2_app(f"sqlite:///{(tmp_path / 'fixture.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


@contextmanager
def _read_only(client):
    """Catch even rolled-back ORM writes and unregistered artifact files."""
    engine = client.app.state.engine
    root = client.app.state.storage.root.parent

    def inventory():
        return {p: sha256(p.read_bytes()).digest() for p in root.rglob("*")
                if p.is_file() and not p.name.startswith("fixture.db")}

    statements = []

    def monitor(conn, cursor, statement, parameters, context, executemany):
        if not statement.lstrip().upper().startswith(("SELECT", "PRAGMA")):
            statements.append(statement)

    before = inventory()
    event.listen(engine, "before_cursor_execute", monitor)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", monitor)
    assert not statements
    assert inventory() == before


def _request(client):
    response = client.get(BASE, params=PROJECT, headers=READER)
    assert response.status_code == 200, response.text
    defaults = response.json()["field_defaults"]
    assert defaults["geometry"]["source"] == "a01"
    return {**PROJECT, **defaults, "grid": 256}


def _solve(client, settings):
    response = client.post(FIELD, json=settings, headers=READER)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result.pop("sha256") == device_solver.digest(result)
    mesh = result["mesh"]
    assert mesh["grid"] == settings["grid"]
    mask = field_geometry.rasterize(result["geometry"], mesh["grid"])
    assert sha256(mask.tobytes()).hexdigest() == mesh["mask_sha256"]
    assert result["request"] == settings
    assert result["solver"]["terminal_order"] == ["Q1", "R1", "XY"]
    assert mesh["max_residual"] <= result["solver"]["residual_limit_v"] * 2
    field = result["field"]
    assert [v["terminal"] for v in field["excitations"]] == result["solver"]["terminal_order"]
    for excitation in field["excitations"]:
        for key in ("potential_v", "field_kv_m"):
            values = np.array(excitation[key])
            assert values.shape == (field["size"], field["size"]) and np.isfinite(values).all()
    return result


def test_authorization_missing_reference_and_validation(client):
    assert client.get(BASE, params=PROJECT).status_code == 401
    settings = _request(client)
    assert client.post(FIELD, json=settings).status_code == 401
    assert client.post(FIELD, json=settings, headers={"Authorization": "Bearer invalid"}).status_code == 401
    with _read_only(client):
        missing = client.post(FIELD, json=settings, headers=READER)
        assert missing.status_code == 422 and "A01" in missing.json()["detail"]
        for invalid in (
            {"project_id": "OTHER"}, {"grid": 32}, {"grid": "512"}, {"grid": True},
            {"medium": {"epsilon_r": 0}}, {"medium": {"substrate_um": 99999}},
            {"circuit": {"termination": "unspecified"}}, {"circuit": {"ic1_na": -1}},
            {"circuit": {"junction_ff": "4"}}, {"circuit": {"capacitance_ff": 99.}},
            {"geometry": {"source": "a01", "q1_arm_pct": 10}},
            {"geometry": {"source": "a01", "r1_q1_gap_um": 300}},
            {"geometry": {"source": "gds", "file_id": "FILE", "sha256": "0"*64,
                          "layers": {"q1": [1, 0], "r1": [2, 0], "xy": [1, 0]}}},
            {"save": True},
        ):
            response = client.post(FIELD, json={**settings, **invalid}, headers=READER)
            assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_box_field_comparison(client, tmp_path):
    settings=client.get(BASE,params=PROJECT,headers=READER).json()["field_defaults"]
    settings.update(PROJECT,geometry=_delivery(client,tmp_path),grid=256)
    args={"field":settings,"thickness_um":.2,"wall":"grounded"}
    endpoint=BASE+"/box-field"
    assert client.post(endpoint,json=args).status_code==401
    with _read_only(client):
        assert client.post(endpoint,json={**args,"thickness_um":0},headers=READER).status_code==422
        data=client.post(endpoint,json=args,headers=READER)
        assert data.status_code==200,data.text[:250]
        doc=data.json()
        digest=doc.pop("sha256")
        assert digest==device_solver.digest(doc)
        a,b,c=doc["rows"]
        assert a["wall"]=="periodic" and b["wall"]==c["wall"]=="grounded"
        assert not a["metal_um"] and not b["metal_um"] and c["metal_um"]==.2
        assert c["energy"]["capacitance_ff"]>b["energy"]["capacitance_ff"]


def _delivery(client, tmp_path):
    lib = gdstk.Library()
    chip = lib.new_cell("CHIP")
    island = lib.new_cell("ISLAND")
    island.add(gdstk.rectangle((0, 0), (240, 180), layer=7, datatype=1))
    chip.add(gdstk.Reference(island, origin=(100, -90)))
    chip.add(gdstk.rectangle((100, 140), (340, 185), layer=8))
    chip.add(gdstk.rectangle((17, -60), (60, 60), layer=9))
    chip.add(gdstk.rectangle((0, -185), (350, -130), layer=10))
    chip.add(gdstk.rectangle((100, 90), (340, 150), layer=11))  # Invalid R1 touching Q1.
    path = tmp_path / "fixture.gds"
    lib.write_gds(path)
    raw = path.read_bytes()
    create = client.post("/v1/design-deliveries", json={
        **PROJECT, "object_id": "OBJ-CHIP", "name": "Synthetic test fixture",
    })
    assert create.status_code == 201, create.text
    upload = client.post(f"/v1/design-deliveries/{create.json()['id']}/revisions",
                         data={"external_revision": "TEST", "units": "um", "topcell": "CHIP"},
                         files={"files": (path.name, raw, "application/octet-stream")})
    assert upload.status_code == 201, upload.text
    info, = client.get(BASE, params=PROJECT, headers=READER).json()["layouts"]
    assert info["sha256"] == sha256(raw).hexdigest() and info["topcell"] == "CHIP"
    return {"source": "gds", "file_id": info["file_id"], "sha256": info["sha256"],
            "layers": {"q1": [7, 1], "r1": [8, 0], "xy": [9, 0], "ground": [10, 0]}}


def test_delivery_to_field_matrix_and_spectrum(client, tmp_path):
    settings = _request(client)
    geometry = settings["geometry"] = _delivery(client, tmp_path)
    settings["circuit"]["junction_ff"] = 2.5
    with _read_only(client):
        result = _solve(client, settings)
        shape, mesh, energy = result["geometry"], result["mesh"], result["energy"]
        assert shape["gds_sha256"] == geometry["sha256"] and shape["status"] == "candidate"
        assert shape["area_um2"]["q1"] == 240*180
        assert shape["gaps_um"] == {"r1_q1": 50., "xy_q1": 40.}
        assert mesh["coarse_matrix_ff"] and mesh["delta_c_percent"] >= 0
        assert mesh["areas_um2"]["ground"] > 0 and mesh["excitations"][0]["planar_ground_fc"] < 0
        matrix = np.asarray(result["matrix_ff"])
        assert matrix.shape == (3, 3) and np.allclose(matrix, matrix.T)
        assert energy["mutual_ff"]["q1_r1"] == -matrix[0, 1] > 0
        assert energy["capacitance_ff"] == pytest.approx(matrix[0, 0] + 2.5)
        assert energy["status"] == "predicted" and energy["can_transfer"]
        direct = device_solver.solve(energy["inputs"])
        assert energy["spectrum"]["f01_ghz"] == pytest.approx(direct["f01_ghz"], abs=1e-7)
        for change, message in (
            ({"sha256": "0"*64}, "摘要"),
            ({"layers": {**geometry["layers"], "r1": [11, 0]}}, "短路"),
            ({"layers": {**geometry["layers"], "xy": [12, 0]}}, "无几何"),
        ):
            bad = {**settings, "geometry": {**geometry, **change}}
            response = client.post(FIELD, json=bad, headers=READER)
            assert response.status_code == 422 and message in response.json()["detail"]


def test_a01_variant_reports_unresolved_coarse_grid(client, tmp_path):
    folder = tmp_path / "reference" / device_concept.DIRECTORY
    folder.mkdir(parents=True)
    model = geo.geometry()
    (folder / device_concept.FILES["manifest"][0]).write_text(json.dumps(model), encoding="utf8")
    geo.export_gds(model, folder / device_concept.FILES["gds"][0])
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    (folder / "checksums.json").write_text(json.dumps(hashes), encoding="utf8")
    settings = _request(client)
    with _read_only(client):
        base = _solve(client, settings)
        settings["geometry"]["q1_arm_pct"] = 20
        result = _solve(client, settings)
        assert result["geometry"]["variant"] and result["geometry"]["status"] == "concept"
        assert result["geometry"]["gds_sha256"] != base["geometry"]["gds_sha256"]
        assert result["geometry"]["reference_gds_sha256"] == base["geometry"]["gds_sha256"]
        assert result["mesh"]["mask_sha256"] != base["mesh"]["mask_sha256"]
        assert result["matrix_ff"][0][0] < base["matrix_ff"][0][0]
        assert result["energy"]["spectrum"]["f01_ghz"] > base["energy"]["spectrum"]["f01_ghz"]
        assert result["energy"]["can_transfer"] and not base["energy"]["can_transfer"]
        assert result["mesh"]["coarse_matrix_ff"] is None and result["mesh"]["delta_c_percent"] is None
        assert any("粗网格" in message for message in result["warnings"])
