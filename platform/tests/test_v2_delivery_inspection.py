"""Real DXF/GDS inspection and automatic delivery checks."""

from __future__ import annotations

import json
import tempfile
from io import StringIO
from pathlib import Path

import ezdxf
import gdstk
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.inspect import inspect_dxf
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "inspection.db"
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


def _delivery(client, name="Inspection delivery"):
    created = client.post(
        "/v1/design-deliveries",
        json={"project_id": "PRJ-SQ01", "object_id": "OBJ-JJA", "name": name},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _dxf_bytes() -> bytes:
    document = ezdxf.new()
    document.header["$INSUNITS"] = 4  # millimeters
    document.layers.add("JJ")
    document.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 5), (0, 5)], close=True
    )
    stream = StringIO()
    document.write(stream)
    return stream.getvalue().encode("utf-8")


def test_inspect_dxf_reads_modern_saved_file(tmp_path):
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = 4
    document.layers.add("JJ")
    msp = document.modelspace()
    msp.add_lwpolyline([(0, 0), (10, 0), (10, 5), (0, 5)], close=True)
    msp.add_text("Rabi timing", dxfattribs={"height": 1})
    path = tmp_path / "timing.dxf"
    document.saveas(path)

    info = inspect_dxf(path.read_bytes())
    assert info["format"] == "dxf"
    assert info["entity_count"] == 2
    assert info["units"] == {"code": 4, "name": "mm"}
    assert "JJ" in info["layers"]
    assert info["extents"]["min"] is not None
    assert info["extents"]["max"][0] >= 10.0


def _gds_bytes() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    cell.add(gdstk.rectangle((0, 0), (10, 5), layer=1, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def _upload(
    client, delivery_id, *, units="mm", topcell="TOP", external="A", layer_number=1
):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": external,
            "units": units,
            "topcell": topcell,
            "layer_table": json.dumps(
                {"layers": [{"number": layer_number, "purpose": "JJ"}]}
            ),
            "port_list": json.dumps({"ports": []}),
            "diff_note": "inspection test",
        },
        files=[
            ("files", ("layout.gds", _gds_bytes(), "application/octet-stream")),
            ("files", ("part.dxf", _dxf_bytes(), "application/dxf")),
        ],
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_dxf_and_gds_inspection_and_auto_check(tmp_path):
    client = _client(tmp_path)
    revision = _upload(client, _delivery(client))

    inspection = client.get(
        f"/v1/design-delivery-revisions/{revision['id']}/inspection"
    )
    assert inspection.status_code == 200, inspection.text
    files = {item["filename"]: item for item in inspection.json()["files"]}
    assert files["part.dxf"]["status"] == "parsed"
    assert files["part.dxf"]["units"]["name"] == "mm"
    assert "JJ" in files["part.dxf"]["layers"]
    assert files["layout.gds"]["status"] == "parsed"
    assert files["layout.gds"]["topcells"] == ["TOP"]
    assert [1, 0] in files["layout.gds"]["layers"]

    checks = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/auto-check"
    )
    assert checks.status_code == 200, checks.text
    result = checks.json()["checks"]
    assert result["source"] == "pass"
    assert result["units"] == "pass"
    assert result["layers"] == "pass"
    assert result["topcell"] == "pass"

    layer = client.get(
        f"/v1/design-delivery-revisions/{revision['id']}/layer-check"
    )
    assert layer.status_code == 200
    assert layer.json()["layer_check"]["passed"] is True
    assert layer.json()["layer_check"]["declared"] == [[1, 0]]
    assert layer.json()["layer_check"]["detected"] == [[1, 0]]


def test_auto_check_detects_unit_and_topcell_mismatch(tmp_path):
    client = _client(tmp_path)
    revision = _upload(
        client,
        _delivery(client, "Mismatch delivery"),
        units="cm",
        topcell="WRONG",
        external="B",
        layer_number=2,
    )
    checks = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/auto-check"
    )
    assert checks.status_code == 200
    result = checks.json()["checks"]
    assert result["source"] == "pass"
    assert result["units"] == "fail"
    assert result["layers"] == "fail"
    assert result["topcell"] == "fail"

    layer = client.get(
        f"/v1/design-delivery-revisions/{revision['id']}/layer-check"
    ).json()["layer_check"]
    assert layer["passed"] is False
    assert layer["missing"] == [[2, 0]]
    assert layer["undeclared"] == [[1, 0]]


def test_dwg_is_reported_unsupported(tmp_path):
    client = _client(tmp_path)
    delivery_id = _delivery(client, "DWG delivery")
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={"external_revision": "DWG-A", "units": "mm"},
        files=[("files", ("part.dwg", b"AC1032 fake dwg", "application/acad"))],
    )
    assert response.status_code == 201, response.text
    revision_id = response.json()["id"]

    inspection = client.get(
        f"/v1/design-delivery-revisions/{revision_id}/inspection"
    )
    item = inspection.json()["files"][0]
    assert item["status"] == "unsupported"
    assert item["format"] == "dwg"


def _gds_bytes_with_label() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    cell.add(gdstk.rectangle((0, 0), (10, 5), layer=1, datatype=0))
    cell.add(gdstk.Label("XY_IN", (0, 0), layer=10, texttype=0))
    cell.add(gdstk.Label("DEBUG_LABEL", (5, 5), layer=11, texttype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def _upload_with_ports(client, delivery_id, port_position):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": "P-A",
            "units": "mm",
            "topcell": "TOP",
            "layer_table": json.dumps({"layers": [{"number": 1}]}),
            "port_list": json.dumps(
                {
                    "layer": [10, 0],
                    "ports": [
                        {
                            "name": "XY_IN",
                            "position": port_position,
                            "direction": "input",
                        }
                    ],
                }
            ),
        },
        files=[
            ("files", ("layout.gds", _gds_bytes_with_label(), "application/octet-stream")),
            ("files", ("part.dxf", _dxf_bytes(), "application/dxf")),
        ],
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_gds_port_check(tmp_path):
    client = _client(tmp_path)
    matching = _upload_with_ports(client, _delivery(client, "Port match"), [0, 0])
    check = client.get(f"/v1/design-delivery-revisions/{matching['id']}/port-check")
    assert check.status_code == 200, check.text
    assert check.json()["port_check"]["passed"] is True
    assert check.json()["port_check"]["declared"]["XY_IN"]["position"] == [0.0, 0.0]
    assert check.json()["port_check"]["detected"].keys() == {"XY_IN"}
    assert check.json()["port_check"]["port_layer"] == [10, 0]

    auto = client.post(f"/v1/design-delivery-revisions/{matching['id']}/auto-check")
    assert auto.json()["checks"]["ports"] == "pass"

    mismatched = _upload_with_ports(client, _delivery(client, "Port mismatch"), [5, 5])
    check = client.get(f"/v1/design-delivery-revisions/{mismatched['id']}/port-check")
    assert check.json()["port_check"]["passed"] is False
    assert check.json()["port_check"]["position_mismatch"][0]["name"] == "XY_IN"


def test_drc_min_area_and_unsupported_rules(tmp_path):
    client = _client(tmp_path)
    revision = _upload(client, _delivery(client, "DRC delivery"))

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": [{"type": "min_area", "value": 100, "layers": [[1, 0]]}]},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "fail"
    assert failed.json()["passed"] is False
    assert failed.json()["files"][0]["rules"][0]["violations"][0]["area"] == 50.0

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": [{"type": "min_area", "value": 10, "layers": [[1, 0]]}]},
    )
    assert passed.json()["status"] == "pass"
    assert passed.json()["passed"] is True

    width_fail = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": [{"type": "min_width", "value": 20, "layers": [[1, 0]]}]},
    )
    assert width_fail.json()["status"] == "fail"
    assert width_fail.json()["files"][0]["engine"] == "klayout"
    assert width_fail.json()["files"][0]["rules"][0]["count"] > 0

    width_pass = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": [{"type": "min_width", "value": 1, "layers": [[1, 0]]}]},
    )
    assert width_pass.json()["status"] == "pass"

    blocked = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": [{"type": "min_area", "value": 1, "layers": [[99, 0]]}]},
    )
    assert blocked.json()["status"] == "blocked"
    assert blocked.json()["passed"] is False

    empty = client.post(
        f"/v1/design-delivery-revisions/{revision['id']}/drc-check",
        json={"rules": []},
    )
    assert empty.status_code == 422


def _gds_port_shape() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    cell.add(gdstk.rectangle((0, 0), (2, 2), layer=10, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def test_port_shape_recognition_without_labels(tmp_path):
    client = _client(tmp_path)
    delivery_id = _delivery(client, "Shape port")
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": "SHAPE-A",
            "units": "um",
            "port_list": json.dumps(
                {
                    "layer": [10, 0],
                    "ports": [
                        {"name": "XY_IN", "position": [1, 1], "direction": "input"}
                    ],
                }
            ),
        },
        files=[
            ("files", ("shape.gds", _gds_port_shape(), "application/octet-stream"))
        ],
    )
    assert response.status_code == 201, response.text
    revision_id = response.json()["id"]

    shapes = client.get(
        f"/v1/design-delivery-revisions/{revision_id}/port-shapes",
        params={"layer": 10, "datatype": 0},
    )
    assert shapes.status_code == 200, shapes.text
    shape = shapes.json()["files"][0]["shapes"][0]
    assert shape["center"] == [1.0, 1.0]
    assert shape["bounding_box"] == [[0.0, 0.0], [2.0, 2.0]]

    check = client.get(
        f"/v1/design-delivery-revisions/{revision_id}/port-check",
        params={"position_tolerance": 0.01},
    )
    assert check.status_code == 200, check.text
    assert check.json()["port_check"]["passed"] is True
    assert check.json()["port_check"]["detection"] == "shape"
    assert check.json()["port_check"]["detected"]["XY_IN"]["position"] == [1.0, 1.0]


def _gds_edge_port() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    cell.add(gdstk.rectangle((0, 0), (20, 20), layer=1, datatype=0))
    cell.add(gdstk.rectangle((0, 8), (2, 12), layer=10, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def _upload_edge_port(client, delivery_id, side, direction="input"):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": "EDGE-A",
            "units": "um",
            "port_list": json.dumps(
                {
                    "layer": [10, 0],
                    "direction_map": {
                        "input": ["left"],
                        "output": ["right"],
                    },
                    "ports": [
                        {
                            "name": "XY_IN",
                            "position": [1, 10],
                            "direction": direction,
                            "side": side,
                        }
                    ],
                }
            ),
        },
        files=[("files", ("edge.gds", _gds_edge_port(), "application/octet-stream"))],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_port_side_inference(tmp_path):
    client = _client(tmp_path)
    matching = _upload_edge_port(client, _delivery(client, "Side match"), "left")
    check = client.get(
        f"/v1/design-delivery-revisions/{matching}/port-check",
        params={"position_tolerance": 0.1, "edge_tolerance": 0.1},
    )
    assert check.status_code == 200, check.text
    assert check.json()["port_check"]["passed"] is True
    assert check.json()["port_check"]["detected"]["XY_IN"]["side"] == "left"

    shapes = client.get(
        f"/v1/design-delivery-revisions/{matching}/port-shapes",
        params={"layer": 10, "datatype": 0, "edge_tolerance": 0.1},
    )
    assert shapes.status_code == 200
    assert shapes.json()["files"][0]["shapes"][0]["side"] == "left"
    assert shapes.json()["files"][0]["shapes"][0]["normal"] == [-1.0, 0.0]

    mismatched = _upload_edge_port(client, _delivery(client, "Side mismatch"), "right")
    check = client.get(
        f"/v1/design-delivery-revisions/{mismatched}/port-check",
        params={"position_tolerance": 0.1, "edge_tolerance": 0.1},
    )
    assert check.json()["port_check"]["passed"] is False
    assert check.json()["port_check"]["orientation_mismatch"][0]["name"] == "XY_IN"

    direction_mismatch = _upload_edge_port(
        client, _delivery(client, "Direction mismatch"), "left", direction="output"
    )
    check = client.get(
        f"/v1/design-delivery-revisions/{direction_mismatch}/port-check",
        params={"position_tolerance": 0.1, "edge_tolerance": 0.1},
    )
    assert check.json()["port_check"]["passed"] is False
    assert check.json()["port_check"]["orientation_mismatch"] == []
    assert check.json()["port_check"]["direction_mismatch"][0]["name"] == "XY_IN"
    assert check.json()["port_check"]["direction_mismatch"][0]["allowed_sides"] == ["right"]
