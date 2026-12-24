"""Review an unsigned ObjectDBX receipt and rebuild bounded topology-only DXF copies.

The service never sends commands to AutoCAD. The receipt binds observations to
file digests but cannot authenticate their origin. Where available, the isolated
DWG decoder provides a separate check of the geometry used by the recognizer.
"""
from __future__ import annotations

from hashlib import sha256
import json
import math
import re

import ezdxf
from ezdxf.lldxf.validator import is_valid_layer_name

from scripts import dwg_station as workstation

from . import drawing_entities as drawings

MAX_DWG = 64 * 1024**2
MAX_REVIEW = 16 * 1024**2
MAX_TASK = 16384

_BASE = {"handle", "native", "type", "layer", "label", "points", "actions", "visible"}
_COMMON = {"normal", "extended", "linetype", "lineweight"}
_PROPERTIES = {
    "LINE": set(), "POINT": set(), "CIRCLE": {"radius"},
    "ARC": {"radius", "start_angle", "end_angle"}, "LWPOLYLINE": {"closed", "bulges"},
    "TEXT": {"text", "height", "rotation", "style", "alignment", "width_factor"},
    "MTEXT": {"text", "height", "rotation", "style", "attachment", "width"},
    "INSERT": {"rotation", "scale", "attributed", "dynamic", "external"},
}
_FIELDS = {"schema", "engine", "version", "warnings", "scope", "source_sha256", "candidate_sha256",
           "entity_count", "editable_count", "task", "before", "after", "verified", "compared_other_entities",
           "review_schema", "source_inventory", "candidate_inventory", "source_inventory_sha256", "inventory_sha256"}


def _check(ok, message="工作站回读清单的图元字段不完整或格式异常。"):
    if not ok:
        raise ValueError(message)


def _digest(data):
    return sha256(data).hexdigest()


def _number(x):
    return type(x) in (float, int) and abs(x) <= 1e9


def _vector(p):
    return isinstance(p, list) and len(p) == 3 and all(_number(n) for n in p)


def _name(x, size=255):
    return isinstance(x, str) and 0 < len(x) <= size and x.isprintable()


def _validate_row(handle, row, layers):
    _check(re.fullmatch(r"[1-9A-F][0-9A-F]{0,15}", handle) and isinstance(row, dict) and
           _BASE <= row.keys() and row["handle"] == handle and _name(row["layer"]) and row["layer"] in layers
           and _name(row["native"]) and type(row["visible"]) is bool and isinstance(row["actions"], list))
    kind = workstation._TYPES.get(row["native"])
    if not kind:
        _check(set(row) == _BASE and row["type"] == row["native"] == row["label"]
               and not row["actions"] and row["points"] == [])
        return
    _check(set(row) == _BASE | _COMMON | _PROPERTIES[kind] and kind == row["type"]
           and type(row["extended"]) is bool and _vector(row["normal"]) and _name(row["linetype"])
           and type(row["lineweight"]) is int and abs(row["lineweight"]) < 10000)
    layer = layers[row["layer"]]
    editable = (row["visible"] and layer["on"] and not layer["locked"] and not layer["frozen"]
                and not row["extended"] and row["normal"] == [0, 0, 1])
    actions = []
    points = row["points"]
    _check(isinstance(points, list) and len(points) <= 8192 and all(_vector(p) for p in points))
    n = 2 if kind == "LINE" else 1
    for prop in {"rotation", "radius", "height", "width", "width_factor", "start_angle", "end_angle"} & row.keys():
        _check(_number(row[prop]))
    if kind in {"TEXT", "MTEXT"}:
        _check(_name(row["style"]) and row["height"] > 0 and isinstance(row["text"], str)
               and len(row["text"]) <= 32768 and row["label"] == row["text"][:120])
        if kind == "MTEXT":
            _check(type(row["attachment"]) is int and 1 <= row["attachment"] <= 9 and row["width"] >= 0)
        else:
            _check(type(row["alignment"]) is int and 0 <= row["alignment"] <= 14 and row["width_factor"] > 0)
            if row["alignment"] in (3, 5):
                n, editable = 2, False
        # A field may suppress the text action on a station. Never grant it here.
        if editable and workstation._plain(row["text"]) and "text" in row["actions"]:
            actions.append("text")
    elif kind == "INSERT":
        _check(_name(row["label"]) and _vector(row["scale"]) and
               all(type(row[k]) is bool for k in ("dynamic", "external", "attributed")))
        editable = editable and not (row["dynamic"] or row["external"] or row["attributed"]
                                     or row["label"].startswith("*"))
    else:
        _check(row["label"] == kind)
        if kind in {"ARC", "CIRCLE"}:
            _check(row["radius"] > 0)
            if editable:
                actions.append("radius")
        if kind == "LWPOLYLINE":
            n = len(points)
            _check(n > 1 and type(row["closed"]) is bool and isinstance(row["bulges"], list)
                   and len(row["bulges"]) == n - int(not row["closed"]) and all(map(_number, row["bulges"])))
    if editable:
        actions.append("move")
    _check(n == len(points) and row["actions"] == actions, "图元坐标数量或可执行动作与工作站规则不符。")


def _inventory(data, digest):
    _check(isinstance(data, dict) and set(data) == {"layers", "rows"})
    rows, layers = data["rows"], data["layers"]
    _check(isinstance(rows, dict) and 1 <= len(rows) <= 5000 and isinstance(layers, dict)
           and 1 <= len(layers) <= 512, "请拆分工作站图纸，单次最多 5000 个图元、512 个图层。")
    for name, status in layers.items():
        _check(_name(name) and isinstance(status, dict) and set(status) == {"locked", "frozen", "on"}
               and all(type(v) is bool for v in status.values()))
    _check(len({name.casefold() for name in layers}) == len(layers), "存在图层名称冲突。")
    for k, row in rows.items():
        _validate_row(k, row, layers)
    _check(set(layers) == {r["layer"] for r in rows.values()}
           and sum(len(r["points"]) for r in rows.values()) <= 60000, "工作站图层或顶点数量异常。")
    _check(_digest(workstation._json(data)) == digest, "工作站模型空间清单摘要不符。")
    return rows


def _read(review, job, original, changed):
    data = json.loads(review.decode("utf-8-sig"), object_pairs_hook=workstation._unique)
    _check(isinstance(data, dict) and data.get("schema") == workstation.SCHEMA
           and data.get("review_schema") == workstation.REVIEW_SCHEMA and set(data) == _FIELDS,
           "需要新版 dwg_station.py apply 生成的完整回读文件。")
    _check(data["scope"] == "ModelSpace" and data["verified"] is True
           and data["warnings"] == workstation._WARNINGS and _name(data["version"], 100)
           and re.match(r"^[0-9]{2}(?:\.|$)", data["version"]) and int(data["version"][:2]) >= 16
           and data["engine"] == "ObjectDBX.AxDbDocument." + data["version"][:2],
           "工作站版本、检查范围或回读结果异常。")
    _check(job["source_sha256"] == data["source_sha256"] == original
           and data["candidate_sha256"] == changed and changed != original,
           "原图、任务或候选 DWG 摘要不匹配。")
    # Do not pretty-print an untrusted, potentially deeply nested payload to compare it.
    # Equality alone accepts 1 == True. _same also checks boolean and container types.
    _check(data["task"] == job and workstation._same(data["task"], job), "回读记录中的任务不匹配。")
    start, end = data["source_inventory"], data["candidate_inventory"]
    before, after = _inventory(start, data["source_inventory_sha256"]), _inventory(end, data["inventory_sha256"])
    h = job["handle"]
    _check(before.keys() == after.keys() and h in before and start["layers"] == end["layers"],
           "重开图纸后句柄集合或图层状态发生变化。")
    counts = {"entity_count": len(before), "editable_count": sum(bool(r["actions"]) for r in before.values()),
              "compared_other_entities": len(before)-1}
    _check(all(type(data[k]) is int and data[k] == v for k, v in counts.items()), "工作站清单计数不符。")
    expected = workstation.expected_row(job, before[h])
    _check(workstation._same(data["before"], before[h]) and workstation._same(data["after"], after[h])
           and not workstation._same(before[h], after[h]) and workstation._same(expected, after[h]),
           "工作站回读的目标图元改动与任务不一致。")
    _check(all(workstation._same(row, after[k]) for k, row in before.items() if k != h),
           "目标以外的图元发生变化。")
    return data


def _omission(row, layers):
    """Restrict projections to shapes the vector-topology reader actually handles."""
    kind, name, pts = row["type"], row["layer"], row["points"]
    status = layers[name]
    if not row["visible"] or not status["on"] or status["frozen"]:
        return "隐藏或冻结"
    if not is_valid_layer_name(name) or re.search(r"^DIM(ENSION)?S?(_.*)?$|尺寸|图框|^DEFPOINTS$", name, re.I):
        return "图框、标注或不支持的图层"
    if row["native"] not in workstation._TYPES or kind in {"INSERT", "ARC"}:
        return "未展开图块、曲线或其他受限类型"
    if row["normal"] != [0, 0, 1] or any(p[2] != 0 for p in pts):
        return "非 WCS 的 XY 平面图元"
    if kind == "LINE" and pts[0] == pts[1]:
        return "零长度线段"
    if kind in {"TEXT", "MTEXT"} and (not workstation._plain(row["text"]) or row.get("alignment") in {3, 5}):
        return "复杂文字、空文字或双定位文字"
    if kind == "POINT" and not re.search(r"junction|node|dot|节点|接点", name, re.I):
        return "未标记为接点的独立点"
    if kind == "LWPOLYLINE":
        if len(pts) > 64 or any(row["bulges"]):
            return "长多段线或含弧段"
        if row["closed"] or pts[0] == pts[-1]:
            from .draft_topology_reader import _rect, bounds
            path = [tuple(p[:2]) for p in pts]
            if path[-1] == path[0]:
                path.pop()
            if not _rect(path, bounds(path)):
                return "非矩形闭合多段线"
    return None


def _project(inventory, handles, seed):
    """Preserve insertion/attachment anchors for topology, not drafting typography."""
    doc = ezdxf.new("R2010", units=0)
    space = doc.modelspace()
    mapping = {}
    for h in handles:
        row = inventory["rows"][h]
        pts, kind, layer = row["points"], row["type"], row["layer"]
        if layer not in doc.layers:
            doc.layers.add(layer)
        attrs = {"layer": layer}
        if kind == "LINE":
            e = space.add_line(*pts, dxfattribs=attrs)
        elif kind == "CIRCLE":
            e = space.add_circle(pts[0], row["radius"], dxfattribs=attrs)
        elif kind == "POINT":
            e = space.add_point(pts[0], dxfattribs=attrs)
        elif kind == "LWPOLYLINE":
            e = space.add_lwpolyline([p[:2] for p in pts], close=row["closed"], dxfattribs=attrs)
        elif kind == "TEXT":
            attrs.update(insert=pts[0], height=row["height"], width=row["width_factor"],
                         rotation=math.degrees(row["rotation"]))
            e = space.add_text(row["text"], dxfattribs=attrs)
        elif kind == "MTEXT":
            attrs.update(insert=pts[0], char_height=row["height"], width=row["width"],
                         rotation=math.degrees(row["rotation"]), attachment_point=row["attachment"])
            e = space.add_mtext(row["text"], dxfattribs=attrs)
        else:
            raise ValueError("工作站图元不能可靠投影。")
        mapping[h] = e.dxf.handle
    return drawings._stable_exchange(doc, seed.encode("ascii")), mapping


def _matches(row, attrs):
    """Compare native WCS geometry used for connectivity, without comparing typography."""
    kind = row["type"]
    if attrs.get("invisible") or tuple(attrs.get("extrusion", (0, 0, 1))) != (0, 0, 1):
        return False
    if kind == "LINE":
        pts = [attrs["start"], attrs["end"]]
    elif kind == "CIRCLE":
        pts = [attrs["center"]]
        if not workstation._same(attrs["radius"], row["radius"]):
            return False
    elif kind == "POINT":
        pts = [attrs["location"]]
    elif kind == "LWPOLYLINE":
        if bool(attrs["closed"]) != row["closed"] or any(attrs.get("bulges") or ()):
            return False
        pts = [[p[0], p[1], attrs.get("elevation", 0)] for p in attrs["points"]]
    elif kind in {"TEXT", "MTEXT"}:
        if attrs["text"] != row["text"]:
            return False
        point = attrs["insert"]
        if kind == "TEXT" and (attrs.get("halign") or attrs.get("valign")):
            point = attrs.get("align_point") or point
        pts = [point]
    else:
        return False
    return workstation._same(pts, row["points"])


def _crosscheck(raw, inventory, handles):
    if len(raw) > drawings._LIMIT or not drawings.capabilities()["available"]:
        return False
    try:
        native, _ = drawings._native(raw)
    except ValueError:
        return False
    if native["version"] in {"AC1012", "AC1014"}:
        return False
    table = {e["handle"]: e for e in native["entities"]}
    complete = native["editable"]
    if complete:
        _check(len(table) == len(native["entities"]) and table.keys() == inventory["rows"].keys(),
               "独立 DWG 回读的顶层句柄集合与工作站清单不一致。")
    for h in handles:
        row = inventory["rows"][h]
        if h not in table:  # a partial native decoder cannot authenticate a missing row
            complete = False
            continue
        item = table[h]
        a = item["attrs"]
        same = item["type"] == row["type"] and a.get("layer", row["layer"]) == row["layer"]
        if complete:
            layer = native["layers"].get(row["layer"])
            same = (same and "layer" in a and layer is not None
                    and not (layer.get("off") or layer.get("frozen"))
                    and bool(layer.get("locked")) == inventory["layers"][row["layer"]]["locked"])
        try:
            same = same and _matches(row, a)
        except KeyError as exc:
            if complete:
                raise ValueError("独立 DWG 回读缺少必要图元信息。") from exc
            continue
        _check(same, "独立 DWG 回读与工作站图元的类型、位置、可见性或内容不一致。")
    return complete


def _validate(source, candidate, task, review):
    _check(all(type(raw) is bytes and 7 < len(raw) <= MAX_DWG and re.fullmatch(rb"AC10[0-9]{2}\x00", raw[:7])
               for raw in (source, candidate)), "原图及候选应为不超过 64 MiB 的 DWG 文件。")
    _check(type(review) is bytes and 0 < len(review) <= MAX_REVIEW
           and type(task) is bytes and 0 < len(task) <= MAX_TASK, "任务或回读文件为空或超过大小上限。")
    _check(review.count(b"{") <= 16000 and review.count(b"[") <= 180000 and review.count(b",") <= 900000,
           "工作站回读文件过于复杂，请分图核验。")
    job = workstation.read_task(task)
    data = _read(review, job, _digest(source), _digest(candidate))
    start, end = data["source_inventory"], data["candidate_inventory"]
    handles, omitted = [], []
    for h in sorted(start["rows"], key=lambda key: int(key, 16)):
        row = start["rows"][h]
        reason = _omission(row, start["layers"]) or _omission(end["rows"][h], end["layers"])
        if reason:
            omitted.append(dict(handle=h, type=row["type"], reason=reason))
        else:
            handles.append(h)
    # Do both checks even when only one file can be decoded independently.
    src_ok = _crosscheck(source, start, handles)
    dst_ok = _crosscheck(candidate, end, handles)
    before, mapping = _project(start, handles, data["source_inventory_sha256"])
    after, updated = _project(end, handles, data["inventory_sha256"])
    _check(mapping == updated, "前后 DXF 交换句柄不一致。")
    target = mapping.get(job["handle"])
    trust = "dwg_crosscheck" if src_ok and dst_ok and not omitted else "inventory_only"
    warnings = ["工作站回执未签名，SHA-256 只绑定文件，不验证操作者或软件身份。",
                "DXF 仅供平面拓扑分析。保留文字定位点，不保留排版、样式、图纸单位及元数据。"]
    if trust == "inventory_only":
        warnings.append("未完成前后 DWG 全部投影几何的独立核对。回执仅供人工核查，范围完整时可作探索仿真。")
    if omitted:
        warnings.append(f"有 {len(omitted)} 个图元未能参与拓扑分析，禁用模型生成。列表最多列出 100 个。")
    if target is None:
        warnings.append("修改目标不在可分析的平面图元内。")
    report = {k: data[k] for k in (
        "source_sha256", "candidate_sha256", "engine", "version", "task", "entity_count",
        "compared_other_entities", "review_schema", "source_inventory_sha256", "inventory_sha256")}
    report.update(review_sha256=_digest(review), task_sha256=_digest(task), trust=trust,
                  before_dxf_sha256=_digest(before), after_dxf_sha256=_digest(after),
                  before=dict(start["rows"][job["handle"]], dxf_handle=target),
                  after=dict(end["rows"][job["handle"]], dxf_handle=target),
                  dxf_handles=mapping, projected_count=len(handles), omitted_count=len(omitted),
                  omitted=omitted[:100], target_projected=target is not None,
                  simulation_ready=not omitted and target is not None, warnings=warnings + workstation._WARNINGS)
    return {"before_dxf": before, "after_dxf": after, "report": report}


def validate_review(source: bytes, candidate: bytes, task: bytes, review: bytes) -> dict:
    """Fail closed on mismatch. Never certify native edits or accept file paths."""
    try:
        return _validate(source, candidate, task, review)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("请提交 UTF-8 格式的工作站 JSON 文件。") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("工作站记录无法安全核对或导出平面几何，请检查文件。") from exc
