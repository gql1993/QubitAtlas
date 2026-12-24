"""Independent, bounded KLayout edit of the known A01 feed and pad only.

Only the two server-verified GDS streams are accepted. No path, macro or CAD
command comes from a client. The OASIS files are review copies, never masks.
"""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from klayout import db

from scripts import sq01_geometry as geo


_LIMIT = 256 * 1024
_SLOTS = BoundedSemaphore(2)
_WARNING = "DRAFT A01 / CONCEPT ONLY / NOT FOR FABRICATION"
_OVERLAY = "A01_REVIEW_ONLY_NOT_MASK"
_LAYERS = {904: ("R1 共有部分", "#7391bd"), 905: ("Q1 量子岛", "#67b7d1"),
           910: ("R1 新增", "#32ce89"), 911: ("R1 移除", "#ff6955")}


def _trial(gap):
    return f"A01 TRIAL / GAP {gap} um / NOT FOR FABRICATION"


def _sha(raw):
    return sha256(raw).hexdigest()


def _read(raw, *, oasis=False):
    header = b"%SEMI-OASIS" if oasis else b"\x00\x06\x00\x02"
    if type(raw) is not bytes or len(raw) > _LIMIT or not raw.startswith(header):
        raise ValueError("KLayout 仅接收受控 A01 版图")
    layout = db.Layout()
    layout.read_bytes(raw)
    if abs(layout.dbu - .001) > 1e-12 or len(layout.top_cells()) != 1:
        raise ValueError("KLayout 顶层或数据库单位不符")
    return layout


def _write(layout, *, oasis=False):
    opts = db.SaveLayoutOptions()
    opts.format = "OASIS" if oasis else "GDS2"
    opts.gds2_write_timestamps = False
    return layout.write_bytes(opts)


def _raw(layout, layer):
    return db.Region(layout.top_cell().begin_shapes_rec(layout.find_layer(layer, 0)))


def _region(layout, layer):
    return _raw(layout, layer).merged()


def _area(region):
    return sum(poly.area2() for poly in region.each()) / 2_000_000


def _check(layout, gap):
    """Require exactly the A01 hierarchy, direct entities, ports and annotation."""
    model = geo.geometry({"r1_q1_gap_um": gap})
    groups = model["groups"]
    layers = {g["layer"]: g["cell"] for g in groups} | {998: geo.TOP, 999: geo.TOP}
    actual = {(v.layer, v.datatype) for v in layout.layer_infos()}
    links = [(c.name, i.cell.name) for c in layout.each_cell() for i in c.each_inst()
             if i.size() == 1 and i.cplx_trans == db.ICplxTrans()]
    if (layout.top_cell().name != geo.TOP or layout.cells() != len(groups)+1 or
            actual != {(n, 0) for n in layers} or
            sorted(links) != sorted((g["parent"], g["cell"]) for g in groups) or
            sum(c.child_instances() for c in layout.each_cell()) != len(groups)):
        raise ValueError("A01 层级、引用或图层异常")
    for c in layout.each_cell():
        for idx in layout.layer_indexes():
            if not c.shapes(idx).is_empty() and layers[layout.get_info(idx).layer] != c.name:
                raise ValueError("A01 图元不在指定单元中")
    for g in groups:
        shapes = layout.cell(g["cell"]).shapes(layout.find_layer(g["layer"], 0))
        expected = db.Region()
        for poly in g["polygons"]:
            expected += geo._region(poly)
        if (shapes.size() != len(g["polygons"]) or
                not all(s.is_box() or s.is_polygon() for s in shapes.each()) or
                not (_region(layout, g["layer"]) ^ expected.merged()).is_empty()):
            raise ValueError(f"KLayout 轮廓校验失败 {g['cad_layer']}")

    def texts(layer):
        items = layout.top_cell().shapes(layout.find_layer(layer, 0))
        if not all(s.is_text() for s in items.each()):
            raise ValueError("端口文字层含非文字图形")
        return sorted((s.text_string, s.text.x, s.text.y) for s in items.each())

    ports = sorted((p["name"], *(v*1000 for v in p["xy"])) for p in model["ports"])
    title = texts(999)
    if (texts(998) != ports or title not in
            ([(s, 1200000, 11300000)] for s in (_WARNING, _trial(gap)))):
        raise ValueError("A01 的端口、警示或坐标不符")
    r1, q1 = _region(layout, 904), _region(layout, 905)
    spacing = gap * 1000
    if not r1.separation_check(q1, spacing).is_empty() or r1.separation_check(q1, spacing+1).is_empty():
        raise ValueError("KLayout 间隙未通过 1 nm 分辨率回读")
    return r1


def _edit(source, old, new):
    """Move the existing lower R1 pad and the two vertices terminating its feed."""
    result = source.dup()
    layer = result.cell(geo.CELLS["r1"]).shapes(result.find_layer(904, 0))
    pad = min((s for s in layer.each() if s.is_box()), key=lambda s: s.bbox().bottom)
    feed, = [s for s in layer.each() if s.is_polygon()]
    tip = pad.bbox().center().y
    delta = (new-old) * 1000
    points = list(feed.polygon.each_point_hull())
    if feed.bbox().bottom != tip or sum(p.y == tip for p in points) != 2:
        raise ValueError("R1 末端边与电极中心未对齐")
    pad.box = pad.box.moved(0, delta)
    feed.polygon = db.Polygon([db.Point(p.x, p.y+delta) if p.y == tip else p for p in points])
    note = result.top_cell().shapes(result.find_layer(999, 0))
    note.clear()
    note.insert(db.Text(_trial(new), 1200000, 11300000))
    return result


def _desktop():
    # Use the machine installation only, never search PATH or the current directory.
    if os.name == "nt":
        for folder in (Path("C:/Program Files/KLayout"), Path("C:/Program Files (x86)/KLayout")):
            if all((folder/f"{tool}.exe").is_file() for tool in ("strm2oas", "strmxor")):
                return folder
    return None


def _batch(folder, temp, tool, *args, expected=0):
    command = [str(folder/f"{tool}.exe"), *args]
    try:
        result = subprocess.run(command, cwd=temp, timeout=8, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if args == ("--version",) else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"KLayout {tool} 无法运行或超时") from exc
    if result.returncode != expected:
        raise ValueError(f"KLayout {tool} 返回非预期状态，未生成审查包")
    return result.stdout


def _convert(original, edited, xor):
    """Use both native desktop utilities when installed. A failed check is fatal."""
    desktop = _desktop()
    if not desktop:
        return _write(edited, oasis=True), {"engine": "KLayout · klayout.db", "desktop_cli": False,
                                            "version": version("klayout")}
    with TemporaryDirectory(prefix="qa-a01-") as folder:
        temp = Path(folder)
        (temp/"before.gds").write_bytes(_write(original))
        (temp/"edited.gds").write_bytes(_write(edited))
        v = _batch(desktop, temp, "strm2oas", "--version")
        match = re.match(rb"(\d+\.\d+\.\d+)\b", v)
        if not match:
            raise ValueError("无法识别 KLayout 命令行版本")
        _batch(desktop, temp, "strm2oas", "edited.gds", "candidate.oas")
        # strmxor returns 1 when it finds the intended, nonempty difference.
        _batch(desktop, temp, "strmxor", "before.gds", "candidate.oas", "xor.oas", expected=1)

        def output(name):
            path = temp/name
            if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
                raise ValueError("KLayout 未返回有效的 OASIS 文件")
            return path.read_bytes()

        check = _read(output("xor.oas"), oasis=True)
        if ([(x.layer, x.datatype) for x in check.layer_infos()] != [(904, 0)] or
                not (_region(check, 904) ^ xor).is_empty()):
            raise ValueError("KLayout 命令行差异与新增和移除轮廓不符")
        return output("candidate.oas"), {"engine": "KLayout · strm2oas / strmxor", "desktop_cli": True,
                                        "version": match.group(1).decode("ascii")}


def _overlay(layout, common, added, removed):
    # Preserve physical coordinates at 1 nm, clip only unchanged material.
    window = db.Region((added + removed).bbox().enlarged(325000))
    shapes = {904: common & window, 905: _region(layout, 905) & window, 910: added, 911: removed}
    comparison = db.Layout()
    comparison.dbu = layout.dbu
    cell = comparison.create_cell(_OVERLAY)
    style = ET.Element("layer-properties")
    for layer, (label, color) in _LAYERS.items():
        cell.shapes(comparison.layer(layer, 0)).insert(shapes[layer])
        node = ET.SubElement(style, "properties")
        for name, value in (("frame-color", color), ("fill-color", color), ("dither-pattern", "I0"),
                            ("visible", "true"), ("name", label), ("source", f"{layer}/0@1")):
            ET.SubElement(node, name).text = value
    raw = _write(comparison, oasis=True)
    back = _read(raw, oasis=True)
    if back.top_cell().name != _OVERLAY or any(
            region.is_empty() or not (_region(back, n) ^ region).is_empty() for n, region in shapes.items()):
        raise ValueError("差异图 OASIS 回读未通过")
    ET.indent(style)
    return raw, ET.tostring(style, encoding="utf-8", xml_declaration=True)


def review_layout(before_gds: bytes, after_gds: bytes, before_gap_um: int, after_gap_um: int) -> tuple[bytes, dict]:
    """Return native zip bytes and a digest-bound review for the editor."""
    if (not all(type(g) is int and 50 <= g <= 250 for g in (before_gap_um, after_gap_um))
            or before_gap_um == after_gap_um):
        raise ValueError("A01 原图和目标间隙应为不同的 50 至 250 整数微米值")
    with _SLOTS:
        try:
            original = _read(before_gds)
            old = _check(original, before_gap_um)
            requested = _read(after_gds)
            new = _check(requested, after_gap_um)
            added, removed = new - old, old - new
            trial = _edit(original, before_gap_um, after_gap_um)
            _check(trial, after_gap_um)
            # The stream tool intersects original polygons directly. Pre-merging
            # curved feed/pad contacts (the DXF convention) can round crossing
            # points twice at the 1 nm grid. Verify each operation independently.
            stream_xor = _raw(original, 904) ^ _raw(trial, 904)
            candidate, engine = _convert(original, trial, stream_xor)
            result = _read(candidate, oasis=True)
            _check(result, after_gap_um)
            for n in range(900, 910):
                if not (_region(result, n) ^ _region(requested, n)).is_empty():
                    raise ValueError(f"原生 OASIS 与仿真 GDS 在 {n}/0 不一致")
            overlay, colors = _overlay(result, old & new, added, removed)
        except (RuntimeError, OSError, OverflowError) as exc:
            raise ValueError("KLayout 无法独立完成 A01 修改和回读") from exc

    review = {**engine, "db_version": version("klayout"), "before_gap_um": before_gap_um,
              "after_gap_um": after_gap_um, "before_gds_sha256": _sha(before_gds),
              "after_gds_sha256": _sha(after_gds), "layer": "904/0", "dbu_um": .001,
              "added_um2": _area(added), "removed_um2": _area(removed),
              "xor_um2": _area(old ^ new), "stream_xor_um2": _area(stream_xor), "verified_layers": 10,
              "scope": "A01 概念补绘，仅供复核，禁止制版。"}
    guide = (f"A01 读出耦合间隙复核　{before_gap_um} → {after_gap_um} µm\n"
             "在 KLayout 中打开 candidate.oas 查看完整候选版图。\n"
             "单独打开 comparison.oas，加载 comparison.lyp 图层配色。\n"
             "局部图保留物理坐标。904/0 为 R1 共有部分，905/0 为 Q1。"
             "910/0 绿色为新增，911/0 红色为移除。\n"
             "KLayout 移动原版 R1 下端电极并调整馈线末端。回读 OASIS，"
             "十个几何图层均与仿真 GDS 一致，端口和警示经核对。\n"
             "xor_um2 按 DXF 的合并轮廓计算，stream_xor_um2 直接比较 GDS 图元。"
             "折弯处的交点按 1 nm 网格取整，两种顺序可能产生微小面积差异。\n"
             "所有图层均为概念补绘，禁止制版。\n")
    files = {"candidate.oas": candidate, "comparison.oas": overlay, "comparison.lyp": colors,
             "README.txt": guide.encode("utf-8-sig")}
    manifest = dict(review, checksums={k: _sha(v) for k, v in files.items()})
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False).encode()
    buf = io.BytesIO()
    with ZipFile(buf, "w") as output:
        for name, raw in files.items():
            output.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
    package = buf.getvalue()
    return package, dict(review, files=list(files), sha256=_sha(package))
