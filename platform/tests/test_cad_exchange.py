"""Round-trip the generated PLAN fixture without private engineering files."""

from __future__ import annotations

import io

import ezdxf
import pytest
from ezdxf.disassemble import recursive_decompose
from ezdxf.math import Matrix44

from app.v2.cad_exchange import MAX_DXF_BYTES, compare_dxf
from scripts.sq01_geometry import CELLS, TOP, export_dxf, geometry


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    dx = tmp_path_factory.mktemp("cad_roundtrip") / "model.dxf"
    export_dxf(geometry(), dx)
    return dx.read_bytes()


@pytest.fixture
def doc(plan):
    return ezdxf.read(io.StringIO(plan.decode("utf8"), newline=None))


def _save(doc):
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _diff(result):
    return {r["layer"]: r["xor_um2"] for r in result["layers"] if not r["match"]}


def test_reference_and_resave(plan, doc):
    for data in (plan, _save(doc)):
        result = compare_dxf(plan, data)
        assert result["status"] == "match" and result["unit"] == "mm"
        assert result["geometry_match"] and result["semantics_preserved"]
        assert result["blocks_preserved"] and result["ports_preserved"] and result["dimensions_preserved"]
        assert result["contours"] == 24 and not result["issues"]
        assert not result["unknown_layers"]
        assert len(result["layers"]) == 10
        assert all(row["match"] and row["xor_um2"] == 0 for row in result["layers"])


def test_change_junction_marker(plan, tmp_path):
    path = tmp_path / "marker.dxf"
    export_dxf(geometry({"junction_symbol_um": 160}), path)
    r = compare_dxf(plan, path.read_bytes())
    assert r["status"] == "changed" and r["semantics_preserved"]
    # Each marker gains 160² - 140², while four 64 µm rails shorten by 10 µm.
    assert _diff(r) == {"D906_SQUID": 2560, "D907_JJA": 6000, "D908_JJB": 6000}


def test_nested_translation_at_grid_limit(plan, doc):
    inst = doc.blocks[CELLS["squid"]].query('INSERT[name=="A01_JJA"]')[0]
    inst.dxf.insert = (0.000001, 0, 0)
    r = compare_dxf(plan, _save(doc))
    assert _diff(r) == {"D907_JJA": pytest.approx(.28)}
    assert r["blocks_preserved"] and not r["geometry_match"]


def test_inverse_edits_to_scaled_rotated_nested_block(plan, doc):
    # A layer's local data and the nested reference may compensate for each
    # other. Compare the placed result, never the raw child coordinates.
    inst = doc.blocks[CELLS["q1"]].query('INSERT[name=="A01_SQUID"]')[0]
    inst.dxf.insert = (19, 0)
    inst.dxf.rotation = 90
    inst.dxf.xscale = 2
    inst.dxf.yscale = 2
    inv = inst.matrix44()
    inv.inverse()
    for name in ("squid", "jja", "jjb"):
        for contour in doc.blocks[CELLS[name]].query("LWPOLYLINE"):
            contour.transform(inv)
    assert compare_dxf(plan, _save(doc))["geometry_match"]
    # The rotated parent must transform a local shift to a global 1 µm shift.
    doc.blocks[CELLS["squid"]].query('INSERT[name=="A01_JJA"]')[0].dxf.insert = (0.0005, 0)
    assert _diff(compare_dxf(plan, _save(doc))) == {"D907_JJA": 280.0}


def test_exploded_model_loses_editing_structure(plan, doc):
    space = doc.modelspace()
    for item in recursive_decompose(space.query("INSERT")):
        space.add_entity(item.copy())
    space.delete_entity(space.query("INSERT")[0])
    result = compare_dxf(plan, _save(doc))
    assert result["status"] == "changed"
    assert result["geometry_match"] and not _diff(result)
    assert not result["blocks_preserved"] and not result["semantics_preserved"]
    assert result["ports_preserved"] and result["dimensions_preserved"]


def test_remove_a_layer_and_all_its_geometry(plan, doc):
    block = doc.blocks[CELLS["jjb"]]
    block.delete_entity(block[0])
    doc.layers.remove("D908_JJB")
    r = compare_dxf(plan, _save(doc))
    assert _diff(r) == {"D908_JJB": 19600}
    assert r["status"] == "changed" and r["contours"] == 23


def test_new_shape_on_unexpected_layer(plan, doc):
    doc.modelspace().add_lwpolyline([(0, 0), (0, 1), (1, 1)], close=True, dxfattribs={"layer": "EXTRA"})
    r = compare_dxf(plan, _save(doc))
    assert r["status"] == "changed" and not r["geometry_match"]
    assert "EXTRA" in r["unknown_layers"] and _diff(r) == {"EXTRA": 500_000}


@pytest.mark.parametrize("kind", ["hidden", "duplicate", "disclaimer", "leader"])
def test_same_visible_boundaries_but_structure_changed(plan, doc, kind):
    if kind == "hidden":
        doc.layers.get("D905_Q1").off()
    if kind == "duplicate":
        doc.modelspace().add_entity(doc.blocks[CELLS["q1"]][0].copy())
    if kind == "disclaimer":
        doc.modelspace().query('TEXT[layer=="NOTE_ALERT"]')[0].dxf.text = "RELEASED"
    if kind == "leader":
        doc.modelspace().query("LINE")[0].dxf.end = (0, 0, 0)
    r = compare_dxf(plan, _save(doc))
    assert r["geometry_match"] and not r["semantics_preserved"]
    assert r["issues"] and r["status"] == "changed"


@pytest.mark.parametrize("kind", ["deleted", "moved", "value", "display", "leader", "measurement"])
def test_dimension_loss_separate_from_geometry(plan, doc, kind):
    dim = doc.modelspace().query("DIMENSION")[0]
    if kind == "deleted":
        doc.modelspace().delete_entity(dim)
    if kind == "moved":
        dim.dxf.defpoint3 = (12.2, 12.5)
    if kind == "value":
        dim.dxf.text = "13.5"
    if kind == "display":
        dim.get_geometry_block().query("MTEXT")[0].text = "13.5"
    if kind == "leader":
        graphics = dim.get_geometry_block()
        graphics.delete_entity(graphics.query("LINE")[0])
    if kind == "measurement":
        dim.dxf.actual_measurement = 25.5
    r = compare_dxf(plan, _save(doc))
    assert r["status"] == "changed" and r["geometry_match"]
    assert not r["dimensions_preserved"] and r["blocks_preserved"] and r["ports_preserved"]


@pytest.mark.parametrize("kind", ["moved", "renamed", "removed", "insertion"])
def test_displaced_port_anchors(plan, doc, kind):
    label = doc.modelspace().query('TEXT[text=="XY_IN"]')[0]
    if kind == "moved":
        label.transform(Matrix44.translate(.2, 0, 0))
    elif kind == "renamed":
        label.dxf.text = "XY_DRIVE"
    elif kind == "insertion":
        label.dxf.insert = (5, 5)
    else:
        doc.modelspace().delete_entity(label)
    r = compare_dxf(plan, _save(doc))
    assert r["status"] == "changed" and r["geometry_match"]
    assert not r["ports_preserved"] and r["blocks_preserved"] and r["dimensions_preserved"]


@pytest.mark.parametrize("unit,label", [(1,"in"), (0,"unitless"), (13,"um")])
def test_never_guess_units(plan, doc, unit, label):
    doc.units = unit
    r = compare_dxf(plan, _save(doc))
    assert r["status"] == "incompatible" and r["unit"] == label
    assert all(row["xor_um2"] is None for row in r["layers"])


@pytest.mark.parametrize("raw", [b"", b"\0", b"invalid", b"0\nEOF\n"])
def test_unreadable_payload(plan, raw):
    result = compare_dxf(plan, raw)
    assert result["status"] == "incompatible" and result["issues"]
    assert not result["geometry_match"] and not result["semantics_preserved"]


def test_oversized_input(plan):
    assert compare_dxf(plan, b"x" * (MAX_DXF_BYTES+1))["status"] == "incompatible"


@pytest.mark.parametrize("kind", [
    "arc", "open", "width", "cycle", "array", "huge", "crossing", "elevated",
    "nested", "circle", "unknown-line", "xref",
])
def test_fail_closed_when_subtype_is_unsupported(plan, doc, kind):
    poly = doc.blocks[CELLS["jja"]][0]
    if kind == "arc":
        poly[0] = (*poly[0][:4], 1)
    if kind == "open":
        poly.closed = False
    if kind == "width":
        poly.dxf.const_width = .01
    if kind == "cycle":
        doc.blocks[CELLS["jja"]].add_blockref(TOP, (0, 0))
    if kind == "array":
        doc.modelspace().query("INSERT")[0].dxf.row_count = 30_000
    if kind == "huge":
        poly[0] = (1e10, 0)
    if kind == "crossing":
        poly.set_points([(0, 0), (1, 1), (0, 1), (1, 0)])
    if kind == "elevated":
        poly.dxf.elevation = 1
    if kind == "nested":
        parent = doc.blocks[CELLS["jja"]]
        for i in range(20):
            child = doc.blocks.new("MORE_" + str(i))
            parent.add_blockref(child.name, (0, 0))
            parent = child
    if kind == "circle":
        doc.modelspace().add_circle((5, 5), 0.2)
    if kind == "unknown-line":
        doc.modelspace().add_line((1, 0), (2, 0))
    if kind == "xref":
        doc.blocks[CELLS["jja"]].block.dxf.flags = 4
    r = compare_dxf(plan, _save(doc))
    assert r["status"] == "incompatible", r
    assert r["issues"] and not r["geometry_match"]
    assert all(row["xor_um2"] is None for row in r["layers"])
