"""Synthetic fixtures only. Test geometric connectivity independently of sheet IDs or title words."""
from __future__ import annotations

from hashlib import sha256
import io
import json

import ezdxf
from reportlab.pdfgen.canvas import Canvas
import pytest

from app.v2 import draft_cad, draft_topology, drawing_guide


def _pdf(draw, *, size=(300, 300), angle=0):
    output = io.BytesIO()
    c = Canvas(output, pagesize=size)
    c.setPageRotation(angle)
    draw(c)
    c.showPage()
    c.save()
    return output.getvalue()


def _dxf(draw):
    doc = ezdxf.new("R2013", setup=False)
    draw(doc.modelspace())
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


def _box(c, label, x, y):
    c.rect(x-20, y-12, 40, 24)
    c.drawCentredString(x, y-3, label)


def _frame(m, label, x, y):
    m.add_lwpolyline([(x-10, y-10), (x+10, y-10), (x+10, y+10), (x-10, y+10)], close=True)
    m.add_text(label, dxfattribs={"insert": (x, y)})


def _check(result):
    assert result["status"] == "candidate"
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    components = {c["id"]: c for c in result["components"]}
    assert len(components) == len(result["components"])
    assert all(c["evidence"] for c in components.values())
    for item in [*components.values(), *result["nets"]]:
        x, y, w, h = item["bbox"]
        assert 0 <= x <= x+w <= 1.000001 and 0 <= y <= y+h <= 1.000001
    for net in result["nets"]:
        assert net["segments"] and net["evidence"]
        for link in net["terminals"]:
            match, = [p for p in components[link["component"]]["ports"] if p["id"] == link["port"]]
            assert match["net"] == net["id"]
            assert all(0 <= x <= 1 for x in match["point"])


def _pairs(result):
    return [set(t["label"] for t in net["terminals"]) for net in result["nets"]]


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("dot", [False, True])
def test_crossing_not_implicitly_connected(dot, angle):
    def draw(c):
        _box(c, "A", 35, 150)
        _box(c, "B", 265, 150)
        _box(c, "C", 150, 265)
        _box(c, "D", 150, 35)
        c.line(55, 150, 245, 150)
        c.line(150, 253, 150, 47)
        if dot:
            c.circle(150, 150, 2.4, fill=1)
    data = _pdf(draw, angle=angle)
    r = draft_topology.analyze(data, "pdf")
    _check(r)
    assert r["sha256"] == sha256(data).hexdigest()
    assert r["viewport"] == "page" and not r["issues"]
    if dot:
        assert _pairs(r) == [{"A", "B", "C", "D"}]
        assert not r["crossings"] and r["junctions"][0]["kind"] == "dot"
        assert r["junctions"][0]["point"] == [.5, .5]
    else:
        assert _pairs(r) == [{"A", "B"}, {"C", "D"}]
        assert not r["junctions"] and len(r["crossings"]) == 1
        assert r["crossings"][0]["point"] == [.5, .5]
    c = next(c for c in r["components"] if c["label"] == "A")
    x, y, w, h = c["bbox"]
    expected = {0: (35, 150), 90: (150, 35), 180: (265, 150), 270: (150, 265)}
    assert ((x+w/2)*300, (y+h/2)*300) == pytest.approx(expected[angle], abs=.1)


def test_nested_pdf_forms_offsets_t_branches_and_open_ends():
    def draw(c):
        c.beginForm("network", 0, 0, 250, 160)
        _box(c, "U1", 30, 30)
        _box(c, "U2", 175, 30)
        _box(c, "U3", 80, 120)
        c.line(50, 30, 155, 30)
        c.line(80, 30, 80, 108)
        c.line(195, 30, 230, 30)
        c.endForm()
        c.translate(15, 10)
        c.scale(.9, .9)
        c.doForm("network")
    r = draft_topology.analyze(_pdf(draw), "pdf")
    _check(r)
    assert _pairs(r) == [{"U1", "U2", "U3"}, {"U2"}]
    assert len(r["junctions"]) == 1 and r["junctions"][0]["kind"] == "branch"
    assert r["junctions"][0]["point"] == pytest.approx([87/300, 1-37/300])
    issue, = r["issues"]
    assert issue["kind"] == "open_end" and issue["net"] == r["nets"][1]["id"]


def test_no_component_short_via_duplicate_junction_outline_and_capacitor():
    def draw(c):
        _box(c, "IN", 40, 150)
        _box(c, "OUT", 260, 150)
        c.line(60, 150, 95, 150)
        for x in (95, 101):
            c.rect(x, 138, 1, 24, stroke=0, fill=1)
        c.drawString(89, 172, "C7")
        c.line(102, 150, 190, 150)
        for _ in range(2):
            c.rect(190, 140, 20, 20)
            c.line(190, 140, 210, 160)
            c.line(190, 160, 210, 140)
        c.drawString(186, 170, "J2")
        c.line(210, 150, 240, 150)
    r = draft_topology.analyze(_pdf(draw), "pdf")
    _check(r)
    assert _pairs(r) == [{"IN", "C7"}, {"C7", "J2"}, {"J2", "OUT"}]
    assert {s["kind"] for s in r["components"]} == {"block", "capacitor", "junction_symbol"}
    assert not r["issues"]


def test_arrows_touch_wire_end_and_component_not_merged_across_gap():
    def draw(c):
        _box(c, "Source", 50, 100)
        _box(c, "Sink", 220, 100)
        c.line(70, 100, 193, 100)
        p = c.beginPath()
        p.moveTo(192, 104)
        p.lineTo(200, 100)
        p.lineTo(192, 96)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        # Near, but electrically separate.
        c.line(140, 104, 140, 130)
    r = draft_topology.analyze(_pdf(draw), "pdf")
    _check(r)
    net, = r["nets"]
    assert [s["direction"] for s in net["terminals"]] == ["out", "in"]
    assert len(net["evidence"]) == 2 and not r["junctions"]


def test_platform_chain_dxf_with_turn_and_explicit_ports(tmp_path, monkeypatch):
    monkeypatch.setattr(drawing_guide, "ROOT", tmp_path / "no-guide")
    labels = ["源", "衰减器", "Q1", "隔离", "放大", "滤波", "采集"]
    data = draft_cad.render_draft(dict(kind="chain", title="测试链路", nodes=labels, parameters={},
                                       object_id="OBJ-X", number="QA-TEST"))["dxf"]
    r = draft_topology.analyze(data, "dxf")
    _check(r)
    assert [item["label"].split()[-1] for item in r["components"]] == labels
    assert len(r["nets"]) == 6 and not r["issues"]
    for net in r["nets"]:
        assert [t["direction"] for t in net["terminals"]] == ["out", "in"]


@pytest.mark.parametrize("dot", [False, True])
def test_dxf_crossing_and_invisible_layers(dot):
    def draw(m):
        for label, x, y in [("A", 0, 50), ("B", 100, 50), ("C", 50, 100), ("D", 50, 0)]:
            _frame(m, label, x, y)
        m.add_line((10, 50), (90, 50))
        m.add_line((50, 90), (50, 10))
        m.doc.layers.add("JUNCTION")
        m.add_circle((50, 50), .6, dxfattribs={"layer": "JUNCTION"})
        if not dot:
            m.doc.layers.get("JUNCTION").off()
    r = draft_topology.analyze(_dxf(draw), "dxf")
    _check(r)
    assert r["viewport"] == "vector_bounds"
    assert _pairs(r) == ([{"A", "B", "C", "D"}] if dot else [{"A", "B"}, {"C", "D"}])


def test_dxf_pins_attribute_transform_and_two_line_electrodes():
    def draw(m):
        block = m.doc.blocks.new("box")
        block.add_lwpolyline([(0, 0), (20, 0), (20, 20), (0, 20)], close=True)
        ref = m.add_blockref("box", (40, 40), dxfattribs={"rotation": 90})
        ref.add_attrib("REFDES", "U1", (80, 150))
        for p, q in zip([(140, 40), (160, 40), (160, 60), (140, 60)],
                        [(160, 40), (160, 60), (140, 60), (140, 40)]):
            m.add_line(p, q)
        m.add_text("U2", dxfattribs={"insert": (150, 50)})
        m.add_line((40, 50), (75, 50))
        m.add_line((75, 40), (75, 60))
        m.add_line((80, 40), (80, 60))
        m.add_line((80, 50), (140, 50))
        m.add_text("C8", dxfattribs={"insert": (75, 70)})
    r = draft_topology.analyze(_dxf(draw), "dxf")
    _check(r)
    assert _pairs(r) == [{"U1", "C8"}, {"U2", "C8"}]
    assert not r["issues"]


def test_text_alone_is_not_network_and_invalid_format_rejected():
    data = _pdf(lambda c: c.drawString(20, 100, "R1-C1-Q1"))
    r = draft_topology.analyze(data, "pdf")
    assert not r["components"] and not r["nets"] and r["status"] == "no_vectors"
    for invalid in [(data, "dxf", 1), (data, "dwg", 1), (data, "pdf", 2), (data, "pdf", False),
                    (data, "pdf", -1), (b"", "pdf", 1), (b"abc", "dxf", 1), (data, "dxf", 2)]:
        with pytest.raises(ValueError):
            draft_topology.analyze(*invalid)


@pytest.mark.parametrize("open_branch", [False, True])
def test_parallel_symbols_require_the_same_two_real_nets(open_branch):
    def draw(c):
        for x, identifier in [(50, "J1"), (140, "J2")]:
            c.rect(x-10, 140, 20, 20)
            c.line(x-10, 140, x+10, 160)
            c.line(x-10, 160, x+10, 140)
            c.drawString(x-9, 166, identifier)
            c.line(x-10, 150, x-23, 150)
            c.line(x+10, 150, x+23, 150)
            c.line(x-23, 150, x-23, 220)
            c.line(x+23, 150, x+23, 90)
        c.line(27, 220, 240, 220)
        c.line(73, 90, 240, 90)
        for y in (145, 151):
            c.rect(228, y, 24, 1, stroke=0, fill=1)
        c.drawString(211, 146, "C5")
        c.line(240, 90, 240, 145)
        c.line(240, 152, 240, 220)
        if open_branch:
            c.line(180, 220, 180, 250)
    r = draft_topology.analyze(_pdf(draw), "pdf")
    _check(r)
    assert len(r["nets"]) == 2
    assert all(set(n) == {"J1", "J2", "C5"} for n in _pairs(r))
    if open_branch:
        assert r["issues"] and not r["parallel_groups"]
    else:
        group, = r["parallel_groups"]
        assert set(group["labels"]) == {"J1", "J2", "C5"}
        assert set(group["nets"]) == {n["id"] for n in r["nets"]}
        assert set(group["components"]) == {c["id"] for c in r["components"]}


def test_two_disconnected_signals_can_share_the_same_name_without_merging():
    def draw(c):
        for y, left, right in [(40, "A", "B"), (170, "C", "D")]:
            _box(c, left, 40, y)
            _box(c, right, 255, y)
            c.line(60, y, 235, y)
            c.drawString(100, y+5, "Read")
            c.drawString(130, y+5, "-")
            c.drawString(135, y+5, "in")
    result = draft_topology.analyze(_pdf(draw), "pdf")
    _check(result)
    assert _pairs(result) == [{"A", "B"}, {"C", "D"}]
    for n in result["nets"]:
        assert n["label"].startswith("Read-in · ")
        assert n["signal"] == "Read-in" and len(n["signal_evidence"]) == 3


def test_ambiguous_signal_name_does_not_attach_or_join_two_nets():
    def draw(m):
        for y in (0, 2):
            for x in (0, 80):
                m.add_lwpolyline([(x-2, y-.8), (x+2, y-.8), (x+2, y+.8), (x-2, y+.8)], close=True)
                m.add_text(f"N{x}{y}", dxfattribs={"insert": (x, y)})
            m.add_line((2, y), (78, y))
        m.add_text("RF_IN", dxfattribs={"insert": (40, 1)})
    result = draft_topology.analyze(_dxf(draw), "dxf")
    assert len(result["nets"]) == 2
    assert all("signal" not in n for n in result["nets"])


def test_unsupported_waveforms_are_not_guessed_as_electrical_nets():
    def draw(m):
        m.add_lwpolyline([(i, i%3) for i in range(300)])
        m.add_text("R1 - Q1", dxfattribs={"insert": (0, 5)})
    result = draft_topology.analyze(_dxf(draw), "dxf")
    assert not result["components"] and not result["nets"]
    assert result["warnings"]


def test_too_many_distinct_wire_segments_fail_closed():
    def draw(c):
        for i in range(2500):
            c.line(15, 15+i/10, 200, 15+i/10)
    with pytest.raises(ValueError, match="密集"):
        draft_topology.analyze(_pdf(draw), "pdf")
