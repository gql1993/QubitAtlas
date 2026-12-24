"""Ordinary uploaded DWGs and DXFs, created from scratch. No private project files."""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys

import ezdxf
import pytest

from app.v2 import drawing_entities as cad


def _raw(doc):
    out = io.StringIO()
    doc.write(out)
    return doc.encode(out.getvalue())


def _drawing():
    doc = ezdxf.new("R2013", units=4)
    doc.layers.add("Wire", color=3)
    doc.layers.add("Locked").lock()
    block = doc.blocks.new("Sensor")
    block.add_line((0, 0), (1, 0))
    m = doc.modelspace()
    m.add_line((2, 3), (8, 9), dxfattribs={"layer": "Wire"})
    m.add_text("R1", height=1).set_placement((6, 8))
    m.add_mtext("原始标注", dxfattribs={"attachment_point": 5, "width": 9, "char_height": 2})
    m.add_blockref("Sensor", (5, 3), dxfattribs={"rotation": 30})
    m.add_lwpolyline([(5, 8), (1, 7), (3, 2)], close=True)
    m.add_circle((2, 4), 2)
    m.add_arc((9, 7), 3, 40, 120)
    m.add_point((10, 9))
    m.add_line((12, 0), (12, 1), dxfattribs={"layer": "Locked"})
    doc.layout().add_text("PAPER", height=1)
    return doc


@pytest.fixture(scope="module")
def source():
    return _raw(_drawing())


def _row(raw, kind):
    return next(e for e in cad.inspect(raw)["entities"] if e["type"] == kind)


def test_modelspace_handle_catalog(source):
    catalog = cad.inspect(source)
    assert (catalog["editable_count"], catalog["entity_count"], catalog["units"]) == (8, 9, "mm")
    assert catalog["format"] == "dxf" and catalog["sha256"] == sha256(source).hexdigest()
    assert catalog["bounds"] == [0, 0, 12, 10]
    text = _row(source, "MTEXT")
    assert (text["attachment"], text["height"], text["width"]) == (5, 2, 9)
    json.dumps(catalog, allow_nan=False)
    assert cad.to_dxf(source) == source


@pytest.mark.parametrize("kind", ["LINE", "TEXT", "MTEXT", "INSERT", "LWPOLYLINE", "CIRCLE", "ARC", "POINT"])
def test_move_one_handle_without_moving_layer_block_paper_or_other_entities(source, kind):
    row = _row(source, kind)
    result = cad.edit(source, row["handle"].lower(), "move", dx=2, dy=-3)
    assert result["dwg"] is None
    report = result["report"]
    assert report["before"] == row
    assert report["dxf_sha256"] == sha256(result["dxf"]).hexdigest()
    assert report["after"]["points"] == [[x+2, y-3] for x, y in row["points"]]
    assert report["unchanged_count"] == 8 and report["source_sha256"] == sha256(source).hexdigest()
    doc = ezdxf.read(io.StringIO(result["dxf"].decode()))
    assert doc.layout().query("TEXT").first.dxf.text == "PAPER"
    assert doc.blocks["Sensor"].query("LINE").first.dxf.start == (0, 0, 0)
    assert doc.layers.get("Locked").is_locked()
    assert _row(source, kind) == row


@pytest.mark.parametrize("kind", ["MTEXT", "TEXT"])
def test_replace_chinese_text(source, kind):
    h = _row(source, kind)["handle"]
    out = cad.edit(source, h, "text", text="量子比特 Q2")
    assert _row(out["dxf"], kind)["text"] == "量子比特 Q2"


@pytest.mark.parametrize("kind", ["ARC", "CIRCLE"])
def test_resize_radius_preserving_center(source, kind):
    row = _row(source, kind)
    report = cad.edit(source, row["handle"], "radius", radius=1.75)["report"]
    assert report["after"]["radius"] == 1.75 and report["after"]["center"] == row["center"]


@pytest.mark.parametrize("kind,action,args", [
    ("Locked", "move", dict(dx=1, dy=2)), ("LINE", "move", dict(dx=0, dy=0)),
    ("POINT", "move", dict(dx=True, dy=1)), ("LINE", "move", dict(dx=1)),
    ("TEXT", "move", dict(dx=float("nan"), dy=1)), ("CIRCLE", "radius", dict(radius=0)),
    ("CIRCLE", "radius", dict(radius=float("inf"))), ("ARC", "radius", dict(radius=3)),
    ("TEXT", "radius", dict(radius=1)), ("TEXT", "text", dict(text="R1")),
    ("TEXT", "text", dict(text="R2\nR3")), ("MTEXT", "text", dict(text=r"\Pcommand")),
    ("TEXT", "text", dict(text="R2", radius=5)), ("LINE", "delete", {}),
    ("TEXT", "text", dict(text="%<FIELD>%")), ("TEXT", "text", dict(text="%%control")),
])
def test_reject_invalid_or_ambiguous_changes(source, kind, action, args):
    row = next(x for x in cad.inspect(source)["entities"] if x["type"] == kind or x["layer"] == kind)
    with pytest.raises(ValueError):
        cad.edit(source, row["handle"], action, **args)


@pytest.mark.parametrize("bad", [b"", b"0\nSECTION\n0\nEOF", b"AC1032unsupported", b"\x00\x01"])
def test_fails_closed_on_invalid_source(bad):
    with pytest.raises(ValueError):
        cad.inspect(bad)


def test_reject_unsupported_scope_and_tampering(source, monkeypatch):
    doc = _drawing()
    doc.blocks["Sensor"].add_blockref("Sensor", (0, 0))
    with pytest.raises(ValueError, match="循环"):
        cad.inspect(_raw(doc))
    with pytest.raises(ValueError):
        cad.edit(source, "../../fake", "move", dx=1, dy=1)
    with pytest.raises(ValueError):
        cad.edit(source, "FFFF", "move", dx=1, dy=1)
    # A changed companion entity or a failed write must stop delivery.
    monkeypatch.setattr(cad, "_write", lambda doc: source)
    with pytest.raises(ValueError, match="回读"):
        cad.edit(source, _row(source, "LINE")["handle"], "move", dx=1, dy=1)


def test_worker_does_not_receive_server_environment(monkeypatch):
    def worker(cmd, **args):
        assert cmd[1:3] == ["-I", "-B"] and not args.get("shell")
        assert "DEEPSEEK_API_KEY" not in args["env"]
        assert Path(args["cwd"], "source.dwg").read_bytes() == b"AC1032"
        assert args["timeout"] <= 20
        raise subprocess.TimeoutExpired(cmd, 20)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-an-actual-key")
    monkeypatch.setattr(cad, "capabilities", lambda: {"available": True})
    monkeypatch.setattr(cad.subprocess, "run", worker)
    with pytest.raises(ValueError, match="超时"):
        cad.inspect(b"AC1032")


@pytest.fixture(scope="module")
def native(tmp_path_factory):
    if not cad.capabilities()["available"]:
        pytest.skip("Install requirements-cad.txt to run native DWG round trips.")
    root = tmp_path_factory.mktemp("native_dwg")
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", """
import sys
sys.path.insert(0, sys.argv[1])
import ezdwg
d = ezdwg.new('AC1032')
d.header.update(insunits=4)
b = d.blocks.new('Comp')
b.add_line((2,1),(4,3))
m = d.modelspace()
m.add_line((1,3),(2,1))
m.add_blockref('Comp',insert=(3,5))
m.add_circle((2,3),radius=1)
m.add_lwpolyline([(4,6),(5,7),(12,8)],closed=True)
m.add_text('样本',insert=(3,3),height=2)
d.save("input.dwg")
""", str(cad._WORKER.parents[2] / ".venv" / "dwg")], cwd=root, timeout=20, check=True)
    return (root / "input.dwg").read_bytes()


def test_dwg_handles_and_topology_exchange_preserve_units_and_static_block(native):
    catalog = cad.inspect(native)
    assert catalog["entity_count"] == 5 and catalog["units"] == "mm"
    assert catalog["format"] == "dwg" and catalog["version"] == "AC1032"
    data = cad.to_dxf(native)
    assert cad.to_dxf(native) == data
    doc = ezdxf.read(io.StringIO(data.decode()))
    assert len(doc.modelspace()) == 5 and doc.units == 4
    assert len(doc.blocks.get("Comp")) == 1
    for row in catalog["entities"]:
        assert doc.entitydb[row["dxf_handle"]].dxftype() == row["type"]


def test_exchange_hash_excludes_registration_order(native):
    doc, _, _ = cad._load(native)
    doc.classes.add_required_classes(doc.dxfversion)
    classes = doc.classes.classes
    for key in sorted(classes, reverse=True):
        classes.move_to_end(key)
    assert cad._stable_exchange(doc, native) == cad.to_dxf(native)


@pytest.mark.parametrize("kind,action,args", [
    ("INSERT", "move", dict(dx=-1, dy=2)), ("LINE", "move", dict(dx=2, dy=3)),
    ("LWPOLYLINE", "move", dict(dx=5, dy=4)), ("TEXT", "text", dict(text="读出端口")),
    ("CIRCLE", "radius", dict(radius=4.5)),
])
def test_native_dwg_edit_reload_both_files(native, kind, action, args):
    row = _row(native, kind)
    result = cad.edit(native, row["handle"], action, **args)
    assert result["dwg"].startswith(b"AC1032")
    report = result["report"]
    assert report["dwg_sha256"] == sha256(result["dwg"]).hexdigest()
    assert report["unchanged_count"] == 4
    after = _row(result["dwg"], kind)
    assert after == report["after"] and after["handle"] == row["handle"]
    assert _row(result["dxf"], kind)["points"] == after["points"]
    assert _row(native, kind) == row
