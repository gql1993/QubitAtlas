"""Render DXF drawings to SVG for the visual workbench.

DWG remains a CAD-tool responsibility; this module only renders formats the
Python stack can read reliably. The output is a self-contained SVG with a white
drawing surface so it reads correctly in light and dark UI themes.
"""

from __future__ import annotations

import html
import io
import os
import tempfile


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


def render_pdf_png(data: bytes, scale: float = 2.0) -> bytes:
    """Render the first PDF page to PNG for an inline drawing preview."""

    import pypdfium2 as pdfium

    handle = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.flush()
        handle.close()
        document = pdfium.PdfDocument(path)
        try:
            if len(document) == 0:
                raise ValueError("PDF has no pages")
            page = document[0]
            image = page.render(scale=scale).to_pil()
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return buffer.getvalue()
        finally:
            document.close()
    except Exception as exc:
        raise ValueError(f"PDF preview failed: {exc}") from exc
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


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
