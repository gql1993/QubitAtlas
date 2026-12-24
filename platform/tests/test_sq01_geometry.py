"""Checks for concept geometry only. No engineering database or original artwork needed."""

import xml.etree.ElementTree as ET

import ezdxf
import pytest
from klayout import db

from scripts import sq01_geometry as sq


def test_draft_units_ownership_and_references():
    model = sq.geometry()
    assert model["status"] == "concept" and "NOT_MASK" in model["topcell"]
    assert model["unit"] == "µm" and model["bbox"] == [[0, 0], [12500, 12500]]
    assert model["parameters_um"] == sq.DEFAULTS
    groups = {g["key"]: g for g in model["groups"]}
    assert len(groups) == 10
    assert {g["object_id"] for g in groups.values()} == {
        "OBJ-CHIP", "OBJ-Q1", "OBJ-R1", "OBJ-SQUID", "OBJ-JJA", "OBJ-JJB",
    }
    assert {g["layer"] for g in groups.values()} == set(range(900, 910))
    assert groups["q1"]["pages"] == [4, 10, 11]
    for key in ("jja", "jjb"):
        assert groups[key]["object_id"] == "OBJ-" + key.upper()
        assert {1, 2} <= set(groups[key]["pages"])
    assert {p["name"]: p["ref"] for p in model["ports"]} == {
        "READ_IN": None, "READ_OUT": "PORT-CHIP-READ-OUT",
        "XY_IN": "PORT-CHIP-XY-IN", "Z_RESERVE": None,
    }


@pytest.mark.parametrize("values", [
    {"die_width_um": 13000}, {"unknown": 1}, {"z_width_um": 0},
    {"junction_symbol_um": True}, {"read_width_um": 88.0}, {"read_width_um": "88"},
    {"xy_width_um": -10}, {"xy_width_um": 181}, {"r1_width_um": 29},
    {"read_r1_gap_um": 49}, {"r1_q1_gap_um": 251}, {"xy_q1_gap_um": 15},
    {"die_height_um": 11499}, {"die_height_um": 13501}, {"loop_half_span_um": 501},
    {"loop_rail_um": 39}, {"loop_rail_um": 80, "junction_symbol_um": 80},
    {"z_loop_offset_um": 94}, {"z_loop_offset_um": 561},
])
def test_invalid_drawing_parameters(values):
    with pytest.raises(ValueError):
        sq.geometry(values)


def _export(tmp_path, values=None):
    model = sq.geometry(values)
    gds, dxf = tmp_path / "sq01.gds", tmp_path / "sq01.dxf"
    sq.export_gds(model, gds)
    sq.export_dxf(model, dxf)
    return model, gds, dxf


@pytest.mark.parametrize("values", [
    {},
    {
        "die_height_um": 11500, "read_width_um": 175, "xy_width_um": 45, "z_width_um": 65,
        "r1_width_um": 101, "read_r1_gap_um": 68, "r1_q1_gap_um": 117, "xy_q1_gap_um": 209,
        "z_loop_offset_um": 215, "loop_half_span_um": 420, "loop_rail_um": 48,
        "junction_symbol_um": 91,
    },
    {
        "die_height_um": 13500, "read_width_um": 180, "r1_width_um": 180,
        "read_r1_gap_um": 250, "r1_q1_gap_um": 250, "xy_q1_gap_um": 50,
        "loop_half_span_um": 180, "junction_symbol_um": 240, "z_loop_offset_um": 145,
    },
], ids=["default", "half-micron-edges", "limits"])
def test_edited_drawings_physical_gaps_and_topology(tmp_path, values):
    model, gds, dxf = _export(tmp_path, values)
    assert model["parameters_um"] == {**sq.DEFAULTS, **values}
    report = sq.verify(model, gds, dxf)
    assert report["checked_layers"] == 10 and report["different_layers"] == 0
    assert report["ports_checked"] == 4 and report["dxf_audit_errors"] == 0
    layout = db.Layout()
    layout.read(str(gds))
    top = layout.top_cell()
    assert layout.cells() == 11 and top.name == model["topcell"]
    assert layout.dbu == pytest.approx(0.001)
    assert {i.cell.name for i in layout.cell(sq.CELLS["q1"]).each_inst()} == {sq.CELLS["squid"]}
    assert {i.cell.name for i in layout.cell(sq.CELLS["squid"]).each_inst()} == {
        sq.CELLS["jja"], sq.CELLS["jjb"],
    }
    labels = [s.text for s in top.shapes(layout.find_layer(998, 0)).each() if s.is_text()]
    assert len(labels) == 4
    assert {s.string: [s.x, s.y] for s in labels} == {
        p["name"]: [v * 1000 for v in p["xy"]] for p in model["ports"]
    }
    assert any("NOT FOR FABRICATION" in s.text.string
               for s in top.shapes(layout.find_layer(999, 0)).each() if s.is_text())
    sources = {e.text for e in ET.parse(gds.with_suffix(".lyp")).iter("source")}
    assert {f"{layer}/0@1" for layer in range(900, 910)} <= sources

    # Measure actual edge separation at one database-unit resolution. Bounding boxes
    # alone are misleading because the READ line has flared ends above the meander.
    regions = {g["key"]: db.Region(top.begin_shapes_rec(layout.find_layer(g["layer"], 0))).merged()
               for g in model["groups"]}
    for a, b, default in (("read", "r1", 156), ("r1", "q1", 130), ("xy", "q1", 120)):
        gap_nm = values.get(f"{a}_{b}_gap_um", default) * 1000
        assert regions[a].separation_check(regions[b], gap_nm).is_empty()
        assert not regions[a].separation_check(regions[b], gap_nm + 1).is_empty()
    # The two JJ markers are parallel links between the island and ground.
    core = regions["q1"] + regions["squid"] + regions["gnd"]
    assert core.merged().count() == 2
    for junction in ("jja", "jjb"):
        assert (core + regions[junction]).merged().count() == 1
    loop = (core + regions["jja"] + regions["jjb"]).merged()
    assert [poly.holes() for poly in loop.each()] == [1]
    assert sum(regions.values(), db.Region()).merged().count() == 6

    doc = ezdxf.readfile(dxf)
    assert doc.units == ezdxf.units.MM
    ms = doc.modelspace()
    assert [e.dxf.name for e in ms.query("INSERT")] == [top.name]
    assert any("NOT FOR FABRICATION" in e.dxf.text for e in ms.query("TEXT"))
    dims = ms.query('DIMENSION[layer=="DIMS_MM"]')
    height_mm = values.get("die_height_um", 12500) / 1000
    assert sorted(e.get_measurement() for e in dims) == pytest.approx(sorted([height_mm, 12.5]))
    for g in model["groups"]:
        polys = doc.blocks[g["cell"]].query("LWPOLYLINE")
        assert len(polys) and all(p.closed and p.dxf.layer == g["cad_layer"] for p in polys)


@pytest.mark.parametrize("target", ["gds", "dxf"])
def test_refuse_edited_electrode(tmp_path, target):
    model, gds, dxf = _export(tmp_path)
    if target == "gds":
        layout = db.Layout()
        layout.read(str(gds))
        layout.cell(sq.CELLS["q1"]).transform(db.Trans(1, 0))  # 1 nm
        layout.write(str(gds))
    else:
        doc = ezdxf.readfile(dxf)
        doc.blocks[sq.CELLS["q1"]].query("LWPOLYLINE").first.translate(0.001, 0, 0)
        doc.saveas(dxf)
    with pytest.raises(ValueError, match="几何不一致.*q1"):
        sq.verify(model, gds, dxf)
