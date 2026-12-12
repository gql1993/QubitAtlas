"""PDF artifacts for engineering records.

The summary generator does not render DWG/GDS geometry. A CAD-authored drawing
PDF needs a separate, configured professional-tool adapter and review gate.
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
from typing import Any


def _cjk_font_path() -> Path:
    configured = os.getenv("PLATFORM_CJK_FONT")
    candidates = [
        Path(configured) if configured else None,
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    raise RuntimeError(
        "No Chinese font found for PDF output. Set PLATFORM_CJK_FONT to a "
        "TrueType font covering Chinese characters."
    )


def _font_name() -> str:
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError as exc:
        raise RuntimeError("reportlab is required for PDF output") from exc

    name = "PlatformCJK"
    if name not in pdfmetrics.getRegisteredFontNames():
        path = _cjk_font_path()
        try:
            pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=0))
        except Exception as exc:
            raise RuntimeError(
                f"Cannot load Chinese font {path}; set PLATFORM_CJK_FONT to "
                "a compatible TrueType font."
            ) from exc
    return name


def _text(value: Any, limit: int = 300) -> str:
    if value is None:
        return "未登记"
    plain = str(value).replace("\r", " ").replace("\n", " ").strip()
    return (plain or "未登记")[:limit]


def _wrap(text: str, font: str, size: int, max_width: float) -> list[str]:
    from reportlab.pdfbase import pdfmetrics

    lines: list[str] = []
    current = ""
    for char in text:
        proposed = current + char
        if current and pdfmetrics.stringWidth(proposed, font, size) > max_width:
            lines.append(current)
            current = char
        else:
            current = proposed
    if current:
        lines.append(current)
    return lines or [""]


def build_release_summary_pdf(payload: dict[str, Any]) -> bytes:
    """Return a Chinese PDF *record summary*, not a rendered engineering drawing.

    Payload values are metadata from a drawing and its chosen revision. This
    function intentionally cannot turn a DWG or GDS into a geometrically valid
    PDF drawing.
    """

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise RuntimeError("reportlab is required for PDF output") from exc

    font = _font_name()
    stream = BytesIO()
    page_width, page_height = A4
    pdf = canvas.Canvas(stream, pagesize=A4, pageCompression=1)
    pdf.setTitle("QubitAtlas · 超导量子工程设计与仿真平台 - 图纸版本摘要")
    pdf.setAuthor("QubitAtlas · 超导量子工程设计与仿真平台")

    navy = colors.HexColor("#17304f")
    blue = colors.HexColor("#2466a4")
    muted = colors.HexColor("#66788b")
    pale = colors.HexColor("#eef4fb")
    amber = colors.HexColor("#a95317")
    margin = 48

    pdf.setFillColor(navy)
    pdf.rect(0, page_height - 115, page_width, 115, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont(font, 19)
    pdf.drawString(margin, page_height - 57, "工程图纸版本摘要")
    pdf.setFont(font, 10)
    pdf.drawString(
        margin,
        page_height - 82,
        "QubitAtlas · 超导量子工程设计与仿真平台",
    )

    y = page_height - 143
    pdf.setFillColor(colors.HexColor("#fff2df"))
    pdf.roundRect(margin, y - 39, page_width - 2 * margin, 44, 7, fill=1, stroke=0)
    pdf.setFillColor(amber)
    pdf.setFont(font, 10)
    pdf.drawString(margin + 12, y - 12, "非 CAD 几何图 / 不用于制版、施工或器件验收")
    pdf.setFont(font, 8.5)
    pdf.drawString(margin + 12, y - 28, "正式图纸须由对应专业工具出图，并核验尺寸、图层、单位和签认。")
    y -= 79

    fields = [
        ("图号", payload.get("drawing_number") or payload.get("id")),
        ("图名", payload.get("title")),
        ("归属对象", payload.get("object_name") or payload.get("object_id")),
        ("图纸类型", payload.get("kind")),
        ("来源工具", payload.get("source_tool") or payload.get("tool_route")),
        ("源文件名", payload.get("source_filename")),
        ("源修订", payload.get("source_revision")),
        ("候选修订", payload.get("candidate_revision")),
        ("文件 SHA-256", payload.get("sha256")),
        ("核验状态", payload.get("validation_status") or payload.get("status")),
        ("输入基线", payload.get("input_baseline")),
        ("变更单", payload.get("change_id")),
    ]

    label_width = 113
    value_x = margin + label_width + 12
    value_width = page_width - margin - value_x - 14
    for index, (label, value) in enumerate(fields):
        lines = _wrap(_text(value), font, 9, value_width)
        height = max(30, 16 + 13 * len(lines))
        if y - height < 78:
            pdf.showPage()
            y = page_height - 70
        if index % 2 == 0:
            pdf.setFillColor(pale)
            pdf.rect(margin, y - height, page_width - 2 * margin, height, fill=1, stroke=0)
        pdf.setFillColor(muted)
        pdf.setFont(font, 9)
        pdf.drawString(margin + 10, y - 18, label)
        pdf.setFillColor(navy)
        for line_index, line in enumerate(lines):
            pdf.drawString(value_x, y - 18 - 13 * line_index, line)
        y -= height

    y -= 22
    pdf.setStrokeColor(colors.HexColor("#d9e3ef"))
    pdf.line(margin, y, page_width - margin, y)
    y -= 22
    pdf.setFillColor(blue)
    pdf.setFont(font, 10)
    pdf.drawString(margin, y, "发布说明")
    y -= 18
    pdf.setFillColor(muted)
    pdf.setFont(font, 8.5)
    note = _text(
        payload.get("note")
        or "此文件仅汇总版本与来源元数据。DWG、DXF、GDS 及实际 PDF 图纸应按各自源修订另行保存。",
        limit=500,
    )
    for line in _wrap(note, font, 8.5, page_width - 2 * margin):
        pdf.drawString(margin, y, line)
        y -= 13

    generated = _text(
        payload.get("generated_at") or datetime.now(timezone.utc).isoformat(),
        limit=60,
    )
    pdf.setFillColor(muted)
    pdf.setFont(font, 8)
    pdf.drawString(margin, 44, f"生成时间：{generated}")
    pdf.drawRightString(page_width - margin, 44, "来源与版本需在平台记录中复核")
    pdf.save()
    return stream.getvalue()


def render_dxf_draft_pdf(source_bytes: bytes) -> bytes:
    """Render a DXF modelspace to a visibly unverified draft PDF.

    This is useful for review, not a substitute for CAD-authored drawing
    output. In particular, INSUNITS, paper scale, block transforms, fonts, and
    layer semantics must be checked by an engineer before any formal release.
    """

    if not isinstance(source_bytes, bytes) or not source_bytes:
        raise ValueError("source_bytes must contain a DXF file")
    if len(source_bytes) > 20 * 1024 * 1024:
        raise ValueError("DXF exceeds the 20 MiB draft-render limit")
    try:
        import ezdxf
        from ezdxf import recover
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.font_manager import FontProperties
    except ImportError as exc:
        raise RuntimeError("ezdxf and matplotlib are required for DXF drafts") from exc

    try:
        document, auditor = recover.read(BytesIO(source_bytes), errors="strict")
    except (UnicodeDecodeError, ezdxf.DXFStructureError) as exc:
        raise ValueError("DXF cannot be safely parsed") from exc
    if auditor.has_errors:
        raise ValueError(f"DXF audit found {len(auditor.errors)} severe errors")
    modelspace = document.modelspace()
    if len(modelspace) == 0:
        raise ValueError("DXF modelspace is empty")

    stream = BytesIO()
    with matplotlib.rc_context({"pdf.fonttype": 42}):
        figure = plt.figure(figsize=(11.7, 8.3), dpi=150, facecolor="white")
        try:
            axes = figure.add_axes([0.045, 0.06, 0.91, 0.80])
            axes.set_aspect("equal", adjustable="box")
            backend = MatplotlibBackend(axes)
            Frontend(RenderContext(document), backend).draw_layout(
                modelspace, finalize=True
            )
            font = FontProperties(fname=str(_cjk_font_path()))
            figure.text(
                0.045,
                0.955,
                "DXF 图纸草案预览 - 未核验单位/比例/图层，不得用于制造或验收",
                color="#a95317",
                fontproperties=font,
                fontsize=13,
            )
            figure.text(
                0.045,
                0.915,
                f"源文件 INSUNITS: {document.header.get('$INSUNITS', '未标记')}  |  "
                "实际尺寸与图框须由 CAD 工程师复核",
                color="#66788b",
                fontproperties=font,
                fontsize=9,
            )
            figure.savefig(stream, format="pdf", facecolor="white")
        finally:
            plt.close(figure)
    return stream.getvalue()
