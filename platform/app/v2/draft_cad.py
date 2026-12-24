"""Render reviewed drawing specifications to editable DXF and its own SVG preview.

Only this module chooses DXF entity types, blocks and layers. A proposal supplies
plain labels and numbers, never executable CAD commands, paths or markup.
"""
from __future__ import annotations

import io
import math
import unicodedata

import ezdxf
from ezdxf.enums import TextEntityAlignment

from . import drawing_guide
from .preview import render_dxf_svg


TITLE_BLOCK = "QA_TITLE_180X72"
LAYERS = {
    "QA-INK": (0x132F4B, 35),
    "QA-SIGNAL": (0x007A78, 60),
    "QA-READOUT": (0x245BA3, 60),
    "QA-NOTE": (0x425F77, 25),
    "QA-GUIDE": (0x8CA4B6, 18),
    "QA-WARN": (0x9D461E, 35),
    "QA-PROFILE": (0x132F4B, 50),
    "QA-HOLES": (0x007A78, 50),
    "QA-DIMS": (0x245BA3, 25),
}
NAMES = {"chain": "信号链路", "timing": "Rabi 测量时序", "plate": "封装底板平面"}


def _label(value):
    # Reject control codes and CAD escape/field syntax even inside attributes.
    if (not isinstance(value, str) or not value.strip()
            or any(unicodedata.category(c).startswith("C") for c in value)
            or any(s in value for s in ("\\", "%<", "%%"))):
        raise ValueError("图名、图号、对象与节点请使用普通单行文字")
    return value


def _width(text):
    # DXF TEXT height is the cap height. Full-width SimHei glyphs span more than 1 em.
    return sum(1.45 if unicodedata.east_asian_width(c) in "WFA" else .76 for c in text)


def _num(n):
    return format(n, ".10g")


def _pen(role):
    return {"layer": f"QA-{role}"}


def _label_at(space, x, y, label, height=3.1, role="INK", *, center=False, width=360):
    height = min(height, width / max(1, _width(label)))
    text = space.add_text(label, height=height, dxfattribs={
        **_pen(role), "style": "QA-HEI", "width": .94})
    text.set_placement((x, y), align=(TextEntityAlignment.MIDDLE_CENTER if center
                                     else TextEntityAlignment.MIDDLE_LEFT))


def _path(space, coords, role="INK", *, closed=False):
    space.add_lwpolyline(coords, close=closed, dxfattribs=_pen(role))


def _rect(space, x, y, w, h, role="INK"):
    _path(space, [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], role, closed=True)


def _arrow(space, a, b, role="SIGNAL", *, port_radius=0):
    x, y = b
    length = math.dist(a, b)
    dx, dy = (x - a[0]) / length, (y - a[1]) / length
    x, y = x - port_radius*dx, y - port_radius*dy
    _path(space, [(a[0] + port_radius*dx, a[1] + port_radius*dy), (x, y)], role)
    _path(space, [(x - 4 * dx + 2 * dy, y - 4 * dy - 2 * dx), (x, y),
                  (x - 4 * dx - 2 * dy, y - 4 * dy + 2 * dx)], role)


def _plain_frame():
    """Source-only installations do not carry the project's private A3 template."""
    doc = ezdxf.new("R2013", units=ezdxf.units.MM)
    doc.styles.add("QA-HEI", font="simhei.ttf")
    space = doc.modelspace()
    _rect(space, 0, 0, 420, 297, "GUIDE")
    _rect(space, 20, 10, 390, 277)
    block = doc.blocks.new(TITLE_BLOCK)
    _rect(block, 0, 0, 180, 72)
    for row, (tag, name) in enumerate([
            ("TITLE", "图名"), ("DOC_NO", "图号"), ("OBJECT_ID", "对象 ID"),
            ("STAGE_USE", "用途"), ("SCALE", "主视图比例"), ("UNIT", "标注单位")]):
        y = 66 - row * 12
        _path(block, [(0, y - 6), (180, y - 6)], "GUIDE")
        _label_at(block, 4, y, name, 2.7, "NOTE")
        block.add_attdef(tag, (39, y - 1.5), height=3, dxfattribs={"style": "QA-HEI"})
    _label_at(block, 151, 6, "A3  /  1-1", 2.8)
    space.add_blockref(TITLE_BLOCK, (230, 10)).add_auto_attribs({})
    return doc


def _sheet(spec):
    catalog = drawing_guide._catalog()
    if "frame-a3" in catalog:
        data, _ = drawing_guide._file(catalog, "frame-a3")
        doc = ezdxf.read(io.StringIO(data.decode("utf-8"), newline=None))
        doc.dxfversion = ezdxf.DXF2013
        check = "V0.1 图框通过摘要校验"
    else:
        doc = _plain_frame()
        check = "未安装项目模板，使用简化 A3 图框"
    for layer, (color, weight) in LAYERS.items():
        doc.layers.add(layer, true_color=color, lineweight=weight)
    space = doc.modelspace()
    doc.set_modelspace_vport(height=328, center=(210, 148.5))
    title = _label(spec["title"])
    attrs = {
        "TITLE": (title, 117), "DOC_NO": (_label(spec.get("number") or "待编号"), 64),
        "OBJECT_ID": (_label(spec.get("object_id") or "待关联"), 60),
        "STAGE_USE": ("草稿 / 未签发", 54),
        "UNIT": ({"chain": "示意", "timing": "ns", "plate": "mm"}[spec["kind"]], 23),
        "SCALE": ("无比例", 24),
    }
    ref = space.query(f'INSERT[name=="{TITLE_BLOCK}"]').first
    for tag, (value, width) in attrs.items():
        item = ref.get_attrib(tag)
        item.dxf.text = value
        item.dxf.height = min(item.dxf.height, width / _width(value))
    _path(space, [(31, 258), (31, 279)], "SIGNAL")
    _label_at(space, 37, 276, "QubitAtlas   /   " + NAMES[spec["kind"]], 3.3, "SIGNAL")
    _label_at(space, 37, 263, title, 6.3, width=262)
    _label_at(space, 313, 276, "设计草稿   /   未签发", 3.7, "WARN")
    _label_at(space, 313, 263, "仅供讨论，禁止直接投产", 3.1, "NOTE")
    _path(space, [(31, 251), (399, 251)], "INK")
    _path(space, [(31, 90), (399, 90)], "GUIDE")
    return doc, check, catalog.get("frame-a3", {}).get("sha256")


def _notes(space, title, lines):
    _label_at(space, 31, 75, title, 4, "SIGNAL")
    _path(space, [(31, 66), (219, 66)], "GUIDE")
    for i, line in enumerate(lines, 1):
        y = 70 - i * 13
        _label_at(space, 31, y, f"{i:02}", 3, "SIGNAL")
        _label_at(space, 43, y, line, 3.1, "NOTE", width=176)


def _chain(doc, nodes):
    if not 2 <= len(nodes) <= 8:
        raise ValueError("信号链需要 2 到 8 个节点")
    space = doc.modelspace()
    rows = 1 if len(nodes) <= 4 else 2
    cols = math.ceil(len(nodes) / rows)
    pitch = 366 / cols
    half = min(52, (pitch - 21) / 2)
    previous = None
    for i, node in enumerate(nodes):
        label = _label(node)
        row, col = divmod(i, cols)
        x = 32 + pitch * (cols - col - .5 if row else col + .5)
        y = 172 if rows == 1 else 207 - 74 * row
        sign = -1 if row else 1
        block = doc.blocks.new(f"QA_NODE_{i+1:02}")
        _rect(block, -half, -23, 2 * half, 46)
        _path(block, [(-half, 8), (half, 8)], "GUIDE")
        _label_at(block, 0, 15, f"N{i+1:02}", 3.6, "SIGNAL", center=True)
        _label_at(block, 0, -7, label, 4.3, center=True, width=2 * half - 8)
        # The first row turns down at its right edge. Ports are in block-local coordinates.
        incoming = (0, 23) if i == cols else (-sign * half, 0)
        outgoing = (0, -23) if i + 1 == cols and rows == 2 else (sign * half, 0)
        if previous:
            block.add_circle(incoming, 1.5, dxfattribs=_pen("SIGNAL"))
            _arrow(space, previous, (x + incoming[0], y + incoming[1]), port_radius=1.5)
        if i < len(nodes) - 1:
            block.add_circle(outgoing, 1.5, dxfattribs=_pen("SIGNAL"))
            previous = (x + outgoing[0], y + outgoing[1])
        space.add_blockref(block.name, (x, y), dxfattribs=_pen("INK"))
    _notes(space, f"链路说明   /   {len(nodes)} 个节点    {len(nodes)-1} 段连接", [
        "按 N01 起的编号顺序读图，箭头表示信号方向。",
        "圆点表示逻辑端口，实际接头和针序待核对。",
        "确认衰减、增益、阻抗与温级后另绘接线图。",
    ])


def _periods(p):
    pulse, delay, readout = (p[k] for k in ("pulse_ns", "delay_ns", "readout_ns"))
    if not (pulse > 0 and delay >= 0 and readout > 0 and math.isfinite(pulse + delay + readout)):
        raise ValueError("驱动、读出时长应大于零，延时不得为负")
    periods = [(pulse, "驱动", "SIGNAL")]
    if delay:
        periods.append((delay, "延时", "NOTE"))
    periods.append((readout, "读出", "READOUT"))
    return periods


def _timing(doc, p):
    periods = _periods(p)
    total = sum(v for v, _, _ in periods)
    space = doc.modelspace()
    # Minimum label space prevents a short pulse disappearing beside a long readout.
    xs, ts = [95.0], [0.0]
    for duration, name, layer in periods:
        x = xs[-1] + 55 + (280 - 55 * len(periods)) * duration / total
        _label_at(space, (x + xs[-1])/2, 236, f"{name}  {_num(duration)} ns", 3.6,
                  layer, center=True, width=x - xs[-1] - 4)
        _path(space, [(xs[-1], 227), (x, 227)], "NOTE")
        ts.append(ts[-1] + duration)
        xs.append(x)
    for x, t in zip(xs, ts):
        _path(space, [(x, 230), (x, 117)], "GUIDE")
        _path(space, [(x - 1.5, 225.5), (x + 1.5, 228.5)], "NOTE")
        _label_at(space, x, 109, _num(t), 3.4, center=True, width=48)
    _arrow(space, (72, 121), (394, 121), "INK")
    _label_at(space, 33, 121, "t  /  ns", 3.8)
    for y, label, role, start, end in [
            (188, "XY 驱动", "SIGNAL", xs[0], xs[1]),
            (140, "RO 读出", "READOUT", xs[-2], xs[-1])]:
        _label_at(space, 33, y + 12, label, 3.7, role)
        _path(space, [(74, y), (start, y), (start, y + 24), (end, y + 24),
                      (end, y), (392, y)], role)
    _notes(space, "时序说明   /   各段横向示意，时长以标注为准", [
        "以 XY 脉冲上升沿为零时刻，矩形表示使能窗口。",
        f"从驱动下降沿到读出上升沿延时 {_num(p['delay_ns'])} ns。",
        "图示为一次扫宽取值，读出结束后等待时间待定。",
        "幅度、相位、积分窗和时钟基准待实验复核。",
    ])


def _plate(doc, p):
    w, h, d, edge = (p[k] for k in ("width_mm", "height_mm", "hole_mm", "edge_mm"))
    if not (math.isfinite(w + h) and 0 < d < 2*edge and 2*edge + d < min(w, h)):
        raise ValueError("请检查四孔直径与孔心边距，孔不得相交或触及轮廓")
    space = doc.modelspace()
    block = doc.blocks.new("QA_PLATE")
    block.units = ezdxf.units.MM
    _rect(block, 0, 0, w, h, "PROFILE")
    limit = min(200 / w, 111 / h)
    zoom = math.floor(limit) if limit >= 1 else 1 / math.ceil(1 / limit)
    scale = f"{zoom}:1" if zoom >= 1 else f"1:{round(1 / zoom)}"
    space.query(f'INSERT[name=="{TITLE_BLOCK}"]').first.get_attrib("SCALE").dxf.text = scale
    left, bottom = 157 - w*zoom/2, 178 - h*zoom/2
    right, top = left + w*zoom, bottom + h*zoom
    _label_at(space, 280, 233, "孔心坐标   /   mm", 4, "SIGNAL")
    _label_at(space, 280, 219, f"4 × 直径 {_num(d)} mm   通孔", 3.3)
    rows = [("孔位", "X", "Y")]
    coords = [(edge, edge), (w-edge, edge), (w-edge, h-edge), (edge, h-edge)]
    for i, (x, y) in enumerate(coords, 1):
        block.add_circle((x, y), d/2, dxfattribs=_pen("HOLES"))
        u, v = left + x*zoom, bottom + y*zoom
        extent = d*zoom/2 + 2
        _path(space, [(u-extent, v), (u+extent, v)], "GUIDE")
        _path(space, [(u, v-extent), (u, v+extent)], "GUIDE")
        if (w-2*edge-d)*zoom > 28 and (h-2*edge)*zoom > 10 and edge*zoom > 4:
            offset = (extent+6) * (1 if x == edge else -1)
            _label_at(space, u+offset, v, f"P{i}", 3, "NOTE", center=True)
        rows.append((f"P{i}", _num(x), _num(y)))
    for i, values in enumerate(rows):
        for x0, value in zip([291, 330, 377], values):
            _label_at(space, x0, 200 - i*15, value, 3.4, "NOTE" if not i else "INK",
                      center=True, width=40)
        _path(space, [(280, 193 - i*15), (398, 193 - i*15)], "GUIDE")
    _label_at(space, 280, 119, f"孔心距相邻两边均为 {_num(edge)} mm", 3, width=118)
    # The reusable part itself stays 1:1 in mm. Only its A3 view is scaled.
    space.add_blockref(block.name, (left, bottom), dxfattribs={
        "xscale": zoom, "yscale": zoom, "zscale": zoom, **_pen("PROFILE")})
    for end, angle in [((right, bottom), 0), ((left, top), 90)]:
        # ezdxf 1.4.5 rounds MTEXT to whole mm when Standard's DIMRND=0
        # is applied. Specify the display increment as well as decimal places.
        dim = space.add_linear_dim(
            base=(left - 14, bottom - 14), p1=(left, bottom), p2=end,
            angle=angle, dimstyle="Standard", dxfattribs=_pen("DIMS"),
            override={"dimlfac": 1/zoom, "dimtxt": 3.2, "dimasz": 2.3, "dimtad": 1,
                      "dimrnd": 1e-8, "dimdec": 8, "dimzin": 8, "dimgap": 1.3, "dimdsep": ord(".")})
        dim.render()
    _notes(space, f"平面定义   /   视图比例 {scale}", [
        "左下角为原点，向右为 +X，向上为 +Y。",
        "从左下孔 P1 沿逆时针编号，孔位以坐标表为准。",
        "提取 QA_PLATE 块定义可得 1:1 毫米轮廓。",
        "厚度、材料、孔公差和表面处理待确认。",
    ])


def _verify(data, spec):
    doc = ezdxf.read(io.StringIO(data.decode("utf-8")))
    report = doc.audit()
    if report.errors or report.fixes or doc.dxfversion != ezdxf.DXF2013 or doc.units != 4:
        raise ValueError("DXF 回读检查失败，请调整输入后重试")
    space = doc.modelspace()
    title_ref = space.query(f'INSERT[name=="{TITLE_BLOCK}"]').first
    if title_ref is None or any(title_ref.get_attrib_text(tag) != value for tag, value in (
        ("TITLE", spec["title"]), ("STAGE_USE", "草稿 / 未签发"),
        ("DOC_NO", spec.get("number") or "待编号"), ("OBJECT_ID", spec.get("object_id") or "待关联")
    )):
        raise ValueError("DXF 图签与绘图请求不符")
    if spec["kind"] == "chain":
        refs = [e for e in space.query("INSERT") if e.dxf.name.startswith("QA_NODE_")]
        count = len(refs)
        if count != len(spec["nodes"]):
            raise ValueError("DXF 节点数量与输入不符")
        for i, (ref, label) in enumerate(zip(refs, spec["nodes"]), 1):
            block = doc.blocks.get(ref.dxf.name)
            if (not block or ref.dxf.name != f"QA_NODE_{i:02}"
                    or [e.dxf.text for e in block.query("TEXT")] != [f"N{i:02}", label]
                    or len(block.query("CIRCLE")) != (1 if i in (1, count) else 2)):
                raise ValueError("DXF 节点名称或端口与输入不符")
        return f"回读 {count} 个可编辑节点块及其端口"
    if spec["kind"] == "timing":
        labels = {e.dxf.text for e in space.query("TEXT")}
        elapsed = 0
        for duration, name, _ in _periods(spec["parameters"]):
            elapsed += duration
            if f"{name}  {_num(duration)} ns" not in labels or _num(elapsed) not in labels:
                raise ValueError("DXF 时长标注与输入不符")
        for layer in ("QA-SIGNAL", "QA-READOUT"):
            if len([e for e in space.query(f'LWPOLYLINE[layer=="{layer}"]') if len(e) == 6]) != 1:
                raise ValueError("DXF 时序通道回读不完整")
        return "已回读驱动与读出通道，并核对时长标注"
    p = spec["parameters"]
    w, h, d, edge = (p[k] for k in ("width_mm", "height_mm", "hole_mm", "edge_mm"))
    block = doc.blocks.get("QA_PLATE")
    if not block or block.units != ezdxf.units.MM:
        raise ValueError("DXF 缺少毫米制底板块定义")
    outline = block.query("LWPOLYLINE").first
    if (outline is None or not outline.closed
            or outline.get_points("xy") != [(0, 0), (w, 0), (w, h), (0, h)]):
        raise ValueError("DXF 底板轮廓与输入不符")
    holes = block.query("CIRCLE")
    centers = {(x, y) for x in (edge, w - edge) for y in (edge, h - edge)}
    if (len(holes) != 4 or {(e.dxf.center.x, e.dxf.center.y) for e in holes} != centers
            or any(not math.isclose(e.dxf.radius*2, d) for e in holes)):
        raise ValueError("DXF 孔位、孔径或孔数与输入不符")
    dimensions = space.query("DIMENSION")
    if len(dimensions) != 2:
        raise ValueError("DXF 底板尺寸标注缺失")
    for dim, expected in zip(dimensions, (w, h)):
        value = dim.get_measurement()*dim.override()["dimlfac"]
        label = doc.blocks[dim.dxf.geometry].query("MTEXT").first
        if (not math.isclose(value, expected) or label is None
                or not math.isclose(float(label.text), expected, rel_tol=0, abs_tol=5.1e-9)):
            raise ValueError("DXF 底板尺寸标注与输入不符")
    return "已回读 1:1 轮廓、4 个通孔的位置与孔径及两条尺寸标注"


def render_draft(spec: dict) -> dict:
    """Build a local concept draft from an already validated application spec."""
    if spec["kind"] not in NAMES:
        raise ValueError("不支持的草稿图种")
    doc, frame_check, frame_digest = _sheet(spec)
    if spec["kind"] == "chain":
        _chain(doc, spec["nodes"])
    elif spec["kind"] == "timing":
        _timing(doc, spec["parameters"])
    else:
        _plate(doc, spec["parameters"])
    buffer = io.StringIO()
    doc.write(buffer)
    data = doc.encode(buffer.getvalue())
    checks = [frame_check, "R2013 DXF 回读无修复项", _verify(data, spec)]
    return {"dxf": data, "preview": render_dxf_svg(data), "mime": "image/svg+xml",
            "checks": checks, "reference_sha256": frame_digest}
