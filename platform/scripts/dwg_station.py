"""Audit and edit a trusted DWG on a Windows engineering workstation (Python 3.11 + pywin32).

Run with a matching licensed full AutoCAD session already open. Never use
untrusted drawings. ObjectDBX uses that CAD installation and its object enablers.
No AutoCAD document window is opened and no CAD command text is accepted.

    python scripts/dwg_station.py inspect --source trusted.dwg --output objects.json
    python scripts/dwg_station.py apply --source trusted.dwg --task job.json --output candidate.dwg

The second command also creates candidate.dwg.review.json. The receipt contains
both model-space inventories including drawing text. Keep it with the sensitive
source drawing. Return it with job.json and candidate.dwg for a topology check.
The JSON is an unsigned engineering record, not a signature. Input coordinates
are WCS drawing units. Readback covers the listed top-level model-space
properties, not OLE contents, proxy data, block definition internals or layouts.
Review those details and the saved file format in CAD before relying on the result.

Autodesk references:
[ObjectDBX example](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-ActiveX-Reference/files/GUID-D9E0A89C-2D81-4141-8B88-B9AC6EAABD62.htm)
[Move](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-FF65DF24-D646-4DC2-894D-095E426DC2C1.htm)
[FieldCode](https://help.autodesk.com/cloudhelp/2016/RUS/AutoCAD-ActiveX/files/GUID-FE0C5004-B723-4AE8-888A-7DF11C765C89.htm)
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

SCHEMA = "QA-DWG-STATION/1"
REVIEW_SCHEMA = "QA-DWG-REVIEW/1"
_TYPES = {
    "AcDbLine": "LINE", "AcDbCircle": "CIRCLE", "AcDbArc": "ARC",
    "AcDbText": "TEXT", "AcDbMText": "MTEXT", "AcDbPoint": "POINT",
    "AcDbPolyline": "LWPOLYLINE", "AcDbBlockReference": "INSERT",
}
_ACTIONS = {"move": {"dx", "dy"}, "text": {"text"}, "radius": {"radius"}}
_WARNINGS = [
    "仅核对顶层模型空间的句柄、类型、图层和清单列出的可见属性。位移为 WCS 图纸单位。",
    "未验证 OLE 内容、代理数据、约束、反应器、扩展记录、图块内部、外参、布局及字体显示。",
    "ObjectDBX 重存可能升级 DWG 格式、重算字段或改变缩略图。请用原生 CAD 逐项复核后再提交。",
]


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _plain(text):
    return (isinstance(text, str) and bool(text.strip()) and text.isprintable()
            and len(text.encode("utf-16-le")) <= 480 and not re.search(r"[\\{}^]|%%|%<|>%", text))


def _unique(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result), "任务 JSON 含重复字段。")
    return result


def read_task(raw: bytes) -> dict:
    """Reject any extra property, expression or unknown operation before attaching to AutoCAD."""
    _require(0 < len(raw) <= 16384, "任务文件大小异常。")
    task = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    fields = {"schema", "source_sha256", "handle", "layer", "type", "action", "parameters"}
    _require(isinstance(task, dict) and set(task) == fields and task["schema"] == SCHEMA,
             "仅接受 QA-DWG-STATION/1 标准单图元任务。")
    _require(all(isinstance(task[k], str) for k in fields - {"parameters"}), "任务标识须为字符串。")
    _require(re.fullmatch(r"[a-fA-F0-9]{64}", task["source_sha256"]), "原图摘要格式错误。")
    _require(re.fullmatch(r"[1-9a-fA-F][a-fA-F0-9]{0,15}", task["handle"]), "图元句柄无效。")
    task["source_sha256"] = task["source_sha256"].lower()
    task["handle"] = task["handle"].upper()
    _require(task["layer"].isprintable() and 1 <= len(task["layer"]) <= 255, "图层名无效。")
    action, p = task["action"], task["parameters"]
    _require(task["type"] in _TYPES.values() and action in _ACTIONS
             and isinstance(p, dict) and set(p) == _ACTIONS[action], "图元类型、操作或参数项不支持。")
    if action == "text":
        _require(task["type"] in {"TEXT", "MTEXT"} and _plain(p["text"]),
                 "仅允许 1 至 240 个 UTF-16 单元的单行纯文本。")
    else:
        _require(all(type(v) in (int, float) and abs(v) <= 1e8 for v in p.values()), "坐标或半径超出允许范围。")
        if action == "move":
            _require(max(abs(p["dx"]), abs(p["dy"])) >= 1e-8, "位移过小。")
        else:
            _require(task["type"] in {"CIRCLE", "ARC"} and p["radius"] > 1e-8, "圆或圆弧的半径必须为正。")
    return task


@contextmanager
def _station():
    """Never create an AutoCAD instance, touch ActiveDocument, or use SendCommand."""
    if os.name != "nt":
        raise RuntimeError("本工具要求 Windows 完整版 AutoCAD 和 pywin32。")
    try:
        import pythoncom
        from win32com.client import GetActiveObject, VARIANT
    except ImportError as exc:
        raise RuntimeError("请在工作站安装 pywin32。") from exc
    pythoncom.CoInitialize()
    app = None
    try:
        app = GetActiveObject("AutoCAD.Application")
        yield app, lambda xyz: VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, xyz)
    finally:
        app = None
        pythoncom.CoUninitialize()


def _point(xyz):
    values = list(map(float, xyz))
    _require(len(values) == 3 and all(math.isfinite(x) for x in values), "图元坐标错误。")
    return values


def _entity(doc, e, layers):
    handle, native, layer = e.Handle.upper(), e.ObjectName, e.Layer
    _require(re.fullmatch(r"[1-9A-F][A-F0-9]{0,15}", handle), "工作站未能解析图元句柄。")
    if layer not in layers:
        obj = doc.Layers.Item(layer)
        layers[layer] = {"locked": bool(obj.Lock), "frozen": bool(obj.Freeze), "on": bool(obj.LayerOn)}
    status = layers[layer]
    kind = _TYPES.get(native)
    row = dict(handle=handle, type=kind or native, native=native, layer=layer,
               label=kind or native, points=[], actions=[], visible=bool(e.Visible))
    if not kind:
        # OLE, proxy, hatch, dimension etc. Never read embedded data or invoke them.
        return row
    row.update(normal=_point(e.Normal), extended=bool(e.HasExtensionDictionary),
               linetype=e.Linetype, lineweight=int(e.Lineweight))
    editable = (status["on"] and not status["locked"] and not status["frozen"]
                and row["visible"] and not row["extended"] and row["normal"] == [0, 0, 1])
    if kind == "LINE":
        row["points"] = [_point(e.StartPoint), _point(e.EndPoint)]
    elif kind == "POINT":
        row["points"] = [_point(e.Coordinates)]
    elif kind == "LWPOLYLINE":
        # xy pairs are OCS. Only +Z normal polylines have the required WCS xy axes.
        coords = list(e.Coordinates)
        _require(len(coords) >= 4 and len(coords) % 2 == 0, "多段线坐标不完整。")
        z = e.Elevation
        row["points"] = [_point([x, y, z]) for x, y in zip(coords[::2], coords[1::2])]
        row["closed"] = bool(e.Closed)
        row["bulges"] = [e.GetBulge(i) for i in range(len(row["points"]) - int(not row["closed"]))]
    elif kind in {"CIRCLE", "ARC"}:
        row.update(points=[_point(e.Center)], radius=float(e.Radius))
        if kind == "ARC":
            row.update(start_angle=e.StartAngle, end_angle=e.EndAngle)
        if editable:
            row["actions"].append("radius")
    elif kind == "INSERT":
        name = e.Name
        row.update(points=[_point(e.InsertionPoint)], label=name, rotation=e.Rotation,
                   scale=[e.XScaleFactor, e.YScaleFactor, e.ZScaleFactor],
                   attributed=bool(e.HasAttributes), dynamic=bool(e.IsDynamicBlock),
                   external=bool(doc.Blocks.Item(name).IsXRef))
        editable = (editable and not row["attributed"] and not row["external"]
                    and not row["dynamic"] and not name.startswith("*"))
    else:
        text = e.TextString
        row.update(text=text, label=text[:120], rotation=e.Rotation, style=e.StyleName, height=e.Height)
        if kind == "MTEXT":
            row.update(attachment=int(e.AttachmentPoint), width=e.Width)
            row["points"] = [_point(e.InsertionPoint)]
        else:
            row.update(alignment=int(e.Alignment), width_factor=e.ScaleFactor)
            if row["alignment"] in (3, 5):  # Aligned/Fit use two constrained reference points.
                editable = False
                row["points"] = [_point(e.InsertionPoint), _point(e.TextAlignmentPoint)]
            else:
                row["points"] = [_point(e.TextAlignmentPoint if row["alignment"] else e.InsertionPoint)]
        if editable and _plain(text):
            field = e.FieldCode()
            if field in ("", text):
                row["actions"].append("text")
    if editable:
        row["actions"].append("move")
    return row


def _catalog(doc, selected=None):
    rows, layers, target = {}, {}, None
    space = doc.ModelSpace
    for index in range(space.Count):
        obj = space.Item(index)
        row = _entity(doc, obj, layers)
        handle = row["handle"]
        _require(handle not in rows, "模型空间出现重复图元句柄。")
        rows[handle] = row
        if handle == selected:
            target = obj
    return {"layers": layers, "rows": rows}, target


def expected_row(task, before):
    """Shared, side-effect-free single-edit rules for the station and receipt reader."""
    _require(before["handle"] == task["handle"], "任务图元句柄不符。")
    _require(before["type"] == task["type"] and before["layer"] == task["layer"],
             "句柄对应的类型或图层与任务不符。")
    action, values = task["action"], task["parameters"]
    _require(action in before["actions"], "该图层、图元或原有文字格式不支持此操作。")
    expected = dict(before)
    if action == "text":
        text = values["text"]
        _require(text != before["text"], "文字未变化。")
        expected.update(text=text, label=text[:120])
    elif action == "radius":
        radius = float(values["radius"])
        _require(abs(radius - before["radius"]) >= 1e-8, "半径未变化。")
        expected["radius"] = radius
    else:
        dx, dy = float(values["dx"]), float(values["dy"])
        expected["points"] = [[x+dx, y+dy, z] for x, y, z in before["points"]]
        _require(expected["points"] != before["points"], "位移不足以改变图纸坐标。")
    return expected


def _apply(entity, task, before, variant):
    _require(entity is not None, "目标不在模型空间。")
    expected = expected_row(task, before)
    if task["action"] == "text":
        entity.TextString = expected["text"]
    elif task["action"] == "radius":
        entity.Radius = expected["radius"]
    else:
        p = task["parameters"]
        entity.Move(variant((0., 0., 0.)), variant((float(p["dx"]), float(p["dy"]), 0.)))
    return expected


def _same(a, b):
    if type(a) in (float, int) and type(b) in (float, int):
        return math.isclose(a, b, abs_tol=1e-9, rel_tol=0)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _json(info):
    return (json.dumps(info, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()


def _dwg_digest(path):
    _require(not path.is_symlink() and path.is_file(), "未找到有效的 DWG 文件。")
    with path.open("rb") as f:
        _require(re.fullmatch(rb"AC10[0-9]{2}", f.read(6)) and f.read(1), "DWG 文件头或长度异常。")
        f.seek(0)
        return file_digest(f, "sha256").hexdigest()


def _process(app, variant, original, candidate, task, digest):
    # A version-dependent ObjectDBX document, never a guessed fallback to visible Documents.Open.
    version = str(app.Version)
    match = re.match(r"^(\d{2})(?:\.|$)", version)
    _require(match and int(match[1]) >= 16, "无法识别当前 AutoCAD 的 ObjectDBX 版本。")
    program = "ObjectDBX.AxDbDocument." + match[1]
    report = dict(schema=SCHEMA, source_sha256=digest, engine=program, version=version,
                  warnings=_WARNINGS, scope="ModelSpace")
    doc = app.GetInterfaceObject(program)
    target = None
    try:
        doc.Open(str(original))
        handle = task["handle"] if task else None
        initial, target = _catalog(doc, handle)
        rows = initial["rows"]
        report.update(entity_count=len(rows), editable_count=sum(bool(r["actions"]) for r in rows.values()))
        if not task:
            return dict(**report, layers=initial["layers"], entities=list(rows.values()))
        _require(handle in rows, "目标句柄不在顶层模型空间。")
        expected = _apply(target, task, rows[handle], variant)
        doc.SaveAs(str(candidate))
    finally:
        # AxDbDocument releases its file when all object references go out of scope.
        target = doc = None

    committed = _dwg_digest(candidate)
    _require(committed != digest, "另存文件与源文件相同。")
    reader = app.GetInterfaceObject(program)
    try:
        reader.Open(str(candidate))
        actual, _ = _catalog(reader)
    finally:
        reader = None
    _require(_dwg_digest(candidate) == committed, "回读时文件已变化。")
    before = rows[handle]
    _require(not _same(expected, before), "目标图元没有有效变化。")
    wanted = dict(initial, rows={**rows, handle: expected})
    _require(_same(wanted, actual), "重开 DWG 后目标修改不符，或其他模型空间图元属性发生了变化。")
    return dict(**report, task=task, candidate_sha256=committed, before=before,
                after=actual["rows"][handle], verified=True, compared_other_entities=len(rows)-1,
                review_schema=REVIEW_SCHEMA, source_inventory=initial, candidate_inventory=actual,
                source_inventory_sha256=sha256(_json(initial)).hexdigest(),
                inventory_sha256=sha256(_json(actual)).hexdigest())


def _path(path, suffix, *, output=False):
    path = Path(path).absolute()
    _require(path.suffix.lower() == suffix and ":" not in str(path)[len(path.drive):]
             and not path.drive.startswith("\\\\") and not path.is_symlink(), "请指定可信工作站的本地普通文件。")
    if output:
        _require(path.parent.is_dir() and not path.exists(), "输出目录不存在，或目标已存在，禁止覆盖。")
    else:
        _require(path.is_file(), "输入文件不存在。")
    return path


def run(source, output, task_file=None):
    """Only final validated artifacts leave the private work directory. Never overwrite."""
    source = _path(source, ".dwg")
    output = _path(output, ".dwg" if task_file else ".json", output=True)
    task, receipt = None, None
    if task_file:
        path = _path(task_file, ".json")
        receipt = _path(str(output) + ".review.json", ".json", output=True)
        with path.open("rb") as stream:
            task = read_task(stream.read(16385))
    digest = _dwg_digest(source)
    _require(not task or digest == task["source_sha256"], "任务与原图 SHA-256 不一致。")
    with TemporaryDirectory(prefix="qa-dbx-", dir=output.parent) as scratch:
        local, candidate = Path(scratch, "source.dwg"), Path(scratch, "candidate.dwg")
        shutil.copyfile(source, local)
        _require(_dwg_digest(local) == digest, "原件复制期间发生变更。")
        with _station() as (app, variant):
            try:
                report = _process(app, variant, local, candidate, task, digest)
            finally:
                app = None
        _require(_dwg_digest(source) == digest and _dwg_digest(local) == digest, "原件或工作底稿已变化。")
        info = Path(scratch, "report.json")
        info.write_bytes(_json(report))
        # Same-volume hard links give exclusive create semantics even in a race.
        os.link(info, receipt or output)
        if task:
            try:
                os.link(candidate, output)
            except OSError:
                if receipt.exists() and receipt.samefile(info):
                    receipt.unlink()
                raise
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("Autodesk references")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("inspect", "apply"):
        cmd = commands.add_parser(operation)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
        if operation == "apply":
            cmd.add_argument("--task", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = run(args.source, args.output, getattr(args, "task", None))
    except (ValueError, RuntimeError, OSError, RecursionError) as exc:
        print(f"工作站未交付候选。{exc}", file=sys.stderr)
        return 1
    except Exception:
        print("ObjectDBX 访问失败，请检查完整版 AutoCAD 会话、文件兼容性和对象支持。", file=sys.stderr)
        return 1
    print(json.dumps({k: v for k, v in report.items() if k in (
        "engine", "source_sha256", "candidate_sha256", "entity_count", "editable_count", "verified")},
        ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
