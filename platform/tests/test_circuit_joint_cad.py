"""Round-trip electrical roles, explicit grounds and port boundaries in the generated DXF."""
import io
from copy import deepcopy

import ezdxf
import pytest
from reportlab.pdfgen.canvas import Canvas

from app.v2 import circuit_bridge as bridge, circuit_model, draft_topology


def _source(taps=2, ground=True, shared=False, return_marker=False):
    """A synthetic sheet with deliberately reversed JJ enumeration."""
    f = io.BytesIO()
    c = Canvas(f, pagesize=(600, 390), invariant=1)

    def capacitor(x, name, y1=150, y2=330):
        y = (y1+y2)/2
        c.line(x, y1, x, y-3)
        for yy in (y-3, y+3):
            c.rect(x-12, yy, 24, 1, stroke=0, fill=1)
        c.line(x, y+4, x, y2)
        c.drawString(x-29, y-5, name)

    def earth(x):
        c.line(x, 150, x, 120)
        c.lines([(x-half, y, x+half, y) for y, half in ((120,12), (116,8), (112,4))])

    capacitor(80, "Cr")
    capacitor(300, "CJ")
    for x, tag in ((400, "J2"), (500, "J1")):
        c.rect(x-10, 230, 20, 20)
        c.line(x-10, 230, x+10, 250)
        c.line(x-10, 250, x+10, 230)
        c.line(x, 150, x, 230)
        c.line(x, 250, x, 330)
        c.drawString(x+13, 240, tag)
    p = c.beginPath()
    p.moveTo(180, 210)
    for y in range(210, 270, 10):
        p.curveTo(195, y, 195, y+10, 180, y+10)
    c.drawPath(p)
    c.line(180, 150, 180, 210)
    c.line(180, 270, 180, 330)
    c.drawString(199, 238, "Lr")
    if shared:
        c.line(80, 150, 500, 150)
    else:
        c.line(80, 150, 180, 150)
        c.line(300, 150, 500, 150)
    c.line(80, 330, 237, 330)
    for x in (237, 243):
        c.rect(x, 318, 1, 24, stroke=0, fill=1)
    c.line(244, 330, 500, 330)
    c.drawString(220, 347, "Crq")
    if taps:
        capacitor(130, "Ct", 50, 150)
        if taps == 2:
            c.line(80, 50, 180, 50)
            c.circle(76, 50, 4)
            c.circle(184, 50, 4)
        else:
            c.circle(130, 46, 4)
    if ground:
        earth(400)
    if return_marker:
        earth(80)
    c.showPage()
    c.save()
    return draft_topology.analyze(f.getvalue(), "pdf")


def _candidate(graph):
    candidate, = [row for row in circuit_model.discover(graph)["candidates"] if row["kind"] == "coupled"]
    return candidate


def _result(graph, boundary="port_ground"):
    candidate = _candidate(graph)
    fields = {f["key"]:f["example"] for f in candidate["fields"]}
    return dict(candidate=candidate, selection=dict(candidate_id=candidate["id"], origin="example",
                parameters=fields, boundary=boundary, confirmed=True))


def _read(raw):
    return ezdxf.read(io.StringIO(raw.decode("utf-8")))


def _notes(raw):
    return [e.dxf.text for e in _read(raw).modelspace().query('TEXT[layer=="REVIEW"]')]


def test_joint_model_replays_physics_after_redraw():
    g = _source()
    original = deepcopy(g)
    assert g["algorithm"] == "qa-vector-topology/2"
    result = circuit_model.simulate(g, _result(g)["selection"])
    raw = bridge.equivalent(g, result, "a"*64)
    assert raw == bridge.equivalent(g, result, "a"*64) and original == g
    notes = " ".join(_notes(raw))
    assert "FOR REVIEW" in notes and "a"*64 in notes and "EXAMPLE INPUTS" in notes
    assert "GROUNDED PORT" in notes
    for value in ("Ic 20 nA", "Ic 18 nA", "Cq 80 fF", "100 fF", "9 nH", "6 fF", "12 fF", "0.15 Phi0"):
        assert value in notes
    check = draft_topology.analyze(raw, "dxf")
    assert check["algorithm"] == "qa-vector-topology/3"
    assert len(check["components"]) == 10 and len(check["nets"]) == 5
    assert not check["crossings"] and not check["issues"]
    ground, = [c for c in check["components"] if c["kind"] == "ground"]
    assert len(set(ground["evidence"])) == 3
    candidate = _candidate(check)
    assert candidate["labels"] == ["CJ", "J1", "J2", "Cr", "Lr", "Crq", "Ct"]
    assert len(candidate["external"]) == 2
    assert candidate["id"] != result["candidate"]["id"]
    again = circuit_model.simulate(check, _result(check)["selection"])
    assert again["metrics"] == result["metrics"]


def test_no_unsupported_boundary_or_input_text_in_cad():
    g = _source(taps=0)
    result = _result(g, "port_ground")
    with pytest.raises(ValueError, match="边界"):
        bridge.equivalent(g, result, "f"*64)
    result["selection"]["boundary"] = "port_open"
    result["selection"]["parameters"]["crq_ff"] = "1; COMMAND"
    with pytest.raises(ValueError, match="有限数值"):
        bridge.equivalent(g, result, "f"*64)


@pytest.mark.parametrize("kwargs,boundary,note", [
    ({"taps":1}, "port_open", "OPEN PORT"),
    ({"taps":2}, "return_ground", "GROUNDED RETURN"),
    ({"taps":0,"shared":True}, "return_ground", "GROUNDED RETURN"),
    ({"taps":0,"return_marker":True}, "return_ground", "GROUNDED RETURN"),
    ({"taps":0,"ground":False}, "port_open", "OPEN RETURN"),
])
def test_boundary_notes_preserve_only_drawn_connections(kwargs, boundary, note):
    graph = _source(**kwargs)
    result = _result(graph, boundary)
    result["selection"]["origin"] = "manual"
    raw = bridge.equivalent(graph, result, "e"*64)
    notes = " ".join(_notes(raw))
    assert note in notes and "MANUAL INPUTS" in notes
    check = draft_topology.analyze(raw, "dxf")
    old, new = result["candidate"], _candidate(check)
    assert old["labels"] == new["labels"]
    assert len(new["grounds"]) == len(old["grounds"])
    assert len(new["external"]) == kwargs["taps"]
    assert len(check["nets"]) == len(graph["nets"])
    if not kwargs.get("ground",True):
        assert not new["grounds"] and check["algorithm"] == "qa-vector-topology/2"
        assert b"(assumed)" in raw


@pytest.mark.parametrize("damage", ["ground", "bridge", "tap", "label"])
def test_wrong_projection_never_exits_as_a_valid_equivalent(monkeypatch,damage):
    graph = _source()
    original = bridge.drawing_entities._stable_exchange

    def corrupt(doc, seed):
        space = doc.modelspace()
        if damage == "label":
            next(e for e in space.query("TEXT") if e.dxf.text == "J1").dxf.text = "J9"
        elif damage == "tap":
            space.delete_entity(space.query("CIRCLE").first)
        else:
            target = (288,56) if damage == "ground" else (182,168)
            line = next(e for e in space.query("LINE") if e.dxf.start.xy == (*target,0))
            space.delete_entity(line)
        return original(doc, seed)

    monkeypatch.setattr(bridge.drawing_entities, "_stable_exchange", corrupt)
    with pytest.raises(ValueError, match="回读"):
        bridge.equivalent(graph, _result(graph), "c"*64)


@pytest.mark.parametrize("damage", ["offset", "length", "gap", "stem", "contact"])
def test_unreliable_three_lines_not_promoted_to_earth(damage):
    doc = ezdxf.new("R2013")
    space = doc.modelspace()
    space.add_circle((40,100), 1)
    x = 41 if damage == "stem" else 40
    space.add_line((x,99), (x,30))
    space.add_line((28,30), (52,30))
    space.add_line((32,26), (49 if damage == "offset" else 48,26))
    y = 18 if damage == "gap" else 22
    half = 8 if damage == "length" else 4
    space.add_line((40-half,y), (40+half,y))
    if damage == "contact":
        space.add_line((32,26), (32,0))
    raw = io.StringIO()
    doc.write(raw)
    check = draft_topology.analyze(raw.getvalue().encode(),"dxf")
    assert not any(c["kind"] == "ground" for c in check["components"])
    assert check["algorithm"] == "qa-vector-topology/2"
