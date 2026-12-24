"""Read-only mask extraction, with isolated A01 and delivery fixtures."""
from hashlib import sha256
import json
import math

import gdstk
import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from app.v2 import device_concept, device_layout, models as m
from app.v2.db import create_engine_for_url, create_schema
from app.v2.field_geometry import rasterize, resolve
from app.v2.seed import seed_golden_cases
from scripts import sq01_geometry as geo


PROJECT = "PRJ-SQ01"


@pytest.fixture
def concept(tmp_path):
    dest = tmp_path / "reference" / device_concept.DIRECTORY
    dest.mkdir(parents=True)
    model = geo.geometry()
    (dest / device_concept.FILES["manifest"][0]).write_text(json.dumps(model), encoding="utf8")
    geo.export_gds(model, dest / device_concept.FILES["gds"][0])
    hashes = {f.name: sha256(f.read_bytes()).hexdigest() for f in dest.iterdir()}
    (dest / "checksums.json").write_text(json.dumps(hashes), encoding="utf8")
    return None, ArtifactStore(tmp_path), PROJECT


def test_concept_variant_uses_readback_geometry_and_leaves_baseline_unchanged(concept):
    base = resolve(*concept, {"source": "a01"})
    assert base["gds_sha256"] == base["reference_gds_sha256"] and not base["variant"]
    assert base["area_um2"]["q1"] == 4_682_400.
    assert base["layers"] == {"q1": [905, 0], "r1": [904, 0], "xy": [902, 0], "ground": [909, 0]}
    assert base["gaps_um"] == {"r1_q1": 130., "xy_q1": 120.}
    for pct in (20, 37, 140):
        spec = dict(source="a01", q1_arm_pct=pct, r1_q1_gap_um=190, xy_q1_gap_um=70, r1_width_um=118)
        shape = resolve(*concept, spec)
        assert shape["variant"] and shape["reference_gds_sha256"] == base["gds_sha256"]
        assert shape["gds_sha256"] != base["gds_sha256"] and shape["q1_arm_pct"] == pct
        assert shape["gaps_um"] == {"r1_q1": 190., "xy_q1": 70.}
        assert shape["area_um2"]["r1"] > base["area_um2"]["r1"]
        w, h = 8.4*pct, 7.2*pct
        assert shape["area_um2"]["q1"] == pytest.approx(3260*w + (3540-w)*h)
        x, y = np.array(shape["polygons_um"]["q1"][0]).T
        assert sorted(set(x)) == pytest.approx([4480, 6250-w/2, 6250+w/2, 8020])
        assert sorted(set(y)) == pytest.approx([3400, 5000-h/2, 5000+h/2, 6660])
        assert resolve(*concept, spec)["gds_sha256"] == shape["gds_sha256"]
        assert resolve(*concept, {"source": "a01"}) == base
    for n in (256, 384, 512):
        mask = rasterize(json.loads(json.dumps(base, allow_nan=False)), n)
        assert mask.shape == (n, n) and mask.dtype == np.uint8
        assert set(np.unique(mask)) == {0, 1, 2, 3, 4}
    with pytest.raises(ValueError, match="网格"):
        rasterize(base, 128)


def test_concept_checks_both_hashes_and_geometry(concept, tmp_path):
    folder = tmp_path / "reference" / device_concept.DIRECTORY
    stream = folder / device_concept.FILES["gds"][0]
    geo.export_gds(geo.geometry({"xy_q1_gap_um": 200}), stream)
    with pytest.raises(ValueError, match="摘要"):
        resolve(*concept, {"source": "a01"})
    index = folder / "checksums.json"
    hashes = json.loads(index.read_bytes())
    hashes[stream.name] = sha256(stream.read_bytes()).hexdigest()
    index.write_text(json.dumps(hashes), encoding="utf8")
    with pytest.raises(ValueError, match="参数几何"):
        resolve(*concept, {"source": "a01"})


def test_concept_invalid_spec(concept):
    for change in ({"q1_arm_pct": 19}, {"q1_arm_pct": 141}, {"q1_arm_pct": 65.5},
                   {"q1_arm_pct": True}, {"r1_q1_gap_um": 49}, {"xy_q1_gap_um": 251},
                   {"r1_width_um": 29}, {"q1_layer": 1}):
        with pytest.raises(ValueError):
            resolve(*concept, {"source": "a01", **change})
    with pytest.raises(ValueError):
        resolve(None, concept[1], "OTHER", {"source": "a01"})


@pytest.fixture
def delivery(tmp_path):
    engine = create_engine_for_url("sqlite://")
    create_schema(engine)
    with Session(engine) as session:
        seed_golden_cases(session)
        yield session, ArtifactStore(tmp_path), PROJECT
    engine.dispose()


def _register(delivery, tmp_path, *, edge=30, extra=None, topcell="CHIP", repeats=1):
    session, store, project = delivery
    lib = gdstk.Library(unit=2e-6, precision=1e-9)
    root = lib.new_cell("CHIP")
    cell = lib.new_cell("RES")
    cell.add(gdstk.rectangle((0, 0), (20, 5), layer=10, datatype=4))
    root.add(gdstk.Reference(cell, origin=(edge+5, 0), rotation=math.pi/2,
                            columns=repeats, rows=1, spacing=(25, 0)))
    root.add(gdstk.rectangle((0, 0), (20, 20), layer=11))
    root.add(gdstk.rectangle((0, 30), (10, 40), layer=12))
    root.add(gdstk.rectangle((0, -20), (15, -10), layer=14))
    root.add(gdstk.Label("annotation", (12, 34), layer=15))
    if extra:
        root.add(*extra)
    lib.new_cell("ISOLATED").add(gdstk.rectangle((0, 0), (3, 3), layer=13))
    path = tmp_path / "synthetic.gds"
    lib.write_gds(path)
    blob = store.save_bytes(path.read_bytes(), path.name)
    session.add(m.Artifact(sha256=blob.sha256, byte_size=blob.byte_size, media_type=blob.media_type))
    session.add(m.DesignDelivery(id="DLV-SYNTH", project_id=project, name="Synthetic", object_id="OBJ-CHIP",
                                 candidate_revision_id="REV-SYNTH", status="in_review"))
    session.flush()
    session.add(m.DesignDeliveryRevision(id="REV-SYNTH", delivery_id="DLV-SYNTH", revision_no=1,
                                         external_revision="A", topcell=topcell, status="candidate",
                                         created_by="USR-SYSTEM"))
    session.flush()
    session.add(m.DeliveryFile(id="FILE-SYNTH", filename=blob.filename, byte_size=blob.byte_size,
                               role="gds", delivery_revision_id="REV-SYNTH",
                               artifact_sha=blob.sha256, media_type=blob.media_type))
    session.commit()
    return {"source": "gds", "file_id": "FILE-SYNTH", "sha256": blob.sha256,
            "layers": {"q1": [11, 0], "r1": [10, 4], "xy": [12, 0], "ground": [14, 0]}}


def test_delivery_top_coordinate_transform_unit_and_optional_ground(delivery, tmp_path):
    spec = _register(delivery, tmp_path)
    shape = resolve(*delivery, spec)
    assert shape["topcell"] == "CHIP" and shape["status"] == "candidate"
    assert shape["gds_sha256"] == spec["sha256"]
    assert shape["origin_um"] == [-49., -64.] and shape["side_um"] == 168.
    assert shape["area_um2"] == {"q1": 1600., "r1": 400., "xy": 400., "ground": 600.}
    assert shape["gaps_um"] == {"r1_q1": 20., "xy_q1": 20.}
    mask = rasterize(json.loads(json.dumps(shape, allow_nan=False)), 168)
    assert [mask[y+64, x+49] for x, y in [(0, 0), (60, 0), (0, 60), (0, -40)]] == [1, 2, 3, 4]
    assert mask[64, 89] == 0 and mask[104, 49] == 0
    spec["layers"]["ground"] = None
    assert 4 not in rasterize(resolve(*delivery, spec), 256)


def test_delivery_bad_mapping_and_stale_file(delivery, tmp_path):
    session, store, _ = delivery
    spec = _register(delivery, tmp_path)
    for pair in ([True, 0], [10, 0], [11, 0], [13, 0], [15, 0], [65536, 0], None):
        with pytest.raises(ValueError):
            resolve(*delivery, {**spec, "layers": {**spec["layers"], "xy": pair}})
    with pytest.raises(ValueError, match="摘要"):
        resolve(*delivery, {**spec, "sha256": "a"*64})
    session.get(m.DesignDelivery, "DLV-SYNTH").candidate_revision_id = None
    with pytest.raises(ValueError, match="修订"):
        resolve(*delivery, spec)
    session.rollback()
    store.path_for(spec["sha256"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256"):
        resolve(*delivery, spec)


@pytest.mark.parametrize("args,message", [
    ({"topcell": ""}, "顶层"),
    ({"edge": 20}, "短路"),
    ({"edge": 19}, "短路"),
    ({"repeats": 2}, "连通"),
    ({"repeats": device_layout.MAX_POLYGONS+1}, "超限"),
    ({"extra": [gdstk.rectangle((20, 20), (22, 22), layer=11)]}, "连通"),
    ({"extra": [gdstk.rectangle((20, 0), (26, 1), layer=11),
                gdstk.rectangle((20, 3), (26, 4), layer=11),
                gdstk.rectangle((25, 0), (26, 4), layer=11)]}, "含孔"),
])
def test_reject_ambiguous_or_unsupported_layout(delivery, tmp_path, args, message):
    spec = _register(delivery, tmp_path, **args)
    with pytest.raises(ValueError, match=message):
        resolve(*delivery, spec)


def test_coarse_grid_must_not_short_adjacent_metals(delivery, tmp_path):
    shape = resolve(*delivery, _register(delivery, tmp_path, edge=20.25))
    assert shape["gaps_um"]["r1_q1"] == .5
    with pytest.raises(ValueError, match="相邻导体"):
        rasterize(shape, 64)
    assert set(np.unique(rasterize(shape, 512))) == {0, 1, 2, 3, 4}
