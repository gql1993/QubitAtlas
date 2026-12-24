"""Round-trip checks against actual DXF geometry, including source-only deployments."""
from __future__ import annotations

import io
from xml.etree import ElementTree

import ezdxf
import pytest

from app.v2 import draft_cad, drawing_guide


def render(kind, *, nodes=(), **parameters):
    spec = dict(kind=kind, title="第一版设计草图", object_id="OBJ-Q1",
                number="QA-TST-004", nodes=nodes, parameters=parameters)
    result = draft_cad.render_draft(spec)
    assert result["mime"] == "image/svg+xml"
    svg = ElementTree.fromstring(result["preview"])
    assert svg.tag == "{http://www.w3.org/2000/svg}svg"
    assert len(svg.findall(".//{*}path")) > 10
    assert not svg.findall(".//{*}script")
    doc = ezdxf.read(io.StringIO(result["dxf"].decode("utf-8")))
    audit = doc.audit()
    assert doc.dxfversion == "AC1027" and doc.units == ezdxf.units.MM
    assert not audit.errors and not audit.fixes
    space = doc.modelspace()
    ref = space.query('INSERT[name=="QA_TITLE_180X72"]').first
    assert ref.get_attrib_text("DOC_NO") == spec["number"]
    assert ref.get_attrib_text("TITLE") == spec["title"]
    assert ref.get_attrib_text("OBJECT_ID") == spec["object_id"]
    assert "未签发" in ref.get_attrib_text("STAGE_USE")
    if result["reference_sha256"]:
        assert len(ref.attribs) == 28
        assert ref.get_attrib_text("APPROVE") == "未签"
        assert result["reference_sha256"] == drawing_guide._catalog()["frame-a3"]["sha256"]
    return doc, ref, result


@pytest.mark.parametrize("count", [2, 5, 8])
def test_chain_preserves_labels_blocks_and_port_counts(count):
    labels = ["信号源", "混频器", "低通滤波器", "低温衰减器", "Q1", "环形器", "HEMT", "ADC"][:count]
    doc, _, _ = render("chain", nodes=labels)
    refs = [r for r in doc.modelspace().query("INSERT") if r.dxf.name.startswith("QA_NODE_")]
    assert len(refs) == count
    for i, ref in enumerate(refs):
        block = doc.blocks[ref.dxf.name]
        assert labels[i] in {e.dxf.text for e in block.query("TEXT")}
        assert len(block.query("CIRCLE")) == (1 if i in (0, count-1) else 2)


@pytest.mark.parametrize("delay", [0, 20.5])
def test_timing_edges_and_units(delay):
    doc, ref, _ = render("timing", pulse_ns=12, readout_ns=1000, delay_ns=delay)
    assert ref.get_attrib_text("UNIT") == "ns"
    space = doc.modelspace()
    drive, readout = [[e for e in space.query(f'LWPOLYLINE[layer=="QA-{layer}"]')
                       if len(e) == 6][0] for layer in ("SIGNAL", "READOUT")]
    assert (drive[4][0] == readout[1][0]) == (delay == 0)
    labels = {e.dxf.text for e in space.query("TEXT")}
    assert format(1012 + delay, "g") in labels
    assert format(12 + delay, "g") in labels


@pytest.mark.parametrize("w,h", [(40, 30), (320, 140), (47.3, 26.125)])
def test_plate_editable_part_in_real_units_and_paper_dimensions(w, h):
    doc, ref, _ = render("plate", width_mm=w, height_mm=h, hole_mm=4, edge_mm=5)
    assert ref.get_attrib_text("UNIT") == "mm"
    plate = doc.blocks["QA_PLATE"]
    assert plate.units == ezdxf.units.MM
    holes = plate.query("CIRCLE")
    assert {e.dxf.center.xy for e in holes} == {(5, 5, 0), (w-5, 5, 0),
                                                (w-5, h-5, 0), (5, h-5, 0)}
    assert all(e.dxf.radius == 2 for e in holes)
    outline = plate.query("LWPOLYLINE").first
    assert outline.closed
    assert outline.get_points("xy") == [(0, 0), (w, 0), (w, h), (0, h)]
    dims = doc.modelspace().query("DIMENSION")
    assert [e.get_measurement() * e.override()["dimlfac"] for e in dims] == pytest.approx([w, h])
    # The geometry can be accurate while CAD shows a rounded whole number.
    assert [float(doc.blocks[e.dxf.geometry].query("MTEXT").first.text) for e in dims] == [w, h]


def test_source_only_frame_is_identified(tmp_path, monkeypatch):
    monkeypatch.setattr(drawing_guide, "ROOT", tmp_path)
    _, _, result = render("chain", nodes=["本振", "混频器"])
    assert result["reference_sha256"] is None
    assert "简化" in result["checks"][0]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("node", ["\n0\nENDSEC", "%<field>%", "%%c", r"\U+0025"])
def test_labels_do_not_accept_cad_control_sequences(node):
    with pytest.raises(ValueError, match="普通单行"):
        render("chain", nodes=["输入", node])


def test_reject_unrealizable_drafts():
    with pytest.raises(ValueError, match="相交"):
        render("plate", width_mm=40, height_mm=14, hole_mm=4, edge_mm=5)
    with pytest.raises(ValueError, match="延时"):
        render("timing", pulse_ns=40, delay_ns=-1, readout_ns=500)


@pytest.mark.parametrize(("spec", "change", "message"), [
    (dict(kind="chain", nodes=["Q1", "放大器", "ADC"]), {"title": "其他图纸"}, "图签"),
    (dict(kind="chain", nodes=["Q1", "放大器", "ADC"]), {"nodes": ["Q1", "滤波器", "ADC"]}, "节点名称"),
    (dict(kind="timing", parameters=dict(pulse_ns=40, delay_ns=100, readout_ns=500)),
     {"parameters": dict(pulse_ns=80, delay_ns=60, readout_ns=500)}, "时长"),
    (dict(kind="plate", parameters=dict(width_mm=40, height_mm=30, hole_mm=4, edge_mm=5)),
     {"parameters": dict(width_mm=40, height_mm=30, hole_mm=4, edge_mm=6)}, "孔位"),
])
def test_valid_dxf_from_another_draft_is_rejected(spec, change, message):
    request = dict(title="初稿", number="QA-TST-010", object_id="OBJ-Q1", **spec)
    output = draft_cad.render_draft(request)
    with pytest.raises(ValueError, match=message):
        draft_cad._verify(output["dxf"], {**request, **change})
