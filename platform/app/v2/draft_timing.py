"""Recognize the supplied broken-axis timing DXFs and edit Rabi XY in a working copy.

All time measurements use ticks on the first continuous segment. INSUNITS is
a drawing convention and must never be used to infer electrical time.
"""
from __future__ import annotations

from hashlib import sha256
import io
import math

from ezdxf.lldxf.tagwriter import TagCollector

from . import cad_exchange
from .inspect import DXF_UNITS
from .preview import render_dxf_svg

_TITLES = {"Rabi timing diagram": "rabi", "T1 timing diagram": "t1", "T2* timing diagram": "t2star"}
_ROWS = ("CLK", "XY", "Z", "READ IN", "READ OUT", "TIME (ns)")
_MARK = "QA_DRAFT"
_TAIL = math.exp(-4.5)
_AREA = (math.sqrt(math.pi/18) * math.erf(math.sqrt(4.5)) - _TAIL) / (1 - _TAIL)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _read(raw):
    # Reuse the bounded text DXF reader, not the A01 geometric comparator.
    try:
        doc = cad_exchange._parse(raw)
        audit = doc.audit()
    except Exception as exc:
        raise ValueError("请提供不超过 2 MiB 的完整 R2007 或以上文本时序 DXF") from exc
    _require(not audit.errors and not audit.fixes, "DXF 需修复，拒绝自动改图")
    _require(len(doc.modelspace()) <= 256 and not any(b.block.dxf.flags & 12 for b in doc.blocks),
             "不支持带外部参照或过大的时序图")
    fields = {"LINE": {"BASE"}, "TEXT": {"TEXT", _MARK}, "LWPOLYLINE": {"WAVE", "CLK"}}
    for e in doc.modelspace():
        _require(e.dxf.layer in fields.get(e.dxftype(), ()) and not e.dxf.invisible,
                 "只支持指定时序模板的直线、文字与波形图元")
        layer = doc.layers.get(e.dxf.layer)
        _require(not (layer.is_off() or layer.is_frozen()), "部分图层不可见，请先核对原图")
        if e.dxftype() == "LWPOLYLINE":
            _require(not e.closed and not e.has_arc and not e.has_width and 2 <= len(e) <= 2048
                     and e.dxf.elevation == 0 and e.dxf.extrusion == (0, 0, 1),
                     "只支持开放、无弧段、无宽度的平面波形")
            points = e.get_points("xy")
        elif e.dxftype() == "LINE":
            points = [e.dxf.start, e.dxf.end]
        else:
            _require(0 < e.dxf.height < 100 and len(e.dxf.text) <= 100 and e.dxf.rotation == 0
                     and e.dxf.extrusion == (0, 0, 1)
                     and (e.dxf.align_point is None or e.dxf.align_point == e.dxf.insert),
                     "文字高度或锚点不符合时序模板")
            points = [e.dxf.insert]
        _require(all(abs(p[0]) < 1e5 and abs(p[1]) < 1e5 and (len(p) == 2 or p[2] == 0)
                     for p in points), "时序图坐标超界或不在二维平面内")
    return doc


def _labels(space):
    text = space.query('TEXT[layer=="TEXT"]')
    labels = {e.dxf.text: e.dxf.insert for e in text}
    titles = _TITLES.keys() & labels.keys()
    _require(len(text) == len(labels) and len(titles) == 1 and set(_ROWS) <= labels.keys(),
             "未找到唯一的时序图标题、通道名或 TIME (ns) 标注")
    title = titles.pop()
    tags = [labels[s] for s in _ROWS]
    _require(len({p.x for p in tags}) == 1 and all(a.y > b.y for a, b in zip(tags, tags[1:])),
             "时序通道顺序或标签位置不符")
    ticks = [(k, v) for k, v in labels.items() if k not in (*_ROWS, title)]
    _require(all(k.isdecimal() and len(k) < 8 and float(k) >= 0 and pos.y < tags[-1].y for k, pos in ticks),
             "时间刻度不是有效的数字标注")
    return title, {s: labels[s].y for s in _ROWS}, sorted((float(k), p.x) for k, p in ticks)


def _scale(lines, rows, ticks, kind):
    row = rows["TIME (ns)"]

    def spans_at(level):
        return sorted((a.x, b.x) for a, b in lines if a.y == b.y == level)

    spans = spans_at(row)
    _require(len(spans) == 4 and all(x < y for x, y in spans)
             and all(a[1] < b[0] for a, b in zip(spans, spans[1:]))
             and all(spans_at(y) == spans for y in rows.values()), "各通道的基线或断轴不一致")
    left, right = spans[1]
    lead = [(t, x) for t, x in ticks if left < x < right]
    _require(len(lead) == (2 if kind == "rabi" else 4) and lead[0][0] == 0 and lead == ticks[:-1]
             and spans[2][0] < ticks[-1][1] < spans[2][1], "断轴前时间刻度不足或不一致")
    # The full-height zero reference line is not a tick. Long, centred ticks
    # must each have one numeric label. Short ticks are optional subdivisions.
    marks = [(a.x, b.y - a.y) for a, b in lines if a.x == b.x and a.y < row < b.y
             and abs((a.y + b.y)/2 - row) < 1e-7]
    _require(bool(marks), "未找到时轴刻度线")
    longest = max(h for _, h in marks)
    major = [x for x, h in marks if abs(h-longest) < 1e-7]
    _require(len(set(x for x, _ in marks)) == len(marks)
             and len(set(t for t, _ in ticks)) == len(ticks)
             and sorted(major) == [x for _, x in ticks], "时间标注与主刻度线无法一一对应")
    origin = lead[0][1]
    _require(lead[1][0] > 0, "时间起点重复")
    step = (lead[1][1] - origin)/lead[1][0]
    _require(1e-3 < step < 1e3 and all(abs(x-origin-t*step) < 1e-7 for t, x in lead),
             "断轴前时间刻度不在线性坐标上")
    _require(ticks[-1][0] > (ticks[-1][1]-origin)/step,
             "断轴后的时间标注与省略区间不符")
    return {"unit": "ns", "drawing_units_per_ns": step, "origin_x": origin,
            "first_segment_end_x": right, "ticks": [dict(ns=t, x=x) for t, x in lead],
            "post_break_tick": {"ns": ticks[-1][0], "x": ticks[-1][1]}}


def _clock(space, rows, scale):
    """Validate two separate digital traces without inferring time across the break."""
    segments = sorted((e.get_points("xy") for e in space.query('LWPOLYLINE[layer=="CLK"]')),
                      key=lambda points: points[0][0])
    _require(len(segments) == 2 and segments[0][0][0] == scale["origin_x"]
             and segments[0][-1][0] <= scale["first_segment_end_x"] < segments[1][0][0],
             "CLK 通道与断轴不匹配")
    low = rows["CLK"]
    high = max(y for _, y in segments[0])
    for pts in segments:
        _require(len(pts) >= 4 and {y for _, y in pts} == {low, high} and high > low
                 and all((x < u and y == v) or (x == u and y != v)
                         for (x, y), (u, v) in zip(pts, pts[1:])),
                 "CLK 必须是独立且从左到右的两段矩形波")


def _pair(space, rows, channel, scale):
    """Identify both traces from adjacent lanes, line types and shared vertices."""
    y = rows[channel]
    half = min(abs(y-yy) for yy in rows.values() if yy != y)/2
    lo, hi = scale["origin_x"], scale["first_segment_end_x"]
    pair = {}
    for e in space.query('LWPOLYLINE[layer=="WAVE"]'):
        if not any(lo <= x < hi-1 and abs(yy-y) < half for x, yy in e.get_points("xy")):
            continue
        style = e.dxf.linetype.upper()
        _require(style in ("DASHED", "BYLAYER") and style not in pair,
                 channel + " 波形分支重复或线型不明")
        pair[style] = e
    _require(len(pair) == 2, channel + " 缺少包络或载波")
    env, carrier = pair["DASHED"], pair["BYLAYER"]
    a, b = env.get_points("xy"), carrier.get_points("xy")
    _require(len(a) == len(b) >= 4 and a[0] == b[0] == (lo, y) and a[-1][0] <= hi
             and all(p[0] < q[0] for p, q in zip(a, a[1:]))
             and all(x == u and abs(v-y) < half and 0 <= z-y < half for (x, z), (u, v) in zip(a, b)),
             channel + " 包络和载波的采样位置不符或跨越断轴")
    return env, carrier


def _pulses(pair, row, scale, kind):
    env, carrier = [e.get_points("xy") for e in pair]
    step, x0 = scale["drawing_units_per_ns"], scale["origin_x"]
    zeros = [i for i, (_, y) in enumerate(env) if y == row]
    intervals = [(i, j) for i, j in zip(zeros, zeros[1:]) if j > i+1]
    _require(len(intervals) == (2 if kind == "t2star" else 1)
             and intervals[0][0] == 0 and intervals[-1][1] == len(env)-2
             and zeros[-1] == len(env)-1, "XY 包络区间与时序类型不匹配")
    peak = max(y-row for _, y in env)
    pulses = []
    for i, j in intervals:
        start, end = env[i][0], env[j][0]
        _require(j-i >= 24 and end > start and (end-start)/step <= (j-i)/8,
                 "XY 采样分辨率不足")
        for index, (x, y) in enumerate(env[i:j+1]):
            u = (x-start)/(end-start)
            _require(abs(u - index/(j-i)) < 1e-7, "XY 采样不均匀，不能可靠修改脉宽")
            g = (math.exp(-18*(u-.5)**2) - _TAIL)/(1-_TAIL)
            _require(abs(y-row-peak*g) < 1e-7, "XY 与截断移零高斯包络不一致")
        pulses.append({"start_ns": round((start-x0)/step, 9), "end_ns": round((end-x0)/step, 9),
                       "width_ns": round((end-start)/step, 9)})
    _require(all(abs(v-row-(y-row)*math.sin(math.pi*(x-x0)/step)) < 1e-7
                 for (x, y), (_, v) in zip(env, carrier)), "XY 的示意载波或时间刻度与原模板不符")
    return pulses, peak


def _stamp(pulse_ns):
    return f"DRAFT WORKING COPY / NOT FOR RELEASE    XY {pulse_ns:g} ns"


def _inspect(raw):
    doc = _read(raw)
    space = doc.modelspace()
    title, rows, ticks = _labels(space)
    lines = [(e.dxf.start, e.dxf.end) for e in space.query("LINE")]
    kind = _TITLES[title]
    scale = _scale(lines, rows, ticks, kind)
    _clock(space, rows, scale)
    pair = _pair(space, rows, "XY", scale)
    pulses, peak = _pulses(pair, rows["XY"], scale, kind)
    starts = []
    for name in ("READ IN", "READ OUT"):
        envelope, carrier = _pair(space, rows, name, scale)
        env = envelope.get_points("xy")
        _require(env[1][1] == rows[name] and env[2][1] > rows[name] and all(
            y == env[2][1] for _, y in env[2:]), name + " 的读出起点不明")
        _require(all(abs(value-rows[name]) <= amplitude-rows[name]+1e-7
                     for (_, value), (_, amplitude) in zip(carrier.get_points("xy"), env)),
                 name + " 示意载波超出读出包络")
        starts.append(round((env[1][0]-scale["origin_x"])/scale["drawing_units_per_ns"], 9))
    _require(pulses[-1]["end_ns"] <= starts[0] < starts[1], "驱动、输入读出和输出读出的时间顺序不符")
    width = pulses[0]["width_ns"]
    # Keep at least eight samples per ns at the new width, just as on import.
    limit = min(starts[0], (len(pair[0])-2)/8)
    locked = any(name in doc.layers and doc.layers.get(name).is_locked() for name in ("WAVE", _MARK))
    editable = kind == "rabi" and not locked
    stamps = list(space.query('TEXT[layer=="QA_DRAFT"]'))
    _require(not stamps or (len(stamps) == 1 and stamps[0].dxf.text == _stamp(width)), "草稿标记与几何不符")
    info = {
        "kind": kind, "title": title, "source_sha256": sha256(raw).hexdigest(),
        "dxf_version": doc.dxfversion, "insunits": doc.units, "drawing_unit": DXF_UNITS.get(doc.units, "unknown"),
        "labels": list(rows), "entity_count": len(space), "time_scale": scale, "pulses": pulses,
        "editable": editable, "editable_range_ns": [1., limit] if editable else [],
        "pulse_ns": width, "read_start_ns": starts[0], "read_out_start_ns": starts[1],
        "envelope": "shifted_gaussian", "carrier_period_ns": 2., "xy_peak_drawing_units": peak,
        "normalized_area": _AREA, "xy_handles": [e.dxf.handle for e in pair],
        "working_copy": bool(stamps),
        "notes": ["以断轴前 TIME (ns) 刻度为准，不跨断轴推算读出时长。",
                  "读出起点取 READ IN 包络上升沿左端。",
                  "XY 是截断移零高斯包络。图示振幅和 2 ns 载波周期不代表硬件标定。"],
    }
    if kind != "rabi":
        info["notes"].append("T1 和 T2* 支持识别，暂不支持自动改图。")
    elif locked:
        info["notes"].append("波形层或草稿标注层已锁定，本次只读。")
    elif limit < starts[0]:
        info["notes"].append(f"为保留原采样点数，脉宽最多可调至 {limit:g} ns。")
    return info, doc, pair, stamps


def _validated(raw):
    try:
        return _inspect(raw)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("时序图结构损坏或无法可靠识别") from exc


def recognize(raw: bytes) -> dict:
    """No filesystem paths or prompt text are accepted as geometry."""
    return _validated(raw)[0]


def _untouched(doc, handles):
    return {e.dxf.handle: TagCollector.dxftags(e, doc.dxfversion) for e in doc.modelspace()
            if e.dxf.handle not in handles and e.dxf.layer != _MARK}


def edit(raw: bytes, pulse_ns: float) -> dict:
    """Edit only the XY envelope, its carrier, and a visible working-copy annotation."""
    before, doc, pair, stamps = _validated(raw)
    _require(before["kind"] == "rabi", "仅支持 Rabi 时序图的 XY 脉宽修改")
    _require(before["editable"], "波形层或草稿标注层已锁定")
    read_start = before["read_start_ns"]
    limit = before["editable_range_ns"][1]
    _require(type(pulse_ns) in (int, float) and 1 <= pulse_ns <= limit
             and abs(round(pulse_ns, 3)-pulse_ns) < 1e-9,
             f"脉宽须在 1 至 {limit:g} ns 内且不超过三位小数，不能与读出重叠")
    pulse_ns = round(float(pulse_ns), 3)
    _require(pulse_ns != before["pulse_ns"], "目标脉宽与当前值一致，未改图")
    unchanged = _untouched(doc, before["xy_handles"])
    env, carrier = pair
    row = env[0][1]
    x0, step = before["time_scale"]["origin_x"], before["time_scale"]["drawing_units_per_ns"]
    # Keep normalized envelope samples and peak. Recalculate the sinusoid at
    # each NEW time, since stretching the carrier would also change its period.
    end = env[-2][0]
    for i, (x, y) in enumerate(env.get_points("xy")[:-1]):
        t = (x-x0)/(end-x0)*pulse_ns
        env[i] = (x0+t*step, y)
        carrier[i] = (x0+t*step, row+(y-row)*math.sin(math.pi*t))
    if stamps:
        stamps[0].dxf.text = _stamp(pulse_ns)
    else:
        if _MARK not in doc.layers:
            doc.layers.add(_MARK, color=1)
        axis = doc.modelspace().query('TEXT[text=="TIME (ns)"]').first
        doc.modelspace().add_text(_stamp(pulse_ns), height=axis.dxf.height*.65,
            dxfattribs={"layer": _MARK}).set_placement((x0, axis.dxf.insert.y - 4*axis.dxf.height))
    stream = io.StringIO()
    doc.write(stream)
    dxf = doc.encode(stream.getvalue())
    after, copy, _, _ = _validated(dxf)
    _require(after["working_copy"] and after["pulse_ns"] == pulse_ns
             and after["xy_handles"] == before["xy_handles"]
             and after["time_scale"] == before["time_scale"] and after["read_start_ns"] == read_start
             and after["xy_peak_drawing_units"] == before["xy_peak_drawing_units"]
             and unchanged == _untouched(copy, before["xy_handles"]), "改图回读不一致，已停止交付")
    return {"dxf": dxf, "preview": render_dxf_svg(dxf), "mime": "image/svg+xml",
            "before": before, "after": after,
            "changes": [f"XY 脉宽 {before['pulse_ns']:g} → {pulse_ns:g} ns",
                        f"驱动结束至读出开始的间隔 {read_start-before['pulse_ns']:g} → {read_start-pulse_ns:g} ns",
                        "同步调整 XY 包络和示意载波，标明工作副本"],
            "checks": [f"DXF 回读脉宽 {pulse_ns:g} ns，读出起点保持 {read_start:g} ns",
                       "高斯包络峰值与示意载波周期保留",
                       f"另 {len(unchanged)} 个模型图元逐项一致"]}
