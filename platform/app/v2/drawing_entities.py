"""Handle-based, single-entity edits to a working copy. No source paths are accepted.

Native DWG input is decoded by an isolated local worker. Its DXF is a model-space
exchange representation. The two results are compared before they may be returned.
"""
from __future__ import annotations

from hashlib import sha256
from importlib import metadata
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore
from uuid import UUID

import ezdxf
from ezdxf.lldxf.tagwriter import TagCollector

from . import cad_exchange
from .inspect import DXF_UNITS

_DWG_ENGINE = "ezdwg 0.24.0"
_WORKER = Path(__file__).with_name("draft_entities_worker.py").resolve()
_SLOTS = BoundedSemaphore(2)
_MOVABLE = {"TEXT", "MTEXT", "LINE", "LWPOLYLINE", "CIRCLE", "ARC", "POINT", "INSERT"}
_HANDLE = re.compile(r"[0-9A-F]{1,16}")
_LIMIT = 32 * 1024**2


def capabilities():
    path = _WORKER.parents[2] / ".venv" / "dwg"
    packages = metadata.distributions(path=[str(path)]) if path.is_dir() else ()
    local = next((d.version for d in packages if d.name == "ezdwg"), None)
    try:
        ok = (local or metadata.version("ezdwg")) == "0.24.0"
    except metadata.PackageNotFoundError:
        ok = False
    return dict(available=ok, engine=_DWG_ENGINE, hint=(
        "支持部分 2D 模型空间。含嵌入对象或无法复核的实体时不改写。"
        if ok else "未安装本机 DWG 组件，请安装 requirements-cad.txt 中的 ezdwg 0.24.0。"))


def _native(raw, change=None):
    if not capabilities()["available"]:
        raise ValueError(capabilities()["hint"])
    if not _SLOTS.acquire(blocking=False):
        raise ValueError("DWG 解析繁忙，请稍后重试。")
    try:
        with tempfile.TemporaryDirectory(prefix="qa-dwg-") as root:
            # Do not inherit login credentials, model keys or user-selected plug-in paths.
            env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "LANG", "LC_ALL") if k in os.environ}
            env.update(TEMP=root, TMP=root, TMPDIR=root, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
            folder = Path(root)
            (folder/"source.dwg").write_bytes(raw)
            (folder/"request.json").write_text(json.dumps(change or {}, allow_nan=False), encoding="utf8")
            child = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(_WORKER)],
                                   cwd=root, env=env, timeout=20, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            model, candidate = folder/"model.json", folder/"candidate.dwg"
            if child.returncode or model.is_symlink() or not 0 < model.stat().st_size <= 8 * 1024**2:
                raise ValueError
            result = json.loads(model.read_bytes())
            dwg = None
            if change and result.get("verified_dwg"):
                if candidate.is_symlink() or not 0 < candidate.stat().st_size <= _LIMIT:
                    raise ValueError
                dwg = candidate.read_bytes()
                if not dwg.startswith(result["verified_dwg"].encode("ascii")):
                    raise ValueError
            return result, dwg
    except subprocess.TimeoutExpired as exc:
        raise ValueError("DWG 解码超时，请简化图纸后重试。") from exc
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise ValueError("DWG 无法解码或回读。请用原 CAD 核对版本、图块和实体。") from exc
    finally:
        _SLOTS.release()


def _make(space, row):
    kind, a = row["type"], row["attrs"]
    common = dict(layer=a["layer"], color=a.get("color_index", 256),
                  lineweight=a.get("lineweight", -1), invisible=int(a.get("invisible", False)))
    if a.get("true_color") is not None:
        common["true_color"] = a["true_color"]
    if a.get("linetype", "").upper() in {"BYLAYER", "BYBLOCK", "CONTINUOUS"}:
        common["linetype"] = a["linetype"]
    if tuple(a.get("extrusion", (0, 0, 1))) != (0, 0, 1):
        raise ValueError("暂不转换非标准法向的 DWG。")
    if kind == "LWPOLYLINE":
        pts = a["points"]
        widths = a.get("widths") or [[0., 0.]]*len(pts)
        bulges = a.get("bulges") or [0.]*len(pts)
        if len(pts) != len(widths) or len(pts) != len(bulges):
            raise ValueError("多段线顶点属性不完整。")
        common.update(elevation=a.get("elevation", 0), const_width=a.get("const_width") or 0.)
        return space.add_lwpolyline([(*p[:2], *w, b) for p, w, b in zip(pts, widths, bulges)],
                                    close=bool(a.get("closed")), dxfattribs=common)
    allowed = {
        "LINE": ("start", "end"), "CIRCLE": ("center", "radius"), "POINT": ("location",),
        "ARC": ("center", "radius", "start_angle", "end_angle"),
        "TEXT": ("text", "insert", "align_point", "height", "rotation", "width", "oblique",
                 "text_generation_flag", "halign", "valign"),
        "MTEXT": ("text", "insert", "char_height", "attachment_point", "text_direction",
                  "line_spacing_style", "line_spacing_factor"),
        "INSERT": ("name", "insert", "xscale", "yscale", "zscale", "rotation"),
    }
    if kind == "MTEXT" and a.get("rect_width"):
        common["width"] = a["rect_width"]
    if kind in {"TEXT", "MTEXT"}:
        common["style"] = "QA_TEXT"
    common.update({k: a[k] for k in allowed[kind] if a.get(k) is not None})
    return space.new_entity(kind, dxfattribs=common)


def _exchange(snapshot):
    # Build model space and referenced static blocks explicitly. A flat conversion
    # would duplicate block contents and set $INSUNITS to the library default.
    doc = ezdxf.new("R2010", units=snapshot["units"])
    doc.styles.new("QA_TEXT", dxfattribs={"font": "msyh.ttc"})
    for name, props in snapshot["layers"].items():
        layer = doc.layers.get(name) if name in doc.layers else doc.layers.new(name)
        layer.color = props.get("color_index", 7)
        if props.get("locked"):
            layer.lock()
        if props.get("off"):
            layer.off()
        if props.get("frozen"):
            layer.freeze()
    for name, block in snapshot["blocks"].items():
        doc.blocks.new(name, base_point=block["base"])
    for name, block in snapshot["blocks"].items():
        for row in block["entities"]:
            _make(doc.blocks.get(name), row)
    by_handle = {}
    for row in snapshot["entities"]:
        by_handle[row["handle"]] = _make(doc.modelspace(), row)
    return doc, by_handle


def _check_drawing(doc):
    # Bound all subsequent model and preview operations, including expansion.
    if len(doc.entitydb) > 16000 or len(doc.modelspace()) > 5000:
        raise ValueError("图纸实体过多，需在本地 CAD 中处理。")
    for block in doc.blocks:
        if block.block.is_xref or block.block.is_xref_overlay:
            raise ValueError("请先在原 CAD 中绑定外部引用。")
        for e in block:
            if not _HANDLE.fullmatch(e.dxf.handle):
                raise ValueError("图纸句柄不合法。")
            if any(isinstance(value, float) and not math.isfinite(value) for _, value in _keys(e)):
                raise ValueError("图元中含非有限数值。")
    visits = 0
    points = 0

    def visit(space, chain):
        nonlocal visits, points
        for e in space:
            visits += 1
            if visits > 10000 or len(chain) > 12:
                raise ValueError("图块嵌套或展开数量超出限制。")
            kind = e.dxftype()
            if kind == "INSERT":
                name = e.dxf.name
                block = doc.blocks.get(name)
                if block is None or name in chain or e.mcount > 1:
                    raise ValueError("缺少图块、存在循环引用或为阵列，不能自动改写。")
                visit(block, chain+(name,))
            elif kind == "LWPOLYLINE":
                points += len(e)
                if points > 60000:
                    raise ValueError("多段线展开后顶点过多。")
            elif kind not in _MOVABLE | {"ATTDEF", "ATTRIB", "SOLID", "TRACE", "ELLIPSE"}:
                raise ValueError("图纸含暂不支持的实体，请用原 CAD 核对后另存平面副本。")
    visit(doc.modelspace(), ())


def _load(raw):
    if not isinstance(raw, bytes) or len(raw) > _LIMIT or not raw:
        raise ValueError("请提供不超过 32 MiB 的 CAD 原件。")
    if raw.startswith(b"AC"):
        if not re.match(rb"AC10[0-9]{2}", raw):
            raise ValueError("不支持的 DWG 标识。")
        snapshot, _ = _native(raw)
        if not snapshot["editable"]:
            return None, {}, snapshot
        try:
            doc, rows = _exchange(snapshot)
        except Exception as exc:
            raise ValueError("DWG 图层或图元无法转换，请用原 CAD 核对。") from exc
    else:
        try:
            doc = cad_exchange._parse(raw)
        except Exception as exc:
            raise ValueError("请提供不超过 2 MiB 的 R2007 及以上 UTF-8 文本 DXF。") from exc
        rows = {e.dxf.handle: e for e in doc.modelspace()}
        snapshot = None
        if len(rows) != len(doc.modelspace()):
            raise ValueError("模型空间句柄不唯一。")
    _check_drawing(doc)
    return doc, rows, snapshot


def _write(doc):
    stream = io.StringIO()
    doc.write(stream)
    out = doc.encode(stream.getvalue())
    if len(out) > cad_exchange.MAX_DXF_BYTES:
        raise ValueError("DXF 副本超过 2 MiB，无法在线核对。")
    return out


def _stable_exchange(doc, source):
    """Normalize exporter-generated metadata on the DWG topology copy.

    Do not set ezdxf process-wide test options or rewrite any user DXF metadata.
    """
    # ezdxf collects types in a set. Register declarations once, before
    # export, so varying Python hash seeds do not reorder the CLASS section.
    doc.classes.add_required_classes(doc.dxfversion)
    definitions = doc.classes.classes
    for key in sorted(definitions):
        definitions.move_to_end(key)
    lines = _write(doc).split(b"\n")
    for i in range(0, len(lines)-3, 2):
        tag, name = lines[i].strip(), lines[i+1]
        if tag == b"9" and name in {b"$TDCREATE", b"$TDUPDATE", b"$TDUCREATE", b"$TDUUPDATE"}:
            lines[i+3] = b"0.0"
        elif tag == b"9" and name in {b"$VERSIONGUID", b"$FINGERPRINTGUID"}:
            uid = UUID(bytes=sha256(name + source).digest()[:16])
            lines[i+3] = ("{" + str(uid).upper() + "}").encode("ascii")
        elif tag == b"1" and i >= 2 and lines[i-1] == b"0" and lines[i-2].strip() == b"280":
            if name.startswith((ezdxf.__version__ + " @ ").encode("ascii")):
                lines[i+1] = ezdxf.__version__.encode("ascii")
    out = b"\n".join(lines)
    checked = cad_exchange._parse(out)
    if checked.units != doc.units or _scope(checked) != _scope(doc):
        raise ValueError("模型空间交换文件回读不一致。")
    return out


def to_dxf(raw):
    """Use only complete, structurally supported model-space data for topology."""
    try:
        doc, _, snapshot = _load(raw)
        if doc is None:
            raise ValueError(snapshot["warnings"][-1])
        return _stable_exchange(doc, raw) if snapshot else raw
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("CAD 图元结构不完整，未生成 DXF 副本。") from exc



def _xy(p):
    x, y = float(p[0]), float(p[1])
    if not (abs(x) <= 1e9 and abs(y) <= 1e9):
        raise ValueError("实体坐标非有限值或过大。")
    return [x, y]


def _describe(doc, handle, e):
    kind, at = e.dxftype(), e.dxf
    layer = doc.layers.get(at.layer) if at.layer in doc.layers else None
    unlocked = (layer is not None and not (layer.is_locked() or layer.is_off() or layer.is_frozen())
                and not at.get("invisible", 0) and not e.has_reactors()
                and tuple(getattr(at, "extrusion", (0., 0., 1.))) == (0., 0., 1.))
    actions = ["move"] if unlocked and kind in _MOVABLE else []
    item = dict(handle=handle, dxf_handle=at.handle, type=kind, layer=at.layer,
                label=f"{kind} · {handle}", actions=actions, points=[])
    if kind == "LINE":
        item["points"] = [_xy(at.start), _xy(at.end)]
    elif kind == "LWPOLYLINE":
        item.update(points=[_xy(p) for p in e.get_points("xy")], closed=e.closed)
        if e.has_arc:
            item["bulges"] = [b for b, in e.get_points("b")]
    elif kind in ("CIRCLE", "ARC"):
        center, radius = _xy(at.center), float(at.radius)
        if not 0 < radius <= 1e9:
            raise ValueError("非法实体半径。")
        if unlocked:
            actions.append("radius")
        item.update(radius=radius, center=center, label=f"{kind} · R {radius:g}", points=[center])
        if kind == "ARC":
            item.update(start_angle=at.start_angle, end_angle=at.end_angle)
    elif kind in {"TEXT", "MTEXT"}:
        content = e.plain_text()
        if unlocked and len(content) <= 240 and "\n" not in content and "%<" not in e.dxf.text:
            actions.append("text")
        item.update(label=content[:120], text=content[:1000], points=[_xy(at.insert)])
        if kind == "MTEXT":
            item.update(height=at.char_height, attachment=at.attachment_point, width=at.width,
                        rotation=e.get_rotation())
        else:
            item.update(height=at.height, align=at.halign, rotation=at.rotation)
            if at.halign and at.hasattr("align_point"):
                item["points"] = [_xy(at.align_point)]
    elif kind == "INSERT":
        item.update(label=at.name, points=[_xy(at.insert)])
        if e.attribs:
            actions.clear()
    elif kind == "POINT":
        item.update(points=[_xy(at.location)])
    return item


def _read_only(row, version):
    kind, a = row["type"], row["attrs"]
    item = dict(handle=row["handle"], type=kind, layer=a.get("layer", ""),
                label=str(a.get("text") or kind)[:120], actions=[], points=[])
    if version in {"AC1012", "AC1014"} or tuple(a.get("extrusion", (0,0,1))) != (0,0,1):
        return item
    if kind == "LINE":
        item["points"] = [_xy(a["start"]), _xy(a["end"])]
    elif kind == "LWPOLYLINE":
        item.update(points=[_xy(p) for p in a["points"]], closed=bool(a.get("closed")))
        if any(a.get("bulges") or []):
            item["bulges"] = a["bulges"]
    elif kind in {"TEXT", "MTEXT"}:
        anchor = a.get("align_point") if a.get("halign") else None
        item.update(text=str(a.get("text") or "")[:1000], points=[_xy(anchor or a["insert"])],
                    rotation=a.get("rotation", 0))
        if kind == "MTEXT":
            item.update(height=a.get("char_height"), attachment=a.get("attachment_point"),
                        width=a.get("rect_width"))
        else:
            item.update(height=a.get("height"), align=a.get("halign", 0))
    elif kind in {"CIRCLE", "ARC"}:
        center = _xy(a["center"])
        item.update(radius=a["radius"], center=center, points=[center])
        if kind == "ARC":
            item.update(start_angle=a["start_angle"], end_angle=a["end_angle"])
    elif kind == "POINT":
        item.update(points=[_xy(a["location"])])
    return item


def _bounds(entities):
    coords = []
    for item in entities:
        coords.extend(item["points"])
        if "radius" in item:
            x, y = item["center"]
            r = item["radius"]
            coords.extend([[x-r, y-r], [x+r, y+r]])
    if not coords:
        return []
    xs, ys = zip(*coords)
    return [min(xs), min(ys), max(xs), max(ys)]


def _catalog(raw, doc, rows, snapshot):
    if snapshot:
        fmt, version, engine, units = "dwg", snapshot["version"], _DWG_ENGINE, snapshot["units"]
        warnings = list(snapshot["warnings"])
        if doc:
            warnings.append("DXF 采用独立交换句柄和通用字体，仅供平面几何及文字核对。")
    else:
        fmt, version, engine, units = "dxf", doc.dxfversion, "ezdxf " + ezdxf.__version__, doc.units
        warnings = ["坐标和半径采用图纸单位，不能据此推断脉宽或工艺尺寸。"]
    if not units:
        warnings.append("原图未声明长度单位。请按图纸坐标输入。")
    if doc:
        entities = [_describe(doc, h, e) for h, e in rows.items()]
    else:
        entities = [_read_only(r, version) for r in snapshot["entities"]]
    count = sum(bool(i["actions"]) for i in entities)
    return dict(format=fmt, version=version, units=DXF_UNITS.get(units, "unknown"), engine=engine,
                sha256=sha256(raw).hexdigest(), entity_count=len(entities), editable_count=count,
                entities=entities, editable=bool(count), warnings=warnings, bounds=_bounds(entities))


def inspect(raw):
    try:
        return _catalog(raw, *_load(raw))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("此文件无法生成可核对的实体清单。") from exc


def _keys(entity):
    # Omit default-valued optional tags, matching the actual DXF writer.
    collector = TagCollector(dxfversion=entity.doc.dxfversion, optional=False)
    entity.export_dxf(collector)
    return tuple(collector.tags)


def _scope(doc):
    return {(block.name, e.dxf.handle): _keys(e) for block in doc.blocks for e in block}


def _validate(before, action, dx, dy, text, radius):
    if action not in before["actions"]:
        raise ValueError("图元或图层只读，或不支持此次修改。")
    params = {k: v for k, v in dict(dx=dx, dy=dy, text=text, radius=radius).items() if v is not None}
    if set(params) != {"move": {"dx", "dy"}, "text": {"text"}, "radius": {"radius"}}[action]:
        raise ValueError("请仅提交本次操作所需参数。")
    if action == "text":
        if not (isinstance(text, str) and 0 < len(text) <= 240 and text.strip() and text.isprintable()):
            raise ValueError("请输入 1 至 240 字的单行纯文本。")
        if re.search(r"[\\{}]|%%|%<|>%|\^", text):
            raise ValueError("不支持 CAD 格式、字段或控制序列。")
        if text == before["text"]:
            raise ValueError("文字未变化。")
    else:
        if any(type(v) not in (int, float) or not abs(v) <= 1e8 for v in params.values()):
            raise ValueError("数值超出允许范围。")
        if action == "move" and max(abs(dx), abs(dy)) < 1e-8:
            raise ValueError("位移过小。")
        if action == "radius" and (radius <= 1e-8 or abs(before["radius"]-radius) < 1e-8):
            raise ValueError("半径须为正且不同于原值。")
    return params


def _apply(doc, handle, e, action, params):
    before = _scope(doc)
    if action == "text":
        if e.dxftype() == "MTEXT":
            e.text = params["text"]
        else:
            e.dxf.text = params["text"]
    elif action == "move":
        e.translate(params["dx"], params["dy"], 0.)
    else:
        e.dxf.radius = params["radius"]
    after = _describe(doc, handle, e)
    expected = _scope(doc)
    changed = [key for key in before if before[key] != expected[key]]
    if len(changed) != 1 or changed[0][1] != e.dxf.handle:
        raise ValueError("未能精确限制到目标实体。")
    raw = _write(doc)
    checked = cad_exchange._parse(raw)
    if checked.units != doc.units or _scope(checked) != expected:
        raise ValueError("DXF 回读的图层、单位或图元与预期不一致。")
    if _describe(checked, handle, checked.entitydb[e.dxf.handle]) != after:
        raise ValueError("目标图元回读不一致。")
    return after, raw


def edit(raw, handle, action, *, dx=None, dy=None, text=None, radius=None):
    """Apply one validated operation and return the candidate and a JSON-safe receipt."""
    if not isinstance(handle, str) or not _HANDLE.fullmatch(handle.upper()):
        raise ValueError("请输入十六进制图元句柄。")
    handle = handle.upper()
    try:
        doc, rows, snapshot = _load(raw)
        catalog = _catalog(raw, doc, rows, snapshot)
        if not doc or handle not in rows:
            raise ValueError("图纸只读或原件中没有这个句柄。")
        entity = rows[handle]
        before = _describe(doc, handle, entity)
        params = _validate(before, action, dx, dy, text, radius)
        after, dxf = _apply(doc, handle, entity, action, params)
        warnings = catalog["warnings"]
        count = len(rows)-1
        checks = [f"DXF 逐句柄回读，除目标外另 {count} 个模型图元未变，图块定义与图纸空间图元已核对。"]
        dwg = None
        if action == "text" and before["type"] == "MTEXT":
            warnings.append("目标 MTEXT 改为单行纯文本，原来的局部字体和格式控制可能变化。")
        if snapshot:
            updated, dwg = _native(raw, dict(handle=handle, action=action, values=params))
            if dwg:
                peer, items = _exchange(updated)
                if _scope(peer) != _scope(doc):
                    raise ValueError("原生工作副本与 DXF 改动不一致。")
                checks.append(f"DWG {updated['verified_dwg']} 已回读，模型空间的句柄、图元属性与图块定义一致。")
            warnings.extend(msg for msg in updated["warnings"] if msg not in warnings)
        report = dict(before=before, after=after, source_sha256=catalog["sha256"],
                      source_format=catalog["format"], action=action, values=params,
                      units=catalog["units"], engine=catalog["engine"], unchanged_count=count,
                      dxf_sha256=sha256(dxf).hexdigest(),
                      dwg_sha256=sha256(dwg).hexdigest() if dwg else None,
                      warnings=warnings, checks=checks)
        return dict(dxf=dxf, dwg=dwg, report=report)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法核对本次图元修改，已保留原件。") from exc
