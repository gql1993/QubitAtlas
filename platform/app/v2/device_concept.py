"""Read-only proposed geometry. It is deliberately outside the delivery and solver tables."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .drawing_sheets import DIGESTS

DIRECTORY = "SQ01-CAD-A01"
TOP = "SQ01_DRAFT_A01_NOT_MASK"
FILES = {
    "pdf": ("SQ01-A01-REVIEW.pdf", "application/pdf"),
    "dxf": ("SQ01-A01-PLAN.dxf", "application/dxf"),
    "dwg": ("SQ01-A01-PLAN.dwg", "application/acad"),
    "gds": ("SQ01-A01-CONCEPT.gds", "application/octet-stream"),
    "zip": ("SQ01-A01-CAD.zip", "application/zip"),
    "manifest": ("SQ01-A01.json", "application/json"),
}


def _verified(folder, name, expected):
    path = folder / name
    if path.is_symlink() or not 0 < path.stat().st_size <= 32 * 1024**2:
        raise ValueError("草案文件无效")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("草案文件与生成记录不一致")
    return content


def _index(store):
    folder = Path(store.root).parent / "reference" / DIRECTORY
    entries = json.loads((folder / "checksums.json").read_bytes())
    if not isinstance(entries, dict):
        raise ValueError("缺少有效的补绘校验记录")
    return folder, entries


def read_download(store, key):
    if key not in FILES:
        raise FileNotFoundError(key)
    folder, entries = _index(store)
    name, media_type = FILES[key]
    if name not in entries:
        raise FileNotFoundError(name)
    return name, media_type, _verified(folder, name, entries.get(name))


def _model(folder, entries):
    name = FILES["manifest"][0]
    model = json.loads(_verified(folder, name, entries.get(name)))
    if (model["status"] != "concept" or model["topcell"] != TOP or model["revision"] != "A01"
            or model["unit"] != "µm" or len(model["groups"]) != 10):
        raise ValueError("未知补绘版本")
    return model


def referenced_pages(store, index):
    """Enable return links only on the original pages used to draft A01."""
    if index.get("project_id") != "PRJ-SQ01" or not index.get("book"):
        return []
    try:
        source = _model(*_index(store))["sources"]["pdf"]
        if index["book"]["sha256"] == source["sha256"] == DIGESTS["SQ01-MEAS-PDF"]:
            return [s["page"] for s in index["sheets"] if str(s["page"]) in source["pages"]]
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return []


def concept(store, ctx):
    if ctx.get("project_id") != "PRJ-SQ01":
        return None
    try:
        folder, entries = _index(store)
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        ctx["warnings"].append("补绘文件校验记录损坏，已停用预览。")
        return None
    try:
        model = _model(folder, entries)
        files = []
        warnings = []
        for key, (filename, _) in FILES.items():
            if key == "dwg" and filename not in entries:
                continue
            try:
                _verified(folder, filename, entries.get(filename))
            except (ValueError, OSError):
                warnings.append(f"{filename} 缺失或摘要不符，下载已停用。")
                continue
            files.append(dict(key=key, filename=filename, sha256=entries[filename]))
        book = ctx.get("book") or {}
        if book.get("sha256") != model["sources"]["pdf"]["sha256"] or book.get("sha256") != DIGESTS["SQ01-MEAS-PDF"]:
            warnings.append("当前图册与 A01 引用的原理图无法匹配，请按历史草案复核。")
        reqs = {r["id"]: r for obj in ctx["objects"] for r in obj["requirements"]}
        for rid, value in model["target_ranges"].items():
            req = reqs.get(rid)
            if not req or [req["min"], req["max"], req["unit"]] != value:
                warnings.append(f"{rid} 与补绘依据不匹配，请核对尺寸来源。")
        return {**model, "files": files, "warnings": warnings}
    except (KeyError, TypeError, ValueError, OSError):
        ctx["warnings"].append("A01 补绘清单缺失或不匹配，已停用预览。")
        return None
