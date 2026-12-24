"""Local, resource-bounded DWG model reader/writer. Invoked with -I in a fresh directory.

Only a private copy named source.dwg is opened. There is no external command,
path, embedded object or code from an input drawing that this module executes.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys


def _limits():
    if sys.platform == "win32":
        import ctypes as c
        from ctypes import wintypes as w

        class Basic(c.Structure):
            _fields_ = [
                ("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                ("min_ws", c.c_size_t), ("max_ws", c.c_size_t), ("active", w.DWORD),
                ("affinity", c.c_size_t), ("priority", w.DWORD), ("schedule", w.DWORD),
            ]

        class Limits(c.Structure):
            _fields_ = [
                ("basic", Basic), ("io_counts", c.c_uint64 * 6),
                ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
                ("peak_process", c.c_size_t), ("peak_job", c.c_size_t),
            ]

        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = w.HANDLE
        kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
        kernel.GetCurrentProcess.restype = w.HANDLE
        kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        job = kernel.CreateJobObjectW(None, None)
        limits = Limits()
        limits.basic.flags = 0x100 | 0x8  # PROCESS_MEMORY | ACTIVE_PROCESS
        limits.basic.active = 1
        limits.process_memory = 512 * 1024**2
        if not (job and kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits))
                and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
            raise ValueError("无法限制 DWG 工作进程的资源。")
    elif sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2,) * 2)
        resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024**2,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (16, 16))


_KINDS = {"LINE", "LWPOLYLINE", "TEXT", "MTEXT", "ARC", "CIRCLE", "INSERT", "POINT"}


def _groups(space):
    rows = []
    for e in space:
        if e.dxftype not in _KINDS or (e.dxftype == "INSERT" and space.attribs(e)):
            raise ValueError("图块内含暂不支持的实体或附属属性。")
        rows.append(dict(handle=f"{e.handle:X}", type=e.dxftype, attrs=e.dxf))
    return rows


def _snapshot(drawing):
    # Handles, placement, colours, lineweights, text formatting, geometry, layers
    # and referenced block definitions are compared, not just entity counts.
    return dict(entities=_groups(drawing.modelspace()), layers=drawing.layers,
                blocks={name: dict(base=drawing.blocks[name].base_point, entities=_groups(drawing.blocks[name]))
                        for name in drawing.blocks}, units=drawing.header.get("insunits", 0))


def _equivalent(a, b):
    if isinstance(a, (float, int)) and isinstance(b, (float, int)):
        return abs(a-b) < 1e-9
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equivalent(u, v) for u, v in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equivalent(a[k], b[k]) for k in a)
    return a == b


def _replace(space, params):
    record = space.get(int(params["handle"], 16))
    a = record.dxf
    change = params["values"]
    if params["action"] == "move":
        dx, dy = change["dx"], change["dy"]

        def shift(p):
            return (p[0]+dx, p[1]+dy, *p[2:])

        change = {k: shift(a[k]) for k in ("start", "end", "center", "align_point", "insert", "location")
                  if a.get(k) is not None}
        if record.dxftype == "LWPOLYLINE":
            change["points"] = [shift(p) for p in a["points"]]
        if not change:
            raise ValueError("不能移动该图元")
    space.update(record, **change)


def _run(ezdwg):
    command = json.loads(Path("request.json").read_bytes())
    doc = ezdwg.read("source.dwg")
    rows = []
    for e in doc.modelspace().iter_entities():
        if len(rows) >= 5000:
            raise ValueError("模型空间超过 5000 个实体，需离线核对。")
        attrs = e.dxf.copy()
        if attrs.get("layer_handle") is not None:
            layer = doc.layers.by_handle(attrs["layer_handle"])
            if layer:
                attrs["layer"] = layer.name
        rows.append(dict(handle=f"{e.handle:X}", type=e.dxftype, attrs=attrs))
    warnings = ["DWG 工作副本仅含可核对的模型空间，表格、字体与文档元数据需在原 CAD 中复核。"]
    result = dict(entities=rows, editable=False, version=doc.version, warnings=warnings,
                  units=doc.insunits or 0)
    unsupported = {e["type"] for e in rows} - _KINDS
    if unsupported or doc.version in {"AC1012", "AC1014"}:
        errors = "、".join(sorted(unsupported)[:12]) or "旧版块坐标可能错位"
        if "OLE2FRAME" in unsupported:
            warnings.append("检测到嵌入对象，未激活或导出。")
        if doc.version in {"AC1012", "AC1014"}:
            warnings.append("旧版本图块坐标未核准，不提供简图。")
        else:
            warnings.append("只读简图仅定位已解码的基础实体，不含嵌入对象、填充和复杂曲线。")
        warnings.append("仅供查看。无法保真转写的图元或版本：" + errors)
        return result
    if not rows or len({e["handle"] for e in rows}) != len(rows):
        raise ValueError("模型空间为空或原生句柄重复")
    if next(iter(doc.paperspace().iter_entities()), None) is not None:
        warnings.append("含图纸空间，无法完整转写，当前只读。")
        return result
    version = "AC1015" if doc.version == "AC1015" else "AC1032"
    native = doc.edit(version=version, strict=False)
    diagnostics = Counter(entry.attribute for entry in native.diagnostics)
    if set(diagnostics) - {"style.xdata", "xdata"}:
        warnings.append("原图存在无法保留的属性，已禁止转换：" + "、".join(sorted(diagnostics)[:10]))
        return result
    if diagnostics:
        warnings.append(f"副本不含 {diagnostics['style.xdata']} 处字体样式扩展、"
                        f"{diagnostics['xdata']} 处实体 XDATA。请使用原图核对扩展数据。")
    try:
        before = _snapshot(native)
    except ValueError:
        warnings.append("图块中含未支持属性或图元，当前只读。")
        return result
    if ({e["handle"]: e["type"] for e in rows} != {e["handle"]: e["type"] for e in before["entities"]}
            or len(rows) != len(before["entities"])):
        raise ValueError("DWG 转写前后图元不匹配，已停止。")
    if command:
        _replace(native.modelspace(), command)
        expected = _snapshot(native)
        try:
            write = native.save("candidate.dwg", strict=not bool(diagnostics))
            if write.skipped_by_type or any(d.attribute not in diagnostics for d in write.diagnostics):
                raise ValueError
            fresh = ezdwg.read("candidate.dwg")
            if fresh.version != version:
                raise ValueError
            checked = fresh.edit(version=version, strict=False)
            if checked.diagnostics or not _equivalent(_snapshot(checked), expected):
                raise ValueError
        except (ValueError, TypeError, OSError, RuntimeError, OverflowError, UnicodeError):
            warnings.append("原生 DWG 重读未能逐项匹配。本次仅提供已核对的 DXF 副本。")
        else:
            result["verified_dwg"] = version
        before = expected
    return dict(**before, warnings=warnings, version=doc.version, editable=True,
                verified_dwg=result.get("verified_dwg"))


def main():
    _limits()
    vendored = Path(__file__).resolve().parents[2] / ".venv" / "dwg"
    if vendored.is_dir():
        sys.path.insert(0, str(vendored))
    from importlib.metadata import version
    if version("ezdwg") != "0.24.0":
        raise ValueError("version")
    import ezdwg
    result = _run(ezdwg)
    # Only specific, harmless fields of unsupported rows ever leave the worker.
    if not result["editable"]:
        for r in result["entities"]:
            r["attrs"] = {k: v for k, v in r["attrs"].items()
                          if k in {"text", "insert", "start", "end", "center", "radius", "points",
                                   "layer", "location", "closed", "name", "height", "char_height",
                                   "attachment_point", "rect_width", "rotation", "halign", "align_point",
                                   "bulges", "start_angle", "end_angle", "extrusion"}}
    data = json.dumps(result, allow_nan=False, ensure_ascii=False).encode("utf-8")
    if len(data) > 8 * 1024**2:
        raise ValueError("too large")
    Path("model.json").write_bytes(data)


if __name__ == "__main__":
    main()
