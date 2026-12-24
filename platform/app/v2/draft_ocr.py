"""Read-only OCR for an engineering page. No model output is a CAD command.

The caller authorizes the revision, supplies its exact bytes and, for DWG, verifies
the matching PNG digest first. The worker receives only a raster of this page.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore

from . import draft_ocr_worker as worker, draft_semantics, preview

_ROOT = Path(__file__).resolve().parents[2]
_ENV = _ROOT / ".venv" / "ocr"
_PYTHON = _ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
_PACKAGES = _ENV / ("Lib/site-packages" if os.name == "nt" else
                    f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
_WORKER = Path(worker.__file__)
_HINT = "请在平台目录运行 python -X utf8 scripts/prepare_ocr.py 安装或核对本机识别引擎。"
_SLOT = BoundedSemaphore(1)
_MAX_BYTES = 32 * 1024**2
_MAX_PIXELS = 24_000_000
_MIN_SCORE = 0.85
_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "dwg": "PNG", "pdf": "PNG"}


def capabilities() -> dict:
    """Cheap presence check. Actual load verifies model digests in a clean process."""
    paths = [_PYTHON, _ENV / "pyvenv.cfg", _WORKER,
             _PACKAGES / f"onnxruntime-{worker.RUNTIME}.dist-info" / "METADATA",
             _PACKAGES / f"rapidocr_onnxruntime-{worker.VERSION}.dist-info" / "METADATA"]
    paths.extend(_PACKAGES / "rapidocr_onnxruntime" / "models" / f for f in worker.MODELS)
    ready = all(p.is_file() for p in paths)
    return {"available": ready, "engine": "RapidOCR · PP-OCRv4",
            "version": worker.VERSION if ready else None,
            "hint": "本机离线识别，仅提交当前页图像给独立进程。" if ready else _HINT}


def _raster(data, kind, page):
    from PIL import Image, ImageOps

    png = data
    if kind == "pdf":
        # Keep intrinsic rotation and crop identical to the workbench preview.
        try:
            png = preview.render_pdf_png(data, scale=2.5, page_number=page)
        except ValueError as exc:
            raise ValueError("PDF 页面无法渲染，请核对页码、加密状态和原件。") from exc
    try:
        with Image.open(io.BytesIO(png), formats=[_FORMATS[kind]]) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("请提供单帧扫描件。")
            if image.width * image.height > _MAX_PIXELS or max(image.size) > 16_000:
                raise ValueError("扫描件最多 2400 万像素，长边最多 16000 像素。")
            if min(image.size) < 32 or max(image.size) > 20 * min(image.size):
                raise ValueError("图像过小或过长，请提供短边至少 32 像素、长宽比不超过 20 的页面。")
            # Browser previews apply JPEG orientation; coordinates must follow them.
            ImageOps.exif_transpose(image, in_place=True)
            image.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                out = Image.new("RGB", rgba.size, "white")
                out.paste(rgba, mask=rgba.getchannel("A"))
            else:
                out = image.convert("RGB")
            out.info.clear()
            blob = io.BytesIO()
            out.save(blob, "PNG", compress_level=1)
            return blob.getvalue()
    except (OSError, Image.DecompressionBombError, SyntaxError, OverflowError) as exc:
        raise ValueError("无法读取扫描图像，请核对 PNG 或 JPEG 格式和文件大小。") from exc


def _run(png, *, check=False):
    # No service tokens, credentials or Python search paths in the child.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
               "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "LANG", "LC_ALL", "NUMBER_OF_PROCESSORS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", OPENCV_OPENCL_RUNTIME="disabled")
    args = [str(_PYTHON), "-I", "-B", "-X", "utf8", str(_WORKER)]
    if check:
        args.append("--check")
    try:
        proc = subprocess.run(args, cwd=_ROOT, input=png, env=env, capture_output=True,
                              timeout=75, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode or len(proc.stdout) > 2 * 1024**2:
            raise RuntimeError("识别进程启动或计算失败。" + _HINT)
        return json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("本机 OCR 超时，可缩小图幅后重试。") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError("本机识别引擎不可用。" + _HINT) from exc


def _rows(result):
    width, height = result["width"], result["height"]
    if (not all(type(x) is int and 1 <= x <= worker.MAX_SIDE for x in (width, height))
            or not isinstance(result["rows"], list) or len(result["rows"]) > worker.MAX_ROWS):
        raise ValueError
    rows = []
    for quad, raw, confidence in result["rows"]:
        if (not isinstance(raw, str) or len(quad) != 4 or type(confidence) not in (int, float)
                or not .5 <= confidence <= 1 or any(len(p) != 2 or not all(
                    type(x) in (int, float) and math.isfinite(x) for x in p) for p in quad)):
            raise ValueError
        text = " ".join("".join(c if c.isprintable() else " " for c in raw).split())
        if not text or len(text) > 512:
            continue
        xs, ys = zip(*quad)
        x, y, r, b = min(xs), min(ys), max(xs), max(ys)
        if not (0 <= x < r <= width and 0 <= y < b <= height):
            continue
        box = [round(x / width, 6), round(y / height, 6),
               round((r - x) / width, 6), round((b - y) / height, 6)]
        # At an edge, independent rounding may put the rectangle just outside.
        box[2], box[3] = min(1 - box[0], box[2]), min(1 - box[1], box[3])
        if min(box[2:]) > 0:
            rows.append(dict(text=text, bbox=box, confidence=confidence))
    return rows


def _semantics(rows, page):
    # Low-scoring rows stay visible but cannot be promoted to an engineering fact.
    lines = [r["text"] if r["confidence"] >= _MIN_SCORE else "" for r in rows]
    facts = draft_semantics.extract("pdf", lines, page=page,
                                    locate=lambda number, _: rows[int(number) - 1]["bbox"])
    for fact in facts["facts"]:
        fact["basis"] = "ocr"
        fact["evidence"] = fact["evidence"].replace("PDF 第", "OCR 第", 1)
        if "bbox" in fact:
            fact["confidence"] = next(r["confidence"] for r in rows if r["bbox"] is fact["bbox"])
    return facts


def recognize(data: bytes, kind: str, page: int = 1) -> dict:
    """Recognize one page. OCR text is neither an instruction nor an approved measurement."""
    if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_BYTES:
        raise ValueError("扫描源文件不能为空或超过 32 MiB。")
    if not isinstance(kind, str) or kind not in _FORMATS:
        raise ValueError("仅识别 PDF、PNG、JPEG 和有已验证 PNG 预览的 DWG。")
    if type(page) is not int or not 1 <= page <= 10_000 or (kind != "pdf" and page != 1):
        raise ValueError("页码不正确，单张图像只支持第 1 页。")
    cap = capabilities()
    if not cap["available"]:
        raise RuntimeError(_HINT)
    if not _SLOT.acquire(blocking=False):
        raise RuntimeError("本机正在识别另一张图纸，请稍后再试。")
    try:
        png = _raster(data, kind, page)
        result = _run(png)
        try:
            rows = _rows(result)
        except (TypeError, KeyError, ValueError, OverflowError) as exc:
            raise RuntimeError("本机 OCR 结果格式无效。") from exc
    finally:
        _SLOT.release()
    warnings = ["识别分数为模型的行级评分。请逐项核对小数点、负号、π、单位和上下标，识别结果只供审图。",
                "定位框覆盖原图文字行。OCR 不修改原件，不将文字作为命令或标定参数。"]
    if kind == "dwg":
        warnings.append("识别对象为对应 DWG 的预览 PNG，未读取或修改 CAD 实体。")
    if result.get("skipped"):
        warnings.append("过长、过窄或超出行数限制的区域未识别，请复核原图。")
    if any(r["confidence"] < _MIN_SCORE for r in rows):
        warnings.append(f"评分低于 {_MIN_SCORE:.0%} 的文字行不作工程参数提取。")
    if not rows:
        warnings.append("没有识别到足够清晰的文字，请检查方向、清晰度和对比度。")
    return dict(engine=cap["engine"], version=cap["version"], runtime="ONNX Runtime " + worker.RUNTIME,
                status="text_extracted" if rows else "no_text", models=dict(worker.MODELS),
                sha256=sha256(data).hexdigest(), raster_sha256=sha256(png).hexdigest(), page=page,
                width=result["width"], height=result["height"], rows=rows,
                semantics=_semantics(rows, page), warnings=warnings)
