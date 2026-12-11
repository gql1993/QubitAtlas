"""KLayout enclosure and density DRC checks."""

from __future__ import annotations

import tempfile
from pathlib import Path

import gdstk
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.v2.api import create_v2_app
from app.v2.models import Base
from app.v2.seed import seed_golden_cases


def _client(tmp_path):
    db_path = tmp_path / "drc_advanced.db"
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


def _delivery(client, name):
    return client.post(
        "/v1/design-deliveries",
        json={"project_id": "PRJ-SQ01", "object_id": "OBJ-JJA", "name": name},
    ).json()["id"]


def _gds_bytes(cells: list[tuple[str, list[tuple[int, tuple[float, float], tuple[float, float]]]]]) -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    for name, rectangles in cells:
        cell = gdstk.Cell(name)
        for layer, low, high in rectangles:
            cell.add(gdstk.rectangle(low, high, layer=layer, datatype=0))
        library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def _upload(client, delivery_id, data: bytes):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={"external_revision": "A", "units": "um"},
        files=[("files", ("layout.gds", data, "application/octet-stream"))],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_enclosure_pass_fail_and_missing_other_layers(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload(
        client,
        _delivery(client, "Enclosure"),
        _gds_bytes(
            [
                ("TOP", [(1, (0, 0), (20, 20)), (2, (5, 5), (15, 15))]),
            ]
        ),
    )

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_enclosure",
                    "value": 5,
                    "layers": [[1, 0]],
                    "other_layers": [[2, 0]],
                }
            ]
        },
    )
    assert passed.status_code == 200, passed.text
    assert passed.json()["status"] == "pass"

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_enclosure",
                    "value": 6,
                    "layers": [[1, 0]],
                    "other_layers": [[2, 0]],
                }
            ]
        },
    )
    assert failed.json()["status"] == "fail"
    assert failed.json()["files"][0]["rules"][0]["count"] > 0

    missing = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_enclosure",
                    "value": 5,
                    "layers": [[1, 0]],
                }
            ]
        },
    )
    assert missing.json()["status"] == "blocked"


def test_density_pass_fail(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload(
        client,
        _delivery(client, "Density"),
        _gds_bytes([("TOP", [(1, (0, 0), (10, 5))])]),
    )

    minimum = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_density", "value": 0.5, "layers": [[1, 0]]}]},
    )
    assert minimum.status_code == 200, minimum.text
    rule = minimum.json()["files"][0]["rules"][0]
    assert rule["status"] == "pass"
    assert rule["density"] == 1.0

    maximum = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "max_density", "value": 0.5, "layers": [[1, 0]]}]},
    )
    assert maximum.json()["status"] == "fail"
    assert maximum.json()["files"][0]["rules"][0]["density"] == 1.0


def test_windowed_density(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload(
        client,
        _delivery(client, "Windowed density"),
        _gds_bytes(
            [
                ("TOP", [(1, (0, 0), (10, 5)), (1, (90, 0), (100, 5))]),
            ]
        ),
    )

    minimum = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_density",
                    "value": 0.1,
                    "layers": [[1, 0]],
                    "window": 20,
                    "step": 20,
                }
            ]
        },
    )
    assert minimum.status_code == 200, minimum.text
    rule = minimum.json()["files"][0]["rules"][0]
    assert rule["status"] == "fail"
    assert rule["window_count"] > 1
    assert rule["density_min"] == 0.0
    assert rule["violations"]

    maximum = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "max_density",
                    "value": 0.5,
                    "layers": [[1, 0]],
                    "window": 20,
                    "step": 20,
                }
            ]
        },
    )
    assert maximum.json()["status"] == "pass"
    assert maximum.json()["files"][0]["rules"][0]["density_max"] <= 0.5


def _upload_bytes(client, delivery_id, data: bytes, filename="layout.gds"):
    response = client.post(
        f"/v1/design-deliveries/{delivery_id}/revisions",
        data={"external_revision": "A", "units": "um"},
        files=[("files", (filename, data, "application/octet-stream"))],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _gds_hole() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    outer = gdstk.rectangle((0, 0), (20, 20), layer=1, datatype=0)
    inner = gdstk.rectangle((8, 8), (12, 12), layer=1, datatype=0)
    cell.add(*gdstk.boolean(outer, inner, "not", layer=1, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def test_via_count_and_via_enclosure(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload_bytes(
        client,
        _delivery(client, "Via rules"),
        _gds_bytes(
            [
                ("TOP", [(1, (0, 0), (25, 25)), (3, (5, 5), (10, 10)), (3, (12, 12), (17, 17))]),
            ]
        ),
    )

    count_pass = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_via_count", "value": 2, "layers": [[3, 0]]}]},
    )
    assert count_pass.json()["status"] == "pass"
    count_fail = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_via_count", "value": 3, "layers": [[3, 0]]}]},
    )
    assert count_fail.json()["status"] == "fail"

    enclosure = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "via_enclosure",
                    "value": 5,
                    "layers": [[1, 0]],
                    "other_layers": [[3, 0]],
                }
            ]
        },
    )
    assert enclosure.status_code == 200
    assert enclosure.json()["status"] == "pass"


def test_min_hole_rule(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload_bytes(
        client, _delivery(client, "Hole rules"), _gds_hole()
    )

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_hole", "value": 5, "layers": [[1, 0]]}]},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "fail"
    assert failed.json()["files"][0]["rules"][0]["hole_count"] == 1

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_hole", "value": 3, "layers": [[1, 0]]}]},
    )
    assert passed.json()["status"] == "pass"


def test_antenna_area_ratio_proxy(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload_bytes(
        client,
        _delivery(client, "Antenna proxy"),
        _gds_bytes(
            [
                ("TOP", [(1, (0, 0), (10, 5)), (4, (0, 0), (5, 2))]),
            ]
        ),
    )

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "antenna_ratio",
                    "value": 10,
                    "layers": [[1, 0]],
                    "other_layers": [[4, 0]],
                }
            ]
        },
    )
    assert passed.status_code == 200, passed.text
    rule = passed.json()["files"][0]["rules"][0]
    assert rule["status"] == "pass"
    assert rule["method"] == "area_ratio_proxy"
    assert rule["ratio"] == 5.0

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "antenna_ratio",
                    "value": 4,
                    "layers": [[1, 0]],
                    "other_layers": [[4, 0]],
                }
            ]
        },
    )
    assert failed.json()["status"] == "fail"


def test_via_array_per_metal(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload_bytes(
        client,
        _delivery(client, "Via array"),
        _gds_bytes(
            [
                (
                    "TOP",
                    [
                        (1, (0, 0), (20, 10)),
                        (1, (30, 0), (50, 10)),
                        (3, (2, 2), (4, 4)),
                        (3, (8, 2), (10, 4)),
                        (3, (32, 2), (34, 4)),
                    ],
                )
            ]
        ),
    )

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_via_per_metal",
                    "value": 2,
                    "layers": [[1, 0]],
                    "other_layers": [[3, 0]],
                }
            ]
        },
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "fail"
    assert failed.json()["files"][0]["rules"][0]["violations"][0]["via_count"] == 1

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={
            "rules": [
                {
                    "type": "min_via_per_metal",
                    "value": 1,
                    "layers": [[1, 0]],
                    "other_layers": [[3, 0]],
                }
            ]
        },
    )
    assert passed.json()["status"] == "pass"


def _gds_two_holes() -> bytes:
    library = gdstk.Library(name="LIB", unit=1e-6, precision=1e-9)
    cell = gdstk.Cell("TOP")
    outer = gdstk.rectangle((0, 0), (30, 20), layer=1, datatype=0)
    first = gdstk.rectangle((5, 5), (9, 9), layer=1, datatype=0)
    second = gdstk.rectangle((15, 5), (19, 9), layer=1, datatype=0)
    cell.add(*gdstk.boolean(outer, [first, second], "not", layer=1, datatype=0))
    library.add(cell)
    with tempfile.NamedTemporaryFile(suffix=".gds", delete=False) as handle:
        path = handle.name
    try:
        library.write_gds(path)
        return Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)


def test_hole_spacing(tmp_path):
    client = _client(tmp_path)
    revision_id = _upload_bytes(
        client, _delivery(client, "Hole spacing"), _gds_two_holes()
    )

    failed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_hole_space", "value": 8, "layers": [[1, 0]]}]},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "fail"
    assert failed.json()["files"][0]["rules"][0]["hole_count"] == 2

    passed = client.post(
        f"/v1/design-delivery-revisions/{revision_id}/drc-check",
        json={"rules": [{"type": "min_hole_space", "value": 4, "layers": [[1, 0]]}]},
    )
    assert passed.json()["status"] == "pass"
