"""Diff two design-delivery revisions by file and parsed geometry."""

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
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "diff.db"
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


def _delivery(client):
    return client.post(
        "/v1/design-deliveries",
        json={"project_id": "PRJ-SQ01", "object_id": "OBJ-JJA", "name": "Diff delivery"},
    ).json()["id"]


def _dxf(layer: str) -> bytes:
    document = ezdxf.new()
    document.header["$INSUNITS"] = 4
    document.layers.add(layer)
    document.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 5), (0, 5)], close=True
    )
    stream = StringIO()
    document.write(stream)
    return stream.getvalue().encode("utf-8")


def _gds(layer: int, topcell: str) -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell(topcell)
    cell.add(gdstk.rectangle((0, 0), (10, 5), layer=layer, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def _upload(client, delivery_id, *, layer, topcell, dxf_layer, external):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={
            "external_revision": external,
            "units": "mm",
            "topcell": topcell,
            "layer_table": json.dumps({"layers": [{"number": layer}]}),
            "port_list": json.dumps({"ports": []}),
        },
        files=[
            ("files", ("layout.gds", _gds(layer, topcell), "application/octet-stream")),
            ("files", ("part.dxf", _dxf(dxf_layer), "application/dxf")),
        ],
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_delivery_file_and_geometry_diff(tmp_path):
    client = _client(tmp_path)
    delivery_id = _delivery(client)
    first = _upload(
        client, delivery_id, layer=1, topcell="TOP", dxf_layer="JJ", external="A"
    )
    accepted = client.post(
        f"/v1/design-delivery-revisions/{first['id']}/validate",
        json={
            "decision": "accept",
            "checks": {
                "source": "pass",
                "units": "pass",
                "layers": "pass",
                "topcell": "pass",
                "ports": "na",
                "diff": "pass",
            },
        },
    )
    assert accepted.status_code == 201, accepted.text

    _upload(
        client, delivery_id, layer=2, topcell="TOP2", dxf_layer="JJ2", external="B"
    )

    diff = client.get(f"/v1/design-deliveries/{delivery_id}/diff")
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["summary"]["changed"] == 2
    assert set(body["files"]["changed"]) == {"layout.gds", "part.dxf"}
    assert body["files"]["added"] == []
    assert body["files"]["removed"] == []

    geometry = {item["filename"]: item for item in body["geometry"]}
    gds = geometry["layout.gds"]["changes"]
    assert gds["layers_added"] == [[2, 0]]
    assert gds["layers_removed"] == [[1, 0]]
    assert gds["topcells_added"] == ["TOP2"]
    assert gds["topcells_removed"] == ["TOP"]

    dxf = geometry["part.dxf"]["changes"]
    assert dxf["layers_added"] == ["JJ2"]
    assert dxf["layers_removed"] == ["JJ"]
