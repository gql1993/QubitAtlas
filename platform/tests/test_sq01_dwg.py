"""The native DWG writer is an optional CAD dependency."""

from pathlib import Path

import pytest

from scripts.sq01_geometry import geometry
from scripts import sq01_dwg as dwg

ezdwg = pytest.importorskip("ezdwg")


@pytest.mark.parametrize("params", [None, {"die_height_um": 12900, "loop_half_span_um": 420, "r1_width_um": 90}])
def test_native_roundtrip(tmp_path, params):
    path = tmp_path / "PLAN.dwg"
    model = geometry(params)
    result = dwg.export_dwg(model, path)
    assert path.read_bytes()[:6] == b"AC1015"
    assert result["unit"] == "mm" and result["insunits"] == 4
    assert result["layers"] == 10
    assert result["closed_polygons"] == sum(len(g["polygons"]) for g in model["groups"])
    assert result["vertices"] == sum(len(p) for g in model["groups"] for p in g["polygons"])
    assert result["readback_matches"] and not result["autocad_verified"]
    assert result["skipped_entities"] == 0
    doc = ezdwg.read(str(path))
    assert doc.units == "millimeters"
    polylines = list(doc.edit().modelspace().query("LWPOLYLINE"))
    assert all(p.dxf["closed"] for p in polylines)
    actual = {p.dxf["layer"] for p in polylines}
    assert actual == {g["cad_layer"] for g in model["groups"]}
    assert max(y for e in polylines for _, y in e.dxf["points"]) == pytest.approx(model["bbox"][1][1]/1000)
    model["groups"][0]["polygons"][0][0][0] += .01
    with pytest.raises(ValueError, match="顶点"):
        dwg.verify_dwg(model, path)


@pytest.mark.parametrize("bad", ["insunits", "alert"])
def test_bad_artifact_rejected(tmp_path, bad):
    model = geometry()
    drawing = dwg._draw(model)
    if bad == "insunits":
        drawing.header["insunits"] = 6
    else:
        label = next(t for t in drawing.modelspace().query("TEXT") if t.dxf["layer"] == "NOTE_ALERT")
        label.dxf["text"] = "No warning"
    path = tmp_path / "fault.dwg"
    drawing.save(str(path))
    with pytest.raises(ValueError, match="毫米单位|草案标记"):
        dwg.verify_dwg(model, path)


def test_failed_readback_never_overwrites_existing_output(tmp_path, monkeypatch):
    def reject(_model, path: Path):
        assert path.read_bytes()[:6] == b"AC1015"
        raise ValueError("bad file")

    path = tmp_path / "PLAN.dwg"
    path.write_bytes(b"original")
    monkeypatch.setattr(dwg, "verify_dwg", reject)
    with pytest.raises(ValueError, match="bad file"):
        dwg.export_dwg(geometry(), path)
    assert path.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [path]
