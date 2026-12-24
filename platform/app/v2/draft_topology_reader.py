"""Bounded geometry adapter for diagram analysis. Never render, execute or load a CAD reference."""
from __future__ import annotations

from ctypes import c_float, c_int, c_uint
from dataclasses import dataclass
from math import dist, isfinite
import re

from . import cad_exchange, preview

Point = tuple[float, float]
Box = tuple[float, float, float, float]


def bounds(points) -> Box:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def center(b):
    return ((b[0]+b[2])/2, (b[1]+b[3])/2)


def dimensions(b):
    return b[2]-b[0], b[3]-b[1]


def _clean(label):
    return " ".join("".join(c if c.isprintable() else " " for c in label).split())[:96]


@dataclass(frozen=True)
class Shape:
    kind: str
    points: tuple[Point, ...]
    ref: str
    label: str = ""

    @property
    def box(self):
        return bounds(self.points)


def _rect(points, box):
    x1, y1, x2, y2 = box
    # Four distinct corners traversed via sides, not a self-crossed bow tie.
    return (len(points) == 4 and len(set(points)) == 4 and
            all(x in (x1, x2) and y in (y1, y2) for x, y in points) and
            all(x == u or y == v for (x, y), (u, v) in zip(points, points[1:] + points[:1])))


class Scene:
    """Work in a fixed aspect-preserving frame with a 1000-unit long edge."""

    def __init__(self, page_size=None):
        self.size = page_size
        self.items = []
        self.skipped = 0
        self.visits = self.points = 0

    def visit(self, count):
        self.visits += 1
        self.points += count
        if self.visits > 16_000 or self.points > 100_000:
            raise ValueError("页面矢量对象过多，请拆分需要核对的电路。")

    def add(self, kind, points, ref, label=""):
        if not points:
            return
        if len(self.items) >= 8_000:
            raise ValueError("图中独立路径过多，请拆分电路。")
        if not all(isfinite(v) and abs(v) <= 1.e10 for p in points for v in p):
            raise ValueError("图形坐标无效或超出支持范围。")
        if self.size and any(min(p) < -.01 or any(v > limit+.01 for v, limit in zip(p, self.size))
                             for p in points):
            self.skipped += 1
            return
        self.items.append(Shape(kind, tuple(points), ref, _clean(label)))

    def path(self, pts, ref, closed=False, fill=False, stroke=True):
        pts = list(pts)
        if len(pts) < 2:
            return
        if pts[0] == pts[-1]:
            pts.pop()
            closed = True
        if len(pts) < 2:
            return
        box = bounds(pts)
        if closed and _rect(pts, box):
            self.add("rect" if stroke else "bar", [box[:2], box[2:]], ref)
        elif (closed and fill and not stroke and len(pts) == 10 and
              all(x == u or y == v for (x, y), (u, v) in zip(pts, pts[1:]))):
            self.add("outline", [box[:2], box[2:]], ref)
        elif len(pts) == 3 and (fill or closed or not self.size):
            # Open chevrons have two equal sides with an acute apex.
            apexes = range(3) if closed or fill else [1]
            for i in apexes:
                tip, a, b = pts[i], pts[(i+1) % 3], pts[(i+2) % 3]
                h = dist(a, tip)
                if h and abs(h-dist(b, tip)) < h*.08 and .32*h < dist(a, b) < .99*h:
                    self.add("arrow", [center(bounds([a, b])), tip], ref)
                    return
            if not closed and stroke:
                self.add("wire", pts, ref)
        elif stroke and not closed and len(pts) <= 64:
            self.add("wire", pts, ref)
        else:
            self.skipped += 1

    def normalized(self):
        if self.size:
            x, y = 0., 0.
            w, h = self.size
        elif self.items:
            x, y, r, b = bounds(p for o in self.items for p in o.points)
            margin = max(r-x, b-y, 1e-6)*.025
            w, h = r-x+margin*2, b-y+margin*2
            x, y = x-margin, y-margin
        else:
            return [], 1000., 1000.
        if not (0 < w and 0 < h and 1.e-4 < w/h < 1.e4):
            raise ValueError("页面纵横比无效。")
        scale = 1000 / max(w, h)
        shapes = {}
        for o in self.items:
            p = tuple((round((u-x)*scale, 5), round((v-y)*scale, 5)) for u, v in o.points)
            key = o.kind, p, o.label
            if key not in shapes:
                shapes[key] = Shape(o.kind, p, o.ref, o.label)
        return list(shapes.values()), w*scale, h*scale


def _pdf_path(scene, raw, obj, ref, to_page):
    n = raw.FPDFPath_CountSegments(obj)
    scene.visit(max(0, n))
    fill, stroke = c_int(), c_int()
    if (n < 2 or n > 128 or raw.FPDFPageObj_GetDashCount(obj) > 0 or
            not raw.FPDFPath_GetDrawMode(obj, fill, stroke)):
        scene.skipped += 1
        return
    ink = [c_uint() for _ in range(4)]
    dark_fill = bool(fill.value and raw.FPDFPageObj_GetFillColor(obj, *ink)
                     and ink[-1].value and min(c.value for c in ink[:3]) < 230)
    visible = bool(stroke.value and raw.FPDFPageObj_GetStrokeColor(obj, *ink)
                   and ink[-1].value and min(c.value for c in ink[:3]) < 230)
    if not (visible or dark_fill):
        return
    groups, closed, curves = [], [], 0
    for i in range(n):
        s = raw.FPDFPath_GetPathSegment(obj, i)
        x, y = c_float(), c_float()
        if not s or not raw.FPDFPathSegment_GetPoint(s, x, y):
            return
        op = raw.FPDFPathSegment_GetType(s)
        if op == raw.FPDF_SEGMENT_MOVETO:
            groups.append([])
            closed.append(False)
        elif op == raw.FPDF_SEGMENT_BEZIERTO:
            curves += 1
        elif op != raw.FPDF_SEGMENT_LINETO:
            return
        if not groups:
            return
        groups[-1].append(to_page(x.value, y.value))
        closed[-1] |= bool(raw.FPDFPathSegment_GetClose(s))
    if curves:
        pts = [p for g in groups for p in g]
        w, h = dimensions(bounds(pts))
        if (len(groups) == 1 and curves == 12 and dist(pts[0], pts[-1]) < .03 and
                .9*h < w < 1.1*h):
            scene.add("dot" if dark_fill else "ring", pts, ref)
        elif curves >= 18 and not any(closed) and visible:
            scene.add("coil", pts, ref)
        else:
            scene.skipped += 1
        return
    for g, close in zip(groups, closed):
        scene.path(g, ref, close, dark_fill, visible)


def _pdf(data, number):
    import pypdfium2 as pdf
    raw = pdf.raw
    with preview._pdf_lock, pdf.PdfDocument(data) as doc:
        if number > len(doc):
            raise ValueError("超出 PDF 页码范围。")
        page = doc[number-1]
        try:
            size = page.get_size()
            if not all(isfinite(v) and 0 < v <= 100_000 for v in size):
                raise ValueError("页面尺寸无效。")
            scene = Scene(size)
            tp = page.get_textpage()
            try:
                if tp.count_chars() > 80_000:
                    raise ValueError("图中文字过多，请拆分电路。")
                for i, obj in enumerate(page.get_objects(textpage=tp, max_depth=8)):
                    scene.visit(0)
                    if obj.type not in (raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_TEXT):
                        if obj.type != raw.FPDF_PAGEOBJ_FORM or obj.level == 7:
                            scene.skipped += 1
                        continue
                    # Path points are local. Text bounds already contain the object's own matrix.
                    m = obj.get_matrix() if obj.type == raw.FPDF_PAGEOBJ_PATH else pdf.PdfMatrix()
                    parent = obj.container
                    while parent:
                        m = m.multiply(parent.get_matrix())
                        parent = parent.container

                    def project(x, y, matrix=m):
                        x, y = matrix.on_point(x, y)
                        u, v = c_int(), c_int()
                        if not raw.FPDF_PageToDevice(page, 0, 0, 1_000_000, 1_000_000, 0, x, y, u, v):
                            raise ValueError("页面坐标映射失败。")
                        return u.value*size[0]/1e6, v.value*size[1]/1e6

                    ref = f"P{number}.{i+1}"
                    if obj.type == raw.FPDF_PAGEOBJ_PATH:
                        _pdf_path(scene, raw, obj, ref, project)
                    elif raw.FPDFTextObj_GetTextRenderMode(obj) in (0, 1, 2, 4, 5, 6):
                        label = _clean(obj.extract())
                        if label:
                            l, b, r, t = obj.get_bounds()
                            scene.add("text", [project(l, b), project(r, t)], ref, label)
            finally:
                tp.close()
        finally:
            page.close()
    return scene


def _dxf(data):
    from ezdxf.math import Matrix44, Vec3
    doc = cad_exchange._parse(data)
    scene = Scene()

    def walk(entities, transform, chain, prefix):
        for e in entities:
            scene.visit(0)
            kind = e.dxftype()
            layer = e.dxf.layer
            if (e.dxf.invisible or re.search(r"^DIM(ENSION)?S?(_.*)?$|尺寸|图框|^DEFPOINTS$", layer, re.I)
                    or (layer in doc.layers and (doc.layers.get(layer).is_off() or doc.layers.get(layer).is_frozen()))):
                continue
            ref = prefix + e.dxf.handle

            def point(v, matrix=transform):
                p = matrix.transform(Vec3(v))
                if abs(p.z) > 1.e-5:
                    raise ValueError("请提供平面 DXF。")
                return p.x, -p.y

            if kind == "INSERT":
                name = e.dxf.name
                block = doc.blocks.get(name)
                if (not block or len(chain) >= 6 or name in chain or block.block.dxf.flags & 12
                        or e.mcount != 1):
                    scene.skipped += 1
                    continue
                k = len(scene.items)
                walk(block, e.matrix44() @ transform, (*chain, name), ref+"/")
                children = scene.items[k:]
                # A tagged functional block is a component. Its internal graphics do not short its pins.
                tag = next((a for a in e.attribs if a.dxf.tag.upper() in
                            ("REF", "REFDES", "TAG", "TAG1", "DEVICE", "ID", "位号")), None)
                if children and (tag is not None or re.fullmatch(r"(?:R|L|C|J|Q|U|D|X|IC)\d+", name, re.I)):
                    box = bounds(p for s in children if s.kind != "text" for p in s.points) if any(
                        s.kind != "text" for s in children) else None
                    if box and min(dimensions(box)) > 0:
                        del scene.items[k:]
                        scene.add("component", [box[:2], box[2:]], ref, tag.dxf.text if tag else name)
            elif kind in ("MTEXT", "TEXT"):
                scene.add("text", [point(e.dxf.insert)], ref, e.plain_text())
            elif kind == "LINE":
                scene.add("wire", [point(e.dxf.start), point(e.dxf.end)], ref)
            elif kind == "POINT":
                if re.search(r"junction|node|dot|节点|接点", layer, re.I):
                    scene.add("dot", [point(e.dxf.location)], ref)
            elif kind == "CIRCLE":
                p = Vec3(e.dxf.center)
                r = e.dxf.radius
                style = "dot" if re.search(r"junction|node|dot|节点|接点", layer, re.I) else "ring"
                scene.add(style, [point(p-Vec3(r, r)), point(p+Vec3(r, r))], ref)
            elif kind in ("LWPOLYLINE", "POLYLINE"):
                scene.visit(len(e))
                if len(e) > 64 or e.has_arc:
                    scene.skipped += 1
                    continue
                vertices = e.vertices_in_wcs() if kind == "LWPOLYLINE" else e.points_in_wcs()
                scene.path([point(p) for p in vertices], ref, e.is_closed)
            elif kind in ("SOLID", "TRACE"):
                scene.path([point(p) for p in e.wcs_vertices()], ref, True, True, False)
            else:
                scene.skipped += 1
    walk(doc.modelspace(), Matrix44(), (), "")
    return scene


def read(data, kind, page):
    if type(page) is not int or page <= 0 or (kind == "dxf" and page != 1):
        raise ValueError("页码无效，DXF 仅有第 1 页。")
    if not isinstance(data, bytes) or not data or len(data) > 32*1024**2:
        raise ValueError("请提供不超过 32 MiB 的原件。")
    try:
        if kind == "pdf" and data.startswith(b"%PDF-"):
            return _pdf(data, page)
        if kind == "dxf" and len(data) <= cad_exchange.MAX_DXF_BYTES:
            return _dxf(data)
    except ValueError:
        raise
    except Exception:
        raise ValueError("电路图无法读取，请核对格式、页码与文件内容。") from None
    raise ValueError("拓扑支持矢量 PDF 和不超过 2 MiB 的 UTF-8 文本 DXF。")
