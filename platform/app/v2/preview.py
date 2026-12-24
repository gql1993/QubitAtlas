"""Render DXF drawings to SVG for the visual workbench.

DWG remains a CAD-tool responsibility; this module only renders formats the
Python stack can read reliably. The output is a self-contained SVG with a white
drawing surface so it reads correctly in light and dark UI themes.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import tempfile
import threading
from pathlib import Path


# PDFium is not thread safe, even across different document handles.
_pdf_lock = threading.Lock()


def dwg_evidence(source: Path, directory: Path, sha: str) -> dict | None:
    """Read locally prepared evidence only. Never invoke a DWG parser on upload."""
    sidecar = directory / f"{sha}.dwg.json"
    if not sidecar.is_file() or not source.is_file():
        return None
    try:
        data = json.loads(sidecar.read_bytes())
        if (not isinstance(data, dict) or data.get("sha256") != sha
                or not isinstance(data.get("texts"), list)
                or hashlib.sha256(source.read_bytes()).hexdigest() != sha):
            return None
        preview = directory / f"{sha}.dwg.png"
        data["dwg_preview"] = bool(
            data.get("png_sha256") and preview.is_file()
            and hashlib.sha256(preview.read_bytes()).hexdigest() == data["png_sha256"]
        )
    except (OSError, ValueError):
        return None
    return {**data, "format": "dwg", "status": "text_extracted"}


def preview_placeholder_svg(message: str) -> bytes:
    """Return a readable placeholder when a DXF cannot be rendered."""

    text = html.escape(message[:180] or "该文件暂时无法生成预览")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="420" '
        'viewBox="0 0 900 420">'
        '<rect width="900" height="420" fill="#ffffff"/>'
        '<rect x="24" y="24" width="852" height="372" fill="none" '
        'stroke="#cbd8e8" stroke-dasharray="6 5"/>'
        '<text x="450" y="200" text-anchor="middle" '
        'font-family="Microsoft YaHei, sans-serif" font-size="20" '
        f'fill="#5a6a7d">{text}</text>'
        '<text x="450" y="236" text-anchor="middle" '
        'font-family="Microsoft YaHei, sans-serif" font-size="13" '
        'fill="#8a9bb0">可下载原件后使用 CAD 工具打开</text>'
        "</svg>"
    ).encode("utf-8")


def pdf_page_count(path: Path) -> int | None:
    """Malformed or locked documents must not disable the revision history."""
    import pypdfium2 as pdfium

    with _pdf_lock:
        try:
            with pdfium.PdfDocument(path) as document:
                return len(document)
        except (pdfium.PdfiumError, OSError, ValueError):
            return None


def render_pdf_png(data: bytes, scale: float = 2.0, *, page_number: int = 1) -> bytes:
    """Render a one-based PDF page and bound the raster size of large CAD plots."""

    import pypdfium2 as pdfium

    try:
        with _pdf_lock, pdfium.PdfDocument(data) as document:
            if not 1 <= page_number <= len(document):
                raise ValueError(f"PDF 页码应在 1 到 {len(document)} 之间")
            page = document[page_number - 1]
            try:
                size = max(page.get_size())
                bitmap = page.render(scale=min(scale, 4096 / max(1, size)))
                try:
                    image = bitmap.to_pil().copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception as exc:
        raise ValueError(f"PDF preview failed: {exc}") from exc


def render_dxf_svg(data: bytes) -> bytes:
    """Return a standalone SVG rendering of a DXF modelspace."""

    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout
    from ezdxf.addons.drawing.svg import SVGBackend

    handle = tempfile.NamedTemporaryFile(suffix=".dxf", delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.flush()
        handle.close()
        document = ezdxf.readfile(path)
        backend = SVGBackend()
        frontend = Frontend(
            RenderContext(document),
            backend,
            config=config.Configuration(
                background_policy=config.BackgroundPolicy.WHITE
            ),
        )
        frontend.draw_layout(document.modelspace(), finalize=True)
        svg = backend.get_string(layout.Page(width=0, height=0))
        return svg.encode("utf-8")
    except Exception as exc:
        raise ValueError(f"DXF preview failed: {exc}") from exc
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
