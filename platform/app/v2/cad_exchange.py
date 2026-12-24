"""Compare a returned A01 PLAN DXF against the archived concept drawing.

Only the limited, linear, 2D A01 exchange format is supported. A match says
nothing about electrical performance or manufacturing readiness. No external
references are resolved, and no user paths, CAD programs or scripts are run.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import io

import ezdxf
from ezdxf.math import Matrix44, Vec3
from klayout import db

from .inspect import DXF_UNITS


MAX_DXF_BYTES = 2 * 1024**2
_MAX_ENTITY_VISITS = 2048  # Count expanded occurrences, not just definitions.
_MAX_POINTS = 8192
_MAX_DEPTH = 16
_NM_PER_MM = 1_000_000
_PORTS = {"READ_IN", "READ_OUT", "XY_IN", "Z_RESERVE"}
_PLAN_LAYERS = {f"D90{i}_{key}" for i, key in enumerate(
    ("DIE", "READ", "XY", "Z", "R1", "Q1", "SQUID", "JJA", "JJB", "GND")
)}


class _Unsupported(ValueError):
    """Keep parser exceptions and their payloads out of the public response."""


def _parse(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_DXF_BYTES:
        raise _Unsupported("请提供非空且不超过 2 MiB 的 A01 平面 DXF")
    if b"\0" in raw or raw.count(b"\n") > 120_000:
        raise _Unsupported("仅接受规模受限的文本 DXF")
    stream = io.StringIO(raw.decode("utf-8-sig"), newline=None)
    lines = stream.getvalue().rstrip().split("\n")
    if (not 8 <= len(lines) <= 120_000 or len(lines) % 2 or max(map(len, lines)) > 4096
            or [s.strip() for s in lines[-2:]] != ["0", "EOF"]):
        raise _Unsupported("DXF 记录不完整或行长度超限")
    if any(lines[i].strip() == "0" and lines[i+1].strip() == "EOF" for i in range(0, len(lines)-2, 2)):
        raise _Unsupported("DXF 结束标记后仍有记录")
    doc = ezdxf.read(stream)
    if doc.dxfversion < "AC1021":
        raise _Unsupported("请另存为 AutoCAD 2007 或更高版本的文本 DXF")
    return doc


def _nm(point):
    x, y, z = Vec3(point)
    if not (abs(x) <= 100 and abs(y) <= 100 and abs(z) <= 1e-10):
        raise _Unsupported("坐标不在 A01 的二维范围内或数值无效")
    return round(x * _NM_PER_MM), round(y * _NM_PER_MM)


def _polygon(points):
    if points and points[0] == points[-1]:
        points.pop()
    if len(points) < 3 or len(set(points)) != len(points):
        raise _Unsupported("轮廓存在重合点或退化边")
    vertices = [db.Point(x, y) for x, y in points]
    edges = [db.Edge(a, b) for a, b in zip(vertices, vertices[1:] + vertices[:1])]
    for i, edge in enumerate(edges):
        for j in range(i + 2, len(edges) - (i == 0)):
            if edge.intersects(edges[j]):
                raise _Unsupported("发现自交轮廓")
    poly = db.Polygon(vertices)
    if not poly.area2():
        raise _Unsupported("发现零面积轮廓")
    return poly


@dataclass
class _Plan:
    unit: str = "unknown"
    contours: int = 0
    regions: dict = field(default_factory=dict)
    blocks: Counter = field(default_factory=Counter)
    dimensions: Counter = field(default_factory=Counter)
    ports: Counter = field(default_factory=Counter)
    annotations: Counter = field(default_factory=Counter)
    unknown: set = field(default_factory=set)
    visibility: set = field(default_factory=set)
    _visited: int = 0
    _points: int = 0

    def read(self, raw):
        doc = _parse(raw)
        self.unit = DXF_UNITS.get(doc.units, f"insunits:{doc.units}")
        if "$INSUNITS" not in doc.header or self.unit != "mm":
            raise _Unsupported("A01 要求模型空间单位为 mm，未进行单位猜测或自动缩放")
        for layer in doc.layers:
            if layer.dxf.name in _PLAN_LAYERS | {"DIMS_MM", "NOTE_ALERT", "NOTE_DRAFT", "0"}:
                self.visibility.add((layer.dxf.name, layer.is_off(), layer.is_frozen(), layer.dxf.plot))
        self._walk(doc, doc.modelspace(), Matrix44(), (), "0")
        return self

    def _visit(self):
        self._visited += 1
        if self._visited > _MAX_ENTITY_VISITS:
            raise _Unsupported("块展开后的图元数量超限")

    def _walk(self, doc, entities, world, path, inherited):
        if len(path) > _MAX_DEPTH:
            raise _Unsupported("嵌套块层数超限")
        for e in entities:
            self._visit()
            d, kind = e.dxf, e.dxftype()
            layer = inherited if d.layer == "0" else d.layer
            if layer not in _PLAN_LAYERS | {"0", "DIMS_MM", "NOTE_ALERT", "NOTE_DRAFT"}:
                self.unknown.add(layer)
                if len(self.unknown) > 32 or len(layer) > 128:
                    raise _Unsupported("未识别图层数量或名称长度超限")
            if d.invisible:
                raise _Unsupported("存在隐藏图元，请用可见图层回传")
            if getattr(d, "extrusion", Vec3(0, 0, 1)) != Vec3(0, 0, 1) or getattr(d, "thickness", 0):
                raise _Unsupported("仅支持正向 XY 平面上的二维图元")
            if kind == "INSERT":
                if d.row_count != 1 or d.column_count != 1:
                    raise _Unsupported("不支持阵列插入，请勿展开大型阵列")
                name = d.name.upper()
                if name in path:
                    raise _Unsupported("块定义存在循环引用")
                block = doc.blocks.get(d.name)
                if block is None or block.block.dxf.flags & 12 or e.attribs or e.has_extension_dict:
                    raise _Unsupported("块缺失，或包含外部引用、属性或裁剪")
                if not all(1e-6 <= abs(f) <= 1e6 for f in (d.xscale, d.yscale, d.zscale)):
                    raise _Unsupported("块缩放超出比较范围")
                # ezdxf uses row vectors. Apply local placement (including base
                # point, scale, rotation) before the enclosing INSERTs.
                transform = e.matrix44() @ world
                self.blocks[path, name, layer] += 1
                self._walk(doc, block, transform, (*path, name), layer)
            elif kind == "LWPOLYLINE":
                if layer not in _PLAN_LAYERS:
                    self.unknown.add(layer)
                if not e.closed or e.has_arc or e.has_width or d.elevation:
                    raise _Unsupported("仅支持闭合、无弧、零线宽且位于 XY 平面的轻量多段线")
                self._points += len(e)
                if self._points > _MAX_POINTS or len(e) > 1024:
                    raise _Unsupported("轮廓顶点数量超限")
                poly = _polygon([_nm(world.transform((x, y, 0))) for x, y in e.get_points("xy")])
                self.regions.setdefault(layer, db.Region()).insert(poly)
                self.contours += 1
                if path:
                    self.blocks[path, "contour", layer] += 1
            elif kind == "TEXT":
                align, p, end = e.get_placement()
                if end is not None:
                    raise _Unsupported("不支持两端对齐文字")
                origin = _nm(world.transform(p))
                axis = world.transform_direction(Vec3.from_deg_angle(d.rotation) * d.height)
                record = (layer, d.text, align.name, origin, _nm(world.transform(d.insert)),
                          _nm(axis), d.width, d.text_generation_flag)
                target = self.ports if d.text in _PORTS else self.annotations
                target[record] += 1
            elif kind == "LINE" and layer == "NOTE_DRAFT":
                # Only leader lines are part of the supported annotation set.
                self.annotations[layer, _nm(world.transform(d.start)), _nm(world.transform(d.end))] += 1
            elif kind == "DIMENSION" and not path and e.dimtype in (0, 1):
                self.dimensions[self._dimension(e)] += 1
            else:
                raise _Unsupported(f"不支持的图元或所在图层 {kind}，无法确认轮廓")

    def _dimension(self, e):
        d = e.dxf
        style = e.override()
        values = tuple(style.get(k) for k in ("dimlfac", "dimpost", "dimdec", "dimscale"))
        # Anonymous *Dn names and handles can change across saves. Compare
        # definition points, values and the displayed witnesses instead.
        graphics = []
        for visual in e.get_geometry_block() or ():
            self._visit()
            kind = visual.dxftype()
            attrs = visual.dxf
            key = (kind, attrs.layer, attrs.invisible)
            if kind in {"MTEXT", "TEXT"}:
                graphics.append((*key, attrs.text, _nm(attrs.insert)))
            elif kind == "LINE":
                graphics.append((*key, _nm(attrs.start), _nm(attrs.end)))
            elif kind == "POINT":
                graphics.append((*key, _nm(attrs.location)))
            elif kind == "INSERT":
                tick = e.doc.blocks.get(attrs.name)
                if (attrs.name != "_ARCHTICK" or attrs.row_count != 1 or attrs.column_count != 1
                        or not tick or len(tick) != 1 or tick[0].dxftype() != "LWPOLYLINE"
                        or tick[0].has_arc or len(tick[0]) != 2):
                    raise _Unsupported("尺寸标注包含未知图块或阵列")
                matrix = visual.matrix44()
                ends = tuple(_nm(matrix.transform((x, y, 0))) for x, y in tick[0].get_points("xy"))
                graphics.append((*key, ends, tick[0].dxf.const_width))
            else:
                raise _Unsupported("尺寸标注包含无法核对的图元")
        measured = e.get_measurement()
        return (e.dimtype, d.layer, d.text, d.dimstyle, d.angle, values,
                _nm(d.defpoint), _nm(d.defpoint2), _nm(d.defpoint3), _nm(d.text_midpoint),
                round(measured * _NM_PER_MM), round(d.get("actual_measurement", measured) * _NM_PER_MM),
                tuple(sorted(graphics)))


def compare_dxf(reference: bytes, returned: bytes) -> dict:
    """Return per-layer filled XOR and separate editing/annotation checks.

    DXF coordinates are in mm and the integer grid is 1 nm. One square
    micrometre is 1,000,000 grid squares. A missing comparison is not zero.
    """
    source, actual = _Plan(), _Plan()
    result = {
        "status": "incompatible", "unit": "unknown", "contours": 0, "issues": [],
        "layers": [], "unknown_layers": [], "geometry_match": False, "semantics_preserved": False,
        "blocks_preserved": False, "dimensions_preserved": False, "ports_preserved": False,
    }
    issues = result["issues"]
    stage = "基准"
    try:
        source.read(reference)
        if (set(source.regions) != _PLAN_LAYERS or len(source.dimensions) != 2
                or {p[1] for p in source.ports} != _PORTS or not source.blocks):
            raise _Unsupported("未识别到完整的 A01 平面图")
        stage = "回传"
        actual.read(returned)
        for layer in sorted(_PLAN_LAYERS | set(actual.regions)):
            lhs = source.regions.get(layer, db.Region()).merged()
            rhs = actual.regions.get(layer, db.Region()).merged()
            xor = lhs ^ rhs
            area = sum(poly.area2() for poly in xor.each()) / 2_000_000
            result["layers"].append({"layer": layer, "match": xor.is_empty(), "xor_um2": area})
            if not xor.is_empty():
                issues.append(f"{layer} 轮廓有差异" if layer in actual.regions else f"缺少 {layer} 轮廓")
    except Exception as exc:
        # Different ezdxf versions raise several parser exception types. Do
        # not expose third-party exception text, file paths or partial matches.
        detail = str(exc) if isinstance(exc, _Unsupported) else "DXF 结构损坏或不属于支持的 A01 子集"
        result["issues"] = [f"{stage}图无法比较，{detail}"]
        result["layers"] = [{"layer": k, "match": False, "xor_um2": None} for k in sorted(_PLAN_LAYERS)]
        return result
    finally:
        result.update(unit=actual.unit, contours=actual.contours, unknown_layers=sorted(actual.unknown))

    result.update(geometry_match=all(row["match"] for row in result["layers"]),
                  blocks_preserved=actual.blocks == source.blocks,
                  dimensions_preserved=actual.dimensions == source.dimensions,
                  ports_preserved=actual.ports == source.ports)
    if actual.unknown:
        issues.append("发现未登记的图层或额外几何")
    if actual.visibility != source.visibility:
        issues.append("图层表、可见性或打印状态有变化")
    if not result["blocks_preserved"]:
        issues.append("块层级、实例数或轮廓所属块发生变化")
    if not result["dimensions_preserved"]:
        issues.append("外形尺寸标注、位置或显示值有变化")
    if not result["ports_preserved"]:
        issues.append("端口标注缺失，或名称、位置、方向有变化")
    if actual.annotations != source.annotations:
        issues.append("说明文字、草案标记或引线有变化")
    if actual.contours != source.contours:
        issues.append(f"闭合轮廓数从 {source.contours} 变为 {actual.contours}")
    result.update(status="changed" if issues else "match",
                  semantics_preserved=(actual.annotations == source.annotations
                                       and actual.contours == source.contours
                                       and actual.visibility == source.visibility
                                       and result["dimensions_preserved"] and result["blocks_preserved"]
                                       and result["ports_preserved"] and not actual.unknown))
    return result
