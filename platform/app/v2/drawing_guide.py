"""V0.1 drawing reference and separate per-object prechecks.

The catalog contains original export names for downloads. Disk paths are made
from catalog IDs only. The B.2 reference drawing set is deliberately excluded.
"""
from __future__ import annotations

import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response

from . import drawing_checks
from .auth import get_actor

router = APIRouter(tags=["Drawing guide"], dependencies=[Depends(get_actor)])
GUIDE = "/v1/drawing-guide"
VERSION = "V0.1"
CHECK_FIELDS = {"id": "检查ID", "use": "用途", "category": "类别", "item": "检查内容"}

ROOT = Path(__file__).resolve().parents[2] / "data/reference/drawing-guide"
# Pin the allowlist in application code, independent of the deployed data directory.
CATALOG_SHA256 = "1c93571d2510b8fe186d5a6c3e2a001321604beca525e284289dee45d0f863f1"
MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".dxf": "image/vnd.dxf",
         ".md": "text/markdown", ".csv": "text/csv"}
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
           "X-Frame-Options": "SAMEORIGIN", "Cross-Origin-Resource-Policy": "same-origin"}
NOTICE = ("V0.1 项目评审稿，供内部试用，尚未签发。示例不可作为实测或投产依据。"
          "QSC.26 B.2 仅含参考图册索引和核对建议，不含原始图册。"
          "图册视图层级与工程对象层级分别记录，不自动映射到当前项目。")


def _read(name: str, expected: str) -> bytes:
    """Check bytes on each use, including previews. Never read a path from a request."""
    path = ROOT / name
    try:
        if path.resolve(strict=True) == path and path.is_file() and path.stat().st_size <= 2_000_000:
            data = path.read_bytes()
            if sha256(data).hexdigest() == expected:
                return data
    except (OSError, RuntimeError):
        pass
    raise HTTPException(503, "参考文件缺失或校验失败，请恢复对应版本的资料包")


def _catalog():
    # Source distributions intentionally omit the private reference directory.
    # Treat a missing installation differently from a modified, untrusted catalog.
    if not (ROOT / "catalog.json").is_file():
        return {}
    return json.loads(_read("catalog.json", CATALOG_SHA256))


def _file(catalog, key):
    item = catalog.get(key)
    if not item:
        raise HTTPException(404, "未收录此参考资料")
    ext = Path(item["filename"]).suffix
    return _read(key + ext, item["sha256"]), ext


def _preview(catalog, key, data, ext):
    if ext == ".dxf":
        # Renderings were exported with the DXFs. No CAD plug-in or external file is run.
        if key == "q1-dxf":
            return _file(catalog, "q1-png")[0], "image/png"
        return _read(key + ".png", catalog[key]["preview_sha256"]), "image/png"
    return data, "text/plain" if ext in (".csv", ".md") else MEDIA[ext]


def _rows(raw, fields):
    if not raw:
        return []
    records = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    return [{key: int(row[col]) if key == "page" else row[col] for key, col in fields.items()}
            for row in records]


def _checklist():
    catalog = _catalog()
    if "form-08" not in catalog:
        raise HTTPException(503, "出图预审表单 08 尚未部署，已有记录可只读查阅")
    data, _ = _file(catalog, "form-08")
    return VERSION, catalog["form-08"]["sha256"], _rows(data, CHECK_FIELDS)


@router.get(GUIDE)
def guide(response: Response):
    response.headers.update(HEADERS)
    catalog = _catalog()
    files, warnings, tables = [], [], {}
    if not catalog:
        warnings.append("此部署尚未配置 V0.1 图纸参考库。请由项目管理员按权限部署资料包。")
    for key, item in catalog.items():
        base = f"{GUIDE}/files/{key}"
        entry = {"id": key, **item, "available": False, "media_type": MEDIA[Path(item["filename"]).suffix],
                 "download_url": None, "preview_url": None, "preview_media_type": None}
        files.append(entry)
        try:
            data, ext = _file(catalog, key)
            entry.update(available=True, download_url=base + "/download")
            if key in ("form-01", "form-02", "form-08"):
                tables[key] = data
            _, media = _preview(catalog, key, data, ext)
            entry.update(preview_url=base + "/preview", preview_media_type=media)
        except HTTPException as exc:
            part = "预览" if entry["available"] else "文件"
            warnings.append(f"{item['filename']} · {part}不可用。{exc.detail}")

    b2 = _rows(tables.get("form-01"), {
        "page": "PDF页码", "number": "图号", "title": "图题", "revision": "单张版次", "level": "视图层级",
        "models": "适用机型", "owner_hardware": "所属硬件（图面原文）", "related_hardware": "相关硬件（图面原文）",
        "association": "关联核对建议（含间接关联）", "review": "本页复核点",
        "evidence": "配套出图或验证证据建议", "owner": "建议责任专业", "status": "审查状态",
        "sheet": "图内张次", "baseline": "图册基线", "filename": "来源文件（参考设计）", "sha256": "来源文件SHA256",
    })
    source = {k: b2[0][k] for k in ("filename", "sha256")} if b2 else None
    for row in b2:
        del row["filename"], row["sha256"]
    return {
        "version": VERSION, "title": "超导量子计算机图纸与交付规范", "status": "draft",
        "notice": NOTICE, "reference_only": True, "reference_installed": bool(catalog),
        "auto_mapping": False, "warnings": warnings,
        "files": files, "b2": b2, "b2_source": source,
        "deliverables": _rows(tables.get("form-02"), {
            "level": "层级", "object": "典型对象", "stage": "拟用阶段", "item": "建议交付项",
            "review": "评审核对项", "owner": "建议责任专业", "page": "正文页",
        }),
        "checks": _rows(tables.get("form-08"), CHECK_FIELDS),
    }


@router.get(GUIDE + "/files/{key}/download")
def download(key: str):
    catalog = _catalog()
    data, ext = _file(catalog, key)
    original = quote(catalog[key]["filename"], safe="")
    disposition = f"""attachment; filename="{key}{ext}"; filename*=UTF-8''{original}"""
    return Response(data, media_type=MEDIA[ext], headers={**HEADERS, "Content-Disposition": disposition})


@router.get(GUIDE + "/files/{key}/preview")
def preview(key: str):
    catalog = _catalog()
    data, media = _preview(catalog, key, *_file(catalog, key))
    return Response(data, media_type=media, headers={**HEADERS, "Content-Disposition": "inline"})


drawing_checks.register(router, _checklist)
