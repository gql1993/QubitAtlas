"""Read-only source recognition. Annotations are untrusted labels, never instructions.

The caller authorizes project access. A drawing revision and its bytes are checked
again here. Template parameters require an audited generator record. A separate
geometry check is used to derive timing values from the broken-axis DXFs.
"""
from __future__ import annotations

from collections import Counter
from ctypes import c_int
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from . import cad_exchange, device_concept, draft_semantics, draft_timing, drawing_sheets, models as m, preview
from .inspect import DXF_UNITS, inspect_file
from .seed import DUMMY_SHA

_MAX_FILE = 32 * 1024**2
_PDF_CHARS = 16_384
_MAX_LABELS = 48
_KEY_LABEL = re.compile(
    r"rabi|read|clk|xy|time|Q\d|R\d|J\d|[0-9]\s*(?:[kmg]?hz|[nuµμm]s|[nµμm]m)|"
    r"脉冲|时序|读[出取]|微波|测量|耦合|振荡|震荡|频率|临界电流|谐振|约瑟夫|GJ2\.|AB1\.", re.I
)


def _clean(value):
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:140]


def _annotations(strings, alerts):
    # Prefer the technical annotations over repeated title-block fields. Keep
    # source order whenever the complete selection fits in the response.
    labels = list(dict.fromkeys(text for s in strings if isinstance(s, str) and (text := _clean(s))))
    if len(labels) > _MAX_LABELS:
        alerts.append("只显示部分文字，完整信息请核对原件。")
        labels.sort(key=lambda s: not _KEY_LABEL.search(s))
    return labels[:_MAX_LABELS]


def _read(store, asset):
    if not asset or asset.sha256 == DUMMY_SHA:
        raise HTTPException(409, "当前修订缺少已登记的工程原件")
    if asset.byte_size > _MAX_FILE:
        raise HTTPException(413, "原件超过 32 MiB，无法在线识别")
    try:
        path = store.path_for(asset.sha256)
        if path.is_symlink() or not path.is_file() or path.stat().st_size != asset.byte_size:
            raise ValueError
        with path.open("rb") as source:
            # Request the checked length, not the global upload limit. One
            # additional byte detects a concurrent append before hashing.
            data = source.read(asset.byte_size + 1)
        if len(data) != asset.byte_size or sha256(data).hexdigest() != asset.sha256:
            raise ValueError
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "绘图原件缺失或与登记的文件大小、SHA-256 不符") from exc
    return path, data


def _format(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if re.match(rb"AC10[0-9]{2}", data):
        return "dwg"
    lines = data[:4096].removeprefix(b"\xef\xbb\xbf").splitlines()
    for code, text in zip(lines[::2], lines[1::2]):
        if code.strip() == b"999":
            continue
        if code.strip() == b"0" and text.strip() == b"SECTION":
            return "dxf"
        break
    raise HTTPException(415, "当前支持 PDF、PNG、JPEG、DWG 及文本 DXF")


def _raster(data, alerts):
    import io
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as im:
            if im.width * im.height > 24_000_000 or getattr(im, "n_frames", 1) != 1:
                raise ValueError
            width, height = im.size
            im.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "需要可解码的单帧图片，最多 2400 万像素") from exc
    alerts.append("扫描图没有文字层。可按需运行本机 OCR，数值、单位与符号需人工核对。")
    return [], {"status":"no_text", "width":width, "height":height}, []


def _pdf_box(page, text, start, phrase):
    """Map a short, contiguous text span to the same viewport as render_pdf_png."""
    import pypdfium2 as pdfium

    raw = pdfium.raw
    boxes = []
    # Positions in PDFium's extracted string count UTF-16 units. Its internal
    # character list may also contain characters omitted from that string.
    for char in phrase:
        index = raw.FPDFText_GetCharIndexFromTextIndex(text, start)
        start += 2 if ord(char) > 0xffff else 1
        if char.isspace():
            continue
        if index < 0 or raw.FPDFText_GetUnicode(text, index) != ord(char):
            return None
        obj = raw.FPDFText_GetTextObject(text, index)
        # Require a fill or stroke. Hidden and clipping-only text is not drawn.
        if not obj or raw.FPDFTextObj_GetTextRenderMode(obj) not in (0, 1, 2, 4, 5, 6):
            return None
        left, bottom, right, top = box = text.get_charbox(index)
        if not all(map(isfinite, box)) or right <= left or top <= bottom:
            return None
        boxes.append(box)
    if not boxes:
        return None
    lefts, bottoms, rights, tops = zip(*boxes)
    left, bottom, right, top = min(lefts), min(bottoms), max(rights), max(tops)
    # PDFium can concatenate disconnected columns into one text line.
    size = max(max(x2-x1, y2-y1) for x1, y1, x2, y2 in boxes)
    if min(right-left, top-bottom) > 2*size:
        return None
    for first, second in zip(boxes, boxes[1:]):
        if max(abs(first[0]-second[0]), abs(first[1]-second[1])) > 6*size:
            return None
    # PDFium handles the intrinsic page rotation, crop and media box offsets.
    # An integral virtual viewport avoids raster allocation and pixel rounding.
    unit = 1_000_000
    xs, ys = [], []
    for px, py in ((left, bottom), (right, top)):
        x, y = c_int(), c_int()
        if not raw.FPDF_PageToDevice(page, 0, 0, unit, unit, 0, px, py, x, y):
            return None
        xs.append(x.value)
        ys.append(y.value)
    x1, x2 = sorted(xs)
    y1, y2 = sorted(ys)
    if 0 <= x1 < x2 <= unit and 0 <= y1 < y2 <= unit:
        return [x1/unit, y1/unit, (x2-x1)/unit, (y2-y1)/unit]
    return None


def _pdf_locator(page, text, content):
    import pypdfium2 as pdfium

    offsets = {}
    offset = 0
    for number, line in enumerate(content.splitlines(keepends=True), 1):
        offsets[str(number)] = (offset, line)
        offset += len(line.encode("utf-16-le")) // 2

    def locate(number, phrase):
        if number not in offsets or len(phrase) > 96:
            return None
        start, line = offsets[number]
        # Semantic extraction collapses whitespace. Map back to one original
        # span on the cited line, without trying other lines or fuzzy matches.
        pattern = r"\s+".join(map(re.escape, phrase.split()))
        matches = list(re.finditer(pattern, line))
        if len(matches) != 1 or len(matches[0][0]) > 96:
            return None
        match = matches[0]
        start += len(line[:match.start()].encode("utf-16-le")) // 2
        try:
            return _pdf_box(page, text, start, match[0])
        except (pdfium.PdfiumError, ValueError, OverflowError):
            return None

    return locate


def _pdf(data, number, alerts, sheet=None):
    import pypdfium2 as pdfium

    try:
        with preview._pdf_lock, pdfium.PdfDocument(data) as doc:
            pages = len(doc)
            if number > pages:
                raise HTTPException(422, f"PDF 页码应在 1 到 {pages} 之间")
            page = doc[number-1]
            try:
                text = page.get_textpage()
                try:
                    n = text.count_chars()
                    content = text.get_text_range(index=0, count=min(n, _PDF_CHARS)) if n else ""
                    lines = content.splitlines()
                    semantics = draft_semantics.extract(
                        "pdf", lines, page=number, sheet=sheet, locate=_pdf_locator(page, text, content))
                finally:
                    text.close()
            finally:
                page.close()
    except (pdfium.PdfiumError, OSError, ValueError) as exc:
        raise HTTPException(422, "无法读取该 PDF 页面，请核对文件是否损坏或加密") from exc
    if n > _PDF_CHARS:
        alerts.append("仅读取该页前 16,384 个字符。")
    labels = _annotations(lines, alerts)
    if not labels:
        alerts.append("该页没有可提取的文字，可按需运行本机 OCR。")
    alerts.append("文字层不能确定连线、版图轮廓或真实加工尺寸。")
    return pages, labels, {"status": "text_extracted" if labels else "no_text", "characters": n}, semantics


def _dwg(store, path, data, digest, alerts):
    folder = store.root.parent / "previews"
    sidecar = folder / f"{digest}.dwg.json"
    image = folder / f"{digest}.dwg.png"
    evidence = None
    try:
        if (not sidecar.is_symlink() and sidecar.is_file() and sidecar.stat().st_size <= 1024**2
                and not image.is_symlink() and (not image.is_file() or image.stat().st_size <= _MAX_FILE)):
            evidence = preview.dwg_evidence(path, folder, digest)
    except (OSError, RecursionError):
        pass
    alerts.append("本页先查 DWG 的本机提取记录。点击图元编辑可单独解码模型空间，尺寸须按原件复核。")
    result = {"version": data[:6].decode("ascii"), "preview": False}
    if not evidence:
        result["status"] = inspect_file(data, "source.dwg")["status"]
        alerts.append("没有与原件摘要匹配的提取记录，可先导出文本 DXF。")
        return [], result, []
    texts = [row.get("text") for row in evidence["texts"] if isinstance(row, dict)]
    result.update(status="text_extracted", preview=evidence["dwg_preview"],
                  preview_sha256=evidence.get("png_sha256") if evidence["dwg_preview"] else None,
                  tool=_clean(str(evidence.get("tool", ""))))
    return _annotations(texts, alerts), result, texts


def _dxf(data, alerts):
    if len(data) > cad_exchange.MAX_DXF_BYTES:
        raise HTTPException(413, "文本 DXF 超过 2 MiB，无法在线识别")
    try:
        # Same UTF-8, tag count, line length and EOF bounds as the A01 check.
        # Read direct references once. Do not expand arrays, XREFs or nested blocks.
        doc = cad_exchange._parse(data)
        entities = Counter()
        blocks = set()
        texts = []
        for item in doc.modelspace():
            kind = item.dxftype()
            entities[kind] += 1
            if kind == "INSERT":
                blocks.add(item.dxf.name)
                texts.extend(attr.dxf.text for attr in item.attribs)
            elif kind in {"TEXT", "MTEXT"}:
                texts.append(item.dxf.text)
        for name in sorted(blocks):
            block = doc.blocks.get(name)
            if block is not None:
                texts.extend(item.dxf.text for item in block if item.dxftype() in {"TEXT", "MTEXT"})
        units = DXF_UNITS.get(doc.units, "unknown")
        layers = [layer.dxf.name for layer in doc.layers]
    except Exception as exc:
        raise HTTPException(422, "无法识别 DXF，请提供完整、规模受限的 R2007 及以上 UTF-8 文本 DXF") from exc
    if len(layers) > 64 or len(blocks) > 64:
        alerts.append("图层名及引用块名称各显示前 64 项。")
    if any(isinstance(t, str) and re.search(r"TIME\s*\(\s*ns\s*\)", t, re.I) for t in texts):
        alerts.append("时轴标注为 ns，图形长度不能直接换算成脉宽。")
    alerts.append("实体统计限模型空间，文字含直接引用图块，未展开嵌套块或外部引用。")
    return _annotations(texts, alerts), {
        "status": "parsed", "version": doc.dxfversion, "units": units,
        "entity_count": sum(entities.values()), "entity_types": dict(entities),
        "layers": [_clean(name) for name in layers[:64]], "layer_count": len(layers),
        "blocks": [_clean(name) for name in sorted(blocks)[:64]], "block_count": len(blocks),
    }, texts


def _generated_spec(session, drawing, revision):
    from . import drawing_drafts as drafts

    if revision.source_revision != drafts.SOURCE or drawing.tool_route != "qubitatlas_cad":
        return None
    events = session.scalars(select(m.AuditEvent.metadata_).where(
        m.AuditEvent.entity_type == "drawing_revision", m.AuditEvent.entity_id == revision.id,
        m.AuditEvent.action == drafts.ACTION, m.AuditEvent.result == "success",
        m.AuditEvent.actor_id == revision.created_by).limit(2)).all()
    if len(events) != 1 or not isinstance(events[0], dict):
        return None
    meta = events[0]
    current = session.scalar(select(m.Object.current_revision_id).where(
        m.Object.id == drawing.object_id, m.Object.project_id == drawing.project_id))
    if not current or meta.get("object_revision_id") != current:
        return None
    if (meta.get("sha256") != revision.artifact_sha or meta.get("project_id") != drawing.project_id
            or meta.get("object_id") != drawing.object_id or meta.get("number") != drawing.number):
        return None
    origin = session.scalar(select(m.ProvenanceEdge.id).where(
        m.ProvenanceEdge.output_type == "drawing_revision", m.ProvenanceEdge.output_id == revision.id,
        m.ProvenanceEdge.artifact_sha == revision.artifact_sha, m.ProvenanceEdge.relation == "produced_from",
        m.ProvenanceEdge.input_type == "object", m.ProvenanceEdge.input_id == drawing.object_id,
        m.ProvenanceEdge.input_revision == meta.get("object_revision_id")))
    if not origin:
        return None
    try:
        spec = drafts.Spec.model_validate(meta.get("spec"))
        if (spec.kind not in {"chain", "timing", "plate"} or drawing.kind != drafts.KINDS[spec.kind]
                or spec.title != drawing.title):
            return None
        target = drafts.Target(project_id=drawing.project_id, object_id=drawing.object_id)
        drafts._validate(spec, target, drawing.number)
    except ValueError:
        return None
    return spec.model_dump()


def recognize(session: Session, store: ArtifactStore, project_id: str, revision_id: str, page: int = 1) -> dict:
    """Read an active candidate or verified current revision in an authorized project."""
    if type(page) is not int or page < 1:
        raise HTTPException(422, "页码必须为正整数")
    row = session.execute(select(m.Drawing, m.DrawingRevision).join(
        m.DrawingRevision, m.DrawingRevision.drawing_id == m.Drawing.id).join(
        m.Object, m.Object.id == m.Drawing.object_id).where(
        m.Drawing.project_id == project_id, m.Object.project_id == project_id,
        m.DrawingRevision.id == revision_id)).one_or_none()
    if not row:
        raise HTTPException(404, "该项目中没有此图纸修订")
    drawing, revision = row
    candidate = revision.status == "candidate" and drawing.candidate_revision_id == revision.id
    current = revision.status == "verified" and drawing.current_revision_id == revision.id
    if drawing.status in {"withdrawn", "superseded", "rejected"} or not (candidate or current):
        raise HTTPException(409, "请选择仍有效的当前修订或待核验候选修订")
    digest = revision.artifact_sha
    path, data = _read(store, session.get(m.Artifact, digest))
    kind = _format(data)
    alerts = ["候选修订尚未通过工程核验。"] if candidate else []
    suffix = Path(revision.filename).suffix.lower()
    if suffix != "." + kind and not (kind == "jpeg" and suffix == ".jpg"):
        alerts.append("文件扩展名与内容不符，已按文件内容识别。")
    sheet, references = None, []
    if project_id == "PRJ-SQ01" and drawing_sheets.DIGESTS.get(drawing.number) == digest:
        index = drawing_sheets.drawing_sheets(session, store, project_id)
        if (index.get("book") or {}).get("revision_id") == revision.id and kind == "pdf":
            sheet = next((s for s in index["sheets"] if s["page"] == page), None)
            references = device_concept.referenced_pages(store, index)
        elif kind in {"dxf", "dwg"}:
            sheet = next((s for s in index["sheets"]
                          if any(d["revision_id"] == revision.id for d in s["related"])), None)
    pages, spec, timing = 1, None, None
    if kind == "pdf":
        pages, annotations, structure, semantics = _pdf(data, page, alerts, sheet)
    elif page != 1:
        raise HTTPException(422, "非 PDF 图纸只支持第 1 页")
    elif kind == "dwg":
        annotations, structure, lines = _dwg(store, path, data, digest, alerts)
    elif kind in ("png", "jpeg"):
        annotations, structure, lines = _raster(data, alerts)
    else:
        annotations, structure, lines = _dxf(data, alerts)
        if "TIME (ns)" in lines:
            try:
                timing = draft_timing.recognize(data)
            except ValueError:
                alerts.append("时轴或波形未通过时序模板核验，未从图形推算脉宽。")
        spec = _generated_spec(session, drawing, revision)
        if drawing.tool_route == "qubitatlas_cad" and drawing.kind != "chip_layout" and not spec and not timing:
            alerts.append("原件、生成记录或当前对象修订不匹配，已停用原模板参数复用。")
    if sheet:
        alerts.extend(sheet["notes"])
    if kind != "pdf":
        semantics = draft_semantics.extract(kind, lines, page=page, sheet=sheet, timing=timing, spec=spec)
    return {
        "project_id": project_id, "drawing_id": drawing.id, "number": drawing.number, "title": drawing.title,
        "object_id": drawing.object_id, "revision_id": revision.id, "status": revision.status,
        "filename": revision.filename, "sha256": digest, "format": kind,
        "page": page, "page_count": pages, "annotations": annotations, "structure": structure,
        "sheet": sheet, "a01_pages": references, "a01_reference": page in references,
        "spec": spec, "timing": timing, "semantics": semantics, "alerts": list(dict.fromkeys(alerts)),
    }
