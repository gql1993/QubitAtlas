"""Contract and simulated COM tests only. No AutoCAD process is started or contacted."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace as NS

import pytest

from scripts import dwg_station as station

ORIGINAL = b"AC1024\x00simulated-source"
SAVED = b"AC1032\x00simulated-candidate"
SHA = sha256(ORIGINAL).hexdigest()
JOB = {"schema": station.SCHEMA, "source_sha256": SHA, "handle": "3E3",
       "type": "MTEXT", "layer": "备注", "action": "text", "parameters": {"text": "核对 XY · 24 ns"}}


def test_station_attaches_to_running_application_only(monkeypatch):
    calls = []
    client = ModuleType("win32com.client")
    client.GetActiveObject = lambda progid: calls.append(progid) or "existing"
    client.VARIANT = lambda code, values: (code, values)
    com = NS(CoInitialize=lambda: calls.append("initialize"), CoUninitialize=lambda: calls.append("release"),
             VT_ARRAY=0x2000, VT_R8=5)
    monkeypatch.setattr(station, "os", NS(name="nt"))
    monkeypatch.setitem(station.sys.modules, "pythoncom", com)
    monkeypatch.setitem(station.sys.modules, "win32com", NS(client=client))
    monkeypatch.setitem(station.sys.modules, "win32com.client", client)
    with station._station() as (app, variant):
        assert app == "existing"
        assert variant((1., .5, 0.)) == (0x2005, (1., .5, 0.))
    assert calls == ["initialize", "AutoCAD.Application", "release"]


class Entity(NS):
    def FieldCode(self):
        return self.field

    def GetBulge(self, index):
        return self.bulges[index]

    def Move(self, start, end):
        assert start == ("R8", (0., 0., 0.)) and end[0] == "R8" and end[1][2] == 0
        delta = end[1]
        if self.ObjectName == "AcDbPolyline":
            self.Coordinates = [v + delta[i % 2] for i, v in enumerate(self.Coordinates)]
            return
        for key in ("InsertionPoint", "StartPoint", "EndPoint", "Center", "Coordinates", "TextAlignmentPoint"):
            if hasattr(self, key):
                setattr(self, key, [a+b for a, b in zip(getattr(self, key), delta)])


def entity(native, handle, **values):
    return Entity(ObjectName="AcDb"+native, Handle=handle, Layer="备注", Visible=True,
                  Normal=(0, 0, 1), HasExtensionDictionary=False, Linetype="ByLayer", Lineweight=-1, **values)


class FakeApp:
    Version = "25.1s (simulated)"

    def __init__(self, tmp_path):
        self.folder = tmp_path
        self.source_bytes, self.candidate_bytes = ORIGINAL, SAVED
        self.calls = []
        text = dict(TextString="XY 激励", field="", Height=3., StyleName="STANDARD",
                    Rotation=0., InsertionPoint=(2, 1, 4))
        self.initial = [
            entity("MText", "3E3", Width=35., AttachmentPoint=1, **text),
            entity("Line", "2", StartPoint=(2., 3., 4.), EndPoint=(3., 1., 0.)),
            entity("Ole2Frame", "3"),
            entity("Circle", "4", Radius=4., Center=(0, 5, 0)),
            entity("Text", "5", ScaleFactor=1., Alignment=1, TextAlignmentPoint=(7, 3, 0), **text),
            entity("BlockReference", "6", Name="Q1", Rotation=0., XScaleFactor=1., YScaleFactor=1.,
                   ZScaleFactor=1., InsertionPoint=(14, 15, 0), HasAttributes=False, IsDynamicBlock=False),
            entity("Point", "7", Coordinates=(1, 3, 5)),
            entity("Polyline", "8", Coordinates=(5, 1, 7, 2, 8, 1), Elevation=5., Closed=False,
                   bulges=[0, -.2]),
            entity("Arc", "9", StartAngle=.2, EndAngle=1.5, Center=(0, 0, 0), Radius=4.),
        ]
        self.layer = NS(Lock=False, Freeze=False, LayerOn=True)
        self.block = NS(IsXRef=False)
        self.corrupt = lambda objects: None

    def GetInterfaceObject(self, progid):
        assert progid == "ObjectDBX.AxDbDocument.25"
        dbx = NS()
        self.calls.append(dbx)

        def open_copy(name):
            path = Path(name)
            assert path.parent != self.folder and path.parent.parent == self.folder
            if len(self.calls) == 1:
                assert path.read_bytes() == self.source_bytes
                rows = deepcopy(self.initial)
            else:
                assert path.read_bytes() == self.candidate_bytes
                rows = deepcopy(self.saved)
                self.corrupt(rows)
            dbx.Layers = NS(Item=lambda _: self.layer)
            dbx.Blocks = NS(Item=lambda _: self.block)
            dbx.ModelSpace = NS(Count=len(rows), Item=rows.__getitem__)

            def save_as(destination):
                assert len(self.calls) == 1
                candidate = Path(destination)
                assert not candidate.exists() and candidate.parent == path.parent
                self.saved = deepcopy(rows)
                candidate.write_bytes(self.candidate_bytes)
            dbx.SaveAs = save_as

        dbx.Open = open_copy
        return dbx


@pytest.fixture
def case(tmp_path, monkeypatch):
    source, task, output = (tmp_path / v for v in ("原图.dwg", "task.json", "结果.dwg"))
    app = FakeApp(tmp_path)

    @contextmanager
    def fake():
        yield app, lambda xyz: ("R8", xyz)

    monkeypatch.setattr(station, "_station", fake)
    source.write_bytes(ORIGINAL)
    task.write_text(json.dumps(JOB, ensure_ascii=False), encoding="utf-8")
    return NS(source=source, task=task, output=output, app=app,
              report=tmp_path / "结果.dwg.review.json", listing=tmp_path / "objects.json")


def _revise(case, **changes):
    case.task.write_text(json.dumps({**JOB, **changes}, ensure_ascii=False), encoding="utf-8-sig")
    return station.run(case.source, case.output, case.task)


def test_inspect_only_model_space_without_editing(case):
    assert station.main(["inspect", "--source", str(case.source), "--output", str(case.listing)]) == 0
    result = json.loads(case.listing.read_bytes())
    assert result["schema"] == station.SCHEMA and result["source_sha256"] == SHA
    assert result["entity_count"] == 9 and result["editable_count"] == 8
    assert result["entities"][0]["handle"] == "3E3"
    assert result["entities"][2]["actions"] == []
    assert case.source.read_bytes() == ORIGINAL and not case.output.exists()
    assert len(case.app.calls) == 1 and not hasattr(case.app, "saved")
    assert not list(case.source.parent.glob("qa-dbx-*"))


def test_apply_verified_distinct_dbx_sessions_and_no_overwrite(case):
    argv = ["apply", "--source", str(case.source), "--task", str(case.task), "--output", str(case.output)]
    assert station.main(argv) == 0
    report = json.loads(case.report.read_bytes())
    assert case.source.read_bytes() == ORIGINAL and case.output.read_bytes() == SAVED
    assert report["verified"] and report["candidate_sha256"] == sha256(SAVED).hexdigest()
    assert report["before"]["text"] == "XY 激励"
    assert report["after"]["text"] == JOB["parameters"]["text"]
    assert report["task"] == JOB and report["compared_other_entities"] == 8
    assert len(case.app.calls) == 2 and case.app.calls[0] is not case.app.calls[1]
    assert any("OLE" in m for m in report["warnings"])
    assert station.main(argv) == 1 and len(case.app.calls) == 2


@pytest.mark.parametrize("handle,kind,points", [
    ("3e3", "MTEXT", [[3, -1, 4]]), ("2", "LINE", [[3, 1, 4], [4, -1, 0]]),
    ("4", "CIRCLE", [[1, 3, 0]]), ("5", "TEXT", [[8, 1, 0]]),
    ("6", "INSERT", [[15, 13, 0]]), ("7", "POINT", [[2, 1, 5]]),
    ("8", "LWPOLYLINE", [[6, -1, 5], [8, 0, 5], [9, -1, 5]]),
    ("9", "ARC", [[1, -2, 0]]),
])
def test_move_wcs_preserves_z(case, handle, kind, points):
    result = _revise(case, handle=handle, type=kind, action="move", parameters=dict(dx=1, dy=-2))
    assert result["after"]["points"] == points


@pytest.mark.parametrize("handle,kind", [("4", "CIRCLE"), ("9", "ARC")])
def test_change_radius(case, handle, kind):
    result = _revise(case, handle=handle, type=kind, action="radius", parameters={"radius": 1.5})
    assert result["after"]["radius"] == 1.5


@pytest.mark.parametrize("change", [
    {"schema": "OLD"}, {"source_sha256": "0"*64}, {"handle": "0x3e3"}, {"layer": ""},
    {"command": "anything"}, {"action": "delete"}, {"type": "OLE"},
    {"parameters": {"text": "%<Field>%" }}, {"parameters": {"text": "123\n456"}},
    {"parameters": {"text": r"A\PB"}}, {"parameters": {"text": "%%d"}},
    {"parameters": {"text": "{size}"}}, {"parameters": {"text": "😀"*121}},
    {"action": "move", "parameters": {"dx": True, "dy": 0}},
    {"action": "move", "parameters": {"dx": 0, "dy": float("nan")}},
    {"action": "move", "parameters": {"dx": 0, "dy": 0}},
    {"action": "move", "parameters": {"dx": 0, "dy": 12, "path": "film.dwg"}},
    {"action": "radius", "type": "CIRCLE", "parameters": {"radius": -1}},
])
def test_invalid_task_never_attaches(case, change):
    with pytest.raises(ValueError):
        _revise(case, **change)
    assert not case.app.calls and not case.output.exists()


def test_duplicate_keys_and_preexisting_report_rejected(case):
    with pytest.raises(ValueError, match="重复"):
        station.read_task(b'{"schema":"QA-DWG-STATION/1","schema":"other"}')
    case.report.write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="覆盖"):
        _revise(case)
    assert case.report.read_bytes() == b"keep" and not case.app.calls


@pytest.mark.parametrize("action", [
    lambda c: setattr(c.app.layer, "Lock", True), lambda c: setattr(c.app.layer, "Freeze", True),
    lambda c: setattr(c.app.layer, "LayerOn", False),
    lambda c: setattr(c.app.initial[0], "Normal", [1, 0, 0]),
    lambda c: setattr(c.app.initial[0], "HasExtensionDictionary", True),
    lambda c: setattr(c.app.initial[0], "Visible", False),
    lambda c: setattr(c.app.initial[0], "field", "%<field>%"),
    lambda c: setattr(c.app.initial[0], "TextString", r"line\P2"),
    lambda c: setattr(c.app.initial[0], "Layer", "another"),
    lambda c: setattr(c.app.initial[0], "Handle", "ACE"),
    lambda c: setattr(c.app.initial[0], "ObjectName", "AcDbProxyEntity"),
    lambda c: setattr(c.app.initial[0], "TextString", JOB["parameters"]["text"]),
    lambda c: setattr(c.app.initial[1], "Handle", "3E3"),
])
def test_changed_identity_locks_and_formatting_fail_closed(case, action):
    action(case)
    with pytest.raises(ValueError):
        _revise(case)
    assert not hasattr(case.app, "saved") and not case.output.exists()


@pytest.mark.parametrize("key", ["attribute", "dynamic", "external"])
def test_block_restrictions(case, key):
    if key == "external":
        case.app.block.IsXRef = True
    else:
        setattr(case.app.initial[5], "HasAttributes" if key == "attribute" else "IsDynamicBlock", True)
    with pytest.raises(ValueError):
        _revise(case, handle="6", type="INSERT", action="move", parameters={"dx": 1, "dy": 2})


@pytest.mark.parametrize("damage", [
    lambda items: items.pop(2), lambda items: setattr(items[0], "TextString", "wrong"),
    lambda items: setattr(items[1], "EndPoint", [8, 9, 10]),
    lambda items: setattr(items[2], "Layer", "other"),
    lambda items: setattr(items[7], "bulges", [.1, .2]),
])
def test_readback_failure_publishes_nothing(case, damage):
    case.app.corrupt = damage
    with pytest.raises(ValueError, match="回读|重开"):
        _revise(case)
    assert not case.output.exists() and not case.report.exists() and case.source.read_bytes() == ORIGINAL


def test_detects_original_change_and_output_race(case):
    case.app.corrupt = lambda rows: case.source.write_bytes(ORIGINAL + b"new")
    with pytest.raises(ValueError, match="原件"):
        _revise(case)
    assert case.source.read_bytes() == ORIGINAL + b"new"
    assert not case.report.exists() and not case.output.exists()


def test_no_overwrite_if_destination_appears_during_readback(case):
    case.app.corrupt = lambda rows: case.output.write_bytes(b"external")
    with pytest.raises(FileExistsError):
        _revise(case)
    assert not case.report.exists() and case.output.read_bytes() == b"external"


# Service-side tests replay the JSON receipt. The mock byte prefixes are not native DWG files.
@pytest.fixture
def review_case(case, monkeypatch):
    from app.v2 import station_review as srv
    monkeypatch.setattr(srv.drawings, "capabilities", lambda: {"available": False})
    case.srv = srv
    return case


def _validate(case, **changes):
    files = dict(source=case.source.read_bytes(), candidate=case.output.read_bytes(),
                 task=case.task.read_bytes(), review=case.report.read_bytes())
    return case.srv.validate_review(**{**files, **changes})


def _squid_entities():
    """DXF geometry is reconstructed from the same snapshots as the native readback."""
    a = []

    def add(kind, **kw):
        a.append(entity(kind, format(len(a)+1, "X"), **kw))

    def line(p, q):
        add("Line", StartPoint=(*p, 0), EndPoint=(*q, 0))

    def label(x, name):
        add("Text", TextString=name, field="", Height=4., StyleName="STANDARD", Rotation=0.,
            InsertionPoint=(x+16, 70, 0), ScaleFactor=1., Alignment=0)

    for y in [20, 120]:
        line((40, y), (160, y))
    for y in [67, 73]:
        line((28, y), (52, y))
    label(40, "CJ")
    for x in [40, 100, 160]:
        line((x, 20), (x, 67 if x == 40 else 60))
        line((x, 120), (x, 73 if x == 40 else 80))
        if x == 40:
            continue
        p, q, r, t = (x-10, 60), (x+10, 60), (x+10, 80), (x-10, 80)
        for edge in ((p, q), (q, r), (r, t), (t, p), (p, r), (q, t)):
            line(*edge)
        label(x, "J1" if x == 100 else "J2")
    return a


def _squid(case):
    case.app.initial = _squid_entities()
    _revise(case, handle="19", type="TEXT", parameters=dict(text="J3"))


def test_review_projects_squid_and_preserves_independent_exchange_handles(review_case):
    from app.v2 import draft_topology
    case = review_case
    _squid(case)
    first = _validate(case)
    assert first == _validate(case)
    report = first["report"]
    assert report["trust"] == "inventory_only" and any("未签名" in msg for msg in report["warnings"])
    assert report["target_projected"] and report["simulation_ready"]
    assert report["projected_count"] == 25 and not report["omitted"]
    assert report["dxf_handles"]["19"] == report["before"]["dxf_handle"] == report["after"]["dxf_handle"]
    assert report["before"]["text"] == "J2" and report["after"]["text"] == "J3"
    assert report["task_sha256"] == sha256(case.task.read_bytes()).hexdigest()
    assert report["review_sha256"] == sha256(case.report.read_bytes()).hexdigest()
    assert len(case.app.calls) == 2
    for side, j in (("before", "J2"), ("after", "J3")):
        dxf = first[side + "_dxf"]
        net = draft_topology.analyze(dxf, "dxf")
        assert report[side + "_dxf_sha256"] == net["sha256"]
        group, = net["parallel_groups"]
        assert set(group["labels"]) == {"CJ", "J1", j} and len(net["nets"]) == 2
        assert not net["issues"]
        junction, = [c for c in net["components"] if c["label"] == j]
        assert report["dxf_handles"]["19"] in junction["evidence"]


def test_partial_receipt_never_grants_model_generation(review_case):
    case = review_case
    _revise(case)
    result = _validate(case)
    r = result["report"]
    assert not r["simulation_ready"] and not r["target_projected"]
    assert r["omitted_count"] == 7 and r["projected_count"] == 2
    assert {obj["type"] for obj in r["omitted"]} == {"ARC", "LINE", "MTEXT", "POINT", "INSERT",
                                                      "AcDbOle2Frame", "LWPOLYLINE"}
    assert not r["after"]["dxf_handle"] and r["before"]["handle"] == "3E3"
    assert "AcDbOle2Frame" not in result["after_dxf"].decode()


@pytest.mark.parametrize("op,settings", [
    ("text", {}), ("radius", dict(handle="4", type="CIRCLE", parameters=dict(radius=5))),
    ("move", dict(handle="8", type="LWPOLYLINE", parameters=dict(dx=-7.5, dy=12.))),
])
def test_plane_projection_and_single_edit_boundaries(review_case, op, settings):
    from app.v2.cad_exchange import _parse
    case = review_case
    a, b, _, c, d, _, p, shape, _ = case.app.initial
    shape.Coordinates = (0, 0, 4, 0, 4, 8, 0, 8)
    shape.Closed, shape.Elevation, shape.bulges = True, 0, [0]*4
    a.InsertionPoint, b.StartPoint = (5, 3, 0), (8, 2, 0)
    p.Layer, p.Coordinates = "接点", (5, 3, 0)
    case.app.initial = [a, b, c, d, shape, p]
    _revise(case, action=op, **settings)
    result = _validate(case)
    assert result["report"]["simulation_ready"] and result["report"]["projected_count"] == 6
    doc = _parse(result["after_dxf"])
    target = doc.entitydb[result["report"]["after"]["dxf_handle"]]
    if op == "text":
        assert target.plain_text() == JOB["parameters"]["text"]
    elif op == "radius":
        assert target.dxf.radius == 5
    else:
        assert list(target.vertices())[0] == (-7.5, 12.)


@pytest.mark.parametrize("change", [
    {"source": ORIGINAL + b"other"}, {"candidate": SAVED + b"other"}, {"source": b"not a drawing"},
    {"candidate": ORIGINAL}, {"task": b""}, {"task": b"X"*16385}, {"task": b"[]"},
    {"task": json.dumps({**JOB, "parameters": {"text": "new"}}).encode()},
    {"review": b"{"}, {"review": b'{"a":1,"a":2}'}, {"review": b"X"*(16*1024**2+1)},
    {"review": b"["*10001 + b"]"*10001}, {"review": b"\x00"},
])
def test_receipt_rejects_cross_file_and_malformed_input(review_case, change):
    _revise(review_case)
    with pytest.raises(ValueError):
        _validate(review_case, **change)


def _repack(data):
    for prop, digest in [("source_inventory", "source_inventory_sha256"),
                         ("candidate_inventory", "inventory_sha256")]:
        data[digest] = sha256(station._json(data[prop])).hexdigest()
    return station._json(data)


@pytest.mark.parametrize("damage", [
    lambda data: data.update(engine="ObjectDBX.AxDbDocument.24"),
    lambda data: data.pop("review_schema"),
    lambda data: data.update(extra="path"),
    lambda data: data.update(verified=1),
    lambda data: data.update(compared_other_entities=42),
    lambda data: data["task"]["parameters"].update(text="Other"),
    lambda data: data["before"].update(text="Other"),
    lambda data: data["after"].update(points=[[5, 6, 0]]),
    lambda data: data["candidate_inventory"]["rows"].pop("3"),
    lambda data: data["candidate_inventory"]["rows"]["2"].update(points=[[1, 2, 3], [4, 5, 0]]),
    lambda data: data["candidate_inventory"]["rows"]["3E3"].update(label="other", text="other"),
    lambda data: data["candidate_inventory"]["layers"]["备注"].update(locked=True),
])
def test_new_digests_do_not_authorize_extra_edits(review_case, damage):
    _revise(review_case)
    data = json.loads(review_case.report.read_bytes())
    damage(data)
    with pytest.raises(ValueError):
        _validate(review_case, review=_repack(data))


@pytest.mark.parametrize("damage", [
    lambda items: items["3E3"].update(extended=True),
    lambda items: items["3E3"].update(visible=False),
    lambda items: items["3E3"].update(actions=["move"]),
    lambda items: items["4"].update(radius=1e11),
    lambda items: items["4"].update(radius=True),
    lambda items: items["8"].update(bulges=[]),
    lambda items: items["2"].update(points=[[False, 1, 0], [2, 3, 0]]),
    lambda items: items["2"].update(points=[[1, 1, 0]]),
    lambda items: items["2"].update(type="CIRCLE"),
    lambda items: items["2"].update(handle="0"),
    lambda items: items["2"].update(unknown="raw"),
])
def test_rejects_matching_but_invalid_snapshot_rows(review_case, damage):
    _revise(review_case)
    data = json.loads(review_case.report.read_bytes())
    for name in ("source_inventory", "candidate_inventory"):
        damage(data[name]["rows"])
    with pytest.raises(ValueError):
        _validate(review_case, review=_repack(data))


def _independent(case, monkeypatch):
    """Independent decoder stub with the fields the topology reader actually consumes."""
    monkeypatch.setattr(case.srv.drawings, "capabilities", lambda: {"available": True})
    native = {}
    for raw, objects in ((ORIGINAL, case.app.initial), (SAVED, case.app.saved)):
        rows = []
        for e in objects:
            if e.ObjectName == "AcDbLine":
                attrs = {"start": list(e.StartPoint), "end": list(e.EndPoint)}
            else:
                attrs = {"insert": list(e.InsertionPoint), "text": e.TextString}
            rows.append({"handle": e.Handle, "type": station._TYPES[e.ObjectName], "attrs": dict(attrs, layer=e.Layer)})
        native[raw] = {"entities": rows, "editable": True, "version": raw[:6].decode(),
                       "layers": {"备注": {"off": False, "frozen": False, "locked": False}}}
    monkeypatch.setattr(case.srv.drawings, "_native", lambda raw: (native[raw], None))
    return native


def test_native_crosscheck_requires_both_drawing_copies(review_case, monkeypatch):
    case = review_case
    _squid(case)
    native = _independent(case, monkeypatch)
    assert _validate(case)["report"]["trust"] == "dwg_crosscheck"
    native[ORIGINAL]["editable"] = False
    partial = _validate(case)["report"]
    assert partial["trust"] == "inventory_only" and partial["simulation_ready"]
    assert any("探索仿真" in m for m in partial["warnings"])
    native[SAVED]["entities"][-1]["attrs"]["text"] = "J4"
    with pytest.raises(ValueError, match="独立"):
        _validate(case)


@pytest.mark.parametrize("damage", [
    lambda data: data[ORIGINAL]["entities"].pop(),
    lambda data: data[SAVED]["entities"][-1]["attrs"].update(text="unchanged"),
    lambda data: data[SAVED]["layers"]["备注"].update(frozen=True),
    lambda data: data[ORIGINAL]["entities"][0]["attrs"].update(start=[40, 20, 5]),
    lambda data: data[ORIGINAL]["entities"][0]["attrs"].update(invisible=True),
    lambda data: data[SAVED]["entities"][0]["attrs"].update(layer="改动"),
    lambda data: data[SAVED]["entities"][0].update(type="ARC"),
])
def test_native_geometry_conflict_blocks_even_coherent_receipt(review_case, monkeypatch, damage):
    case = review_case
    _squid(case)
    native = _independent(case, monkeypatch)
    damage(native)
    with pytest.raises(ValueError, match="独立"):
        _validate(case)


def test_server_detects_tampering_without_receipt_rehash(review_case):
    case = review_case
    _squid(case)
    data = json.loads(case.report.read_bytes())
    data["candidate_inventory"]["rows"]["19"]["points"][0][0] += 2
    with pytest.raises(ValueError, match="摘要"):
        _validate(case, review=station._json(data))


def test_real_dwg_decoder_matches_simulated_station_receipt(case):
    """Exercise real AC1032 bytes and independent decoding. AutoCAD COM stays simulated."""
    from app.v2 import station_review
    if not station_review.drawings.capabilities()["available"]:
        pytest.skip("Install requirements-cad.txt to run native DWG round trips.")
    case.srv = station_review
    case.app.initial = _squid_entities()
    for item in case.app.initial:
        item.Layer = "0"
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", """
import json, sys
sys.path.insert(0, sys.argv[1])
import ezdwg
doc = ezdwg.new("AC1032")
m = doc.modelspace()
for row in json.load(sys.stdin):
    if row["ObjectName"] == "AcDbLine":
        m.add_line(row["StartPoint"], row["EndPoint"])
    else:
        last = m.add_text(row["TextString"], row["InsertionPoint"], row["Height"])
doc.save("input.dwg")
m.update(last, text="J3")
doc.save("edited.dwg")
""", str(Path(__file__).resolve().parents[1] / ".venv" / "dwg")], cwd=case.source.parent,
                   input=json.dumps([vars(r) for r in case.app.initial]).encode(), check=True, timeout=30)
    case.app.source_bytes = case.source.with_name("input.dwg").read_bytes()
    case.app.candidate_bytes = case.source.with_name("edited.dwg").read_bytes()
    case.source.write_bytes(case.app.source_bytes)
    _revise(case, handle="19", type="TEXT", layer="0", source_sha256=sha256(case.app.source_bytes).hexdigest(),
            parameters=dict(text="J3"))
    result = _validate(case)
    assert result["report"]["trust"] == "dwg_crosscheck"
    assert result["report"]["version"].endswith("(simulated)")
    # An attacker can recalculate a JSON digest but cannot thereby change DWG geometry.
    data = json.loads(case.report.read_bytes())
    for name in ("source_inventory", "candidate_inventory"):
        data[name]["rows"]["1"]["points"][0][0] += 1.
    with pytest.raises(ValueError, match="独立"):
        _validate(case, review=_repack(data))
