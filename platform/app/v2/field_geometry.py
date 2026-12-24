"""Extract three planar nets and optional reference metal in one TOP frame.

The returned geometry is self-contained. rasterize() needs neither KLayout
nor project files so a report can be replayed offline.
"""
from __future__ import annotations

from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path
import tempfile

import numpy as np


NETS = ("q1", "r1", "xy", "ground")
A01_LAYERS = {"q1": [905, 0], "r1": [904, 0], "xy": [902, 0], "ground": [909, 0]}
_FIELDS = ("r1_q1_gap_um", "xy_q1_gap_um", "r1_width_um")


def _concept(store, spec):
    from klayout import db
    from scripts import sq01_geometry as geo
    from .device_concept import read_download

    if set(spec) - {"source", "q1_arm_pct", *_FIELDS}:
        raise ValueError("A01 不接受额外图层或参数")
    pct = spec.get("q1_arm_pct", 100)
    if type(pct) is not int or not 20 <= pct <= 140:
        raise ValueError("Q1 双臂宽度比例须为 20 至 140 的整数百分比")
    try:
        manifest = read_download(store, "manifest")[2]
        stream = read_download(store, "gds")[2]
        saved = json.loads(manifest)
    except (ValueError, OSError) as exc:
        raise ValueError("A01 原始 GDS 或清单缺失、摘要不符") from exc
    baseline = geo.geometry()
    if not isinstance(saved, dict) or any(saved.get(k) != v for k, v in baseline.items()):
        raise ValueError("A01 清单与当前补绘版本不一致")

    def validate(raw, model):
        layout = db.Layout()
        layout.read_bytes(raw)
        if (len(layout.top_cells()) != 1 or layout.top_cell().name != geo.TOP
                or abs(layout.dbu - .001) > 1e-12):
            raise ValueError("A01 顶层单元或数据库单位不符")
        top = layout.top_cell()
        for group in model["groups"]:
            index = layout.find_layer(group["layer"], group["datatype"])
            if index is None:
                raise ValueError("A01 缺少预期图层")
            actual = db.Region(top.begin_shapes_rec(index))
            expected = db.Region()
            for points in group["polygons"]:
                expected += geo._region(points)
            if not (actual ^ expected).is_empty():
                raise ValueError("A01 GDS 与参数几何不一致 " + group["cad_layer"])
        return layout

    layout = validate(stream, baseline)
    base_digest = sha256(stream).hexdigest()
    model = geo.geometry({k: spec.get(k, geo.DEFAULTS[k]) for k in _FIELDS})
    if pct != 100:
        island = next(g for g in model["groups"] if g["key"] == "q1")
        # The two arms are centred on (6250,5000). Leave all four tips fixed.
        for point in island["polygons"][0]:
            x, y = point
            if x in (5830, 6670):
                point[0] = 6250 + (x - 6250) * pct / 100
            if y in (4640, 5360):
                point[1] = 5000 + (y - 5000) * pct / 100
    variant = model != baseline
    if variant:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "field.gds"
            geo.export_gds(model, path)
            stream = path.read_bytes()
        layout = validate(stream, model)
    return layout, None, {
        "source": "a01", "status": "concept", "revision": geo.REV, "variant": variant,
        "reference_gds_sha256": base_digest, "manifest_sha256": sha256(manifest).hexdigest(),
        "gds_sha256": sha256(stream).hexdigest(), "topcell": geo.TOP, "layers": A01_LAYERS,
        "origin_um": [0., 0.], "side_um": 12500., "q1_arm_pct": pct,
        "parameters_um": {k: model["parameters_um"][k] for k in _FIELDS},
        "warnings": ["A01 为补绘假设。仅用 Q1、R1、XY 和接地引出，未计贯通线、Z 线、SQUID 及结定位符。",
                     "十字岛两臂宽度按相同比例调整，四个端点不动。未核实工艺接触与实际封装。"],
    }


def _delivery(session, store, project_id, spec):
    from . import device_layout, models as m

    if set(spec) != {"source", "file_id", "sha256", "layers"}:
        raise ValueError("交付 GDS 需指定文件、文件摘要与导体层")
    raw = spec["layers"]
    if not isinstance(raw, dict) or set(raw) - set(NETS):
        raise ValueError("GDS 仅接受 Q1、R1、XY 与可选接地层")
    layers = {}
    for key in NETS:
        pair = raw.get(key)
        if key == "ground" and pair is None:
            layers[key] = None
            continue
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(type(n) is not int or not 0 <= n <= 65535 for n in pair)):
            raise ValueError(f"{key} 须指定有效图层和数据类型")
        if list(pair) in layers.values():
            raise ValueError("不同导体不能选择相同图层和数据类型")
        layers[key] = list(pair)
    if not isinstance(spec["file_id"], str) or not spec["file_id"]:
        raise ValueError("请选择 GDS 交付文件")
    src = session.execute(device_layout._sources(project_id).where(
        m.DeliveryFile.id == spec["file_id"],
        m.DesignDelivery.status.notin_(("superseded", "rejected")),
        m.Object.lifecycle_status != "deprecated",
    )).first()
    if not src or src[0].artifact_sha != spec["sha256"]:
        raise ValueError("GDS 交付修订或文件摘要已变化，请重新选择")
    info, layout, counts = device_layout._load(store, *src)
    warnings = ["按指定图层识别独立共面导体，未参与映射的图层不进入计算。"]
    if info["status"] != "verified":
        warnings.append("选用的是待核验的 GDS 交付修订。")
    if layers["ground"] is None:
        warnings.append("未选择同平面接地金属。")
    return layout, counts[layout.cell(info["topcell"]).cell_index()], {
        "source": "gds", "gds_sha256": info["sha256"], "warnings": warnings, "layers": layers,
        **{k: info[k] for k in ("file_id", "delivery_id", "revision_id", "filename",
                               "external_revision", "topcell", "status")},
    }


def _gap(a, b):
    """Exact segment distance for disjoint contours, capped for large layouts."""
    if len(a) * len(b) > 2_000_000:
        return None

    def distance(points, vertices):
        p = np.asarray(points)
        q = np.asarray(vertices)
        u = np.roll(q, -1, axis=0) - q
        norm = (u*u).sum(axis=1)
        best = math.inf
        block = max(1, 65536 // len(q))
        for i in range(0, len(p), block):
            delta = p[i:i+block, None, :] - q
            t = np.clip((delta*u).sum(axis=2) / norm, 0., 1.)
            d = delta - t[:, :, None]*u
            best = min(best, (d*d).sum(axis=2).min())
        return math.sqrt(best)

    return min(distance(a, b), distance(b, a))


def _extract(layout, counts, shape):
    from klayout import db
    from .device_layout import MAX_POLYGONS, MAX_VERTICES

    top = layout.cell(shape["topcell"])
    units = layout.dbu
    regions, rings, areas = {}, {}, {}
    remaining = MAX_VERTICES
    for key, pair in shape["layers"].items():
        if pair is None:
            continue
        index = layout.find_layer(*pair)
        if index is None or (counts is not None and not counts.get(index)):
            raise ValueError(f"{key} 层在选定顶层内无几何")
        if counts is not None and counts[index] > MAX_POLYGONS:
            raise ValueError("图元展开数量超限，请先分离所需导体")
        reg = db.Region()
        it = top.begin_shapes_rec(index)
        while not it.at_end():
            poly = it.shape().polygon
            if poly is None:
                raise ValueError("所选导体层有非多边形图元")
            remaining -= poly.num_points()
            if remaining < 0:
                raise ValueError("导体顶点总数超限，请简化后复核")
            projected = poly.transformed(it.trans())
            if projected.area2() <= 0:
                raise ValueError(f"{key} 导体存在退化多边形")
            reg.insert(projected)
            it.next()
        if not reg.strange_polygon_check().is_empty():
            raise ValueError(f"{key} 层含自交或异常轮廓")
        reg.min_coherence = True
        region = reg.merged()
        if region.count() != 1:
            raise ValueError(f"{key} 需要单个连通导体，请核对顶层实例与图层")
        polygon = next(region.each())
        if polygon.holes():
            raise ValueError(f"{key} 为含孔图形，当前仅支持无孔导体")
        points = [[p.x*units, p.y*units] for p in polygon.each_point_hull()]
        area = polygon.area2() * units**2 / 2.
        if (len(points) > MAX_VERTICES or not math.isfinite(area) or area <= 0
                or not np.isfinite(points).all()):
            raise ValueError(f"{key} 导体尺寸无效或顶点超限")
        regions[key], rings[key], areas[key] = region, [points], area
    for a, b in combinations(regions, 2):
        if not regions[a].interacting(regions[b]).is_empty():
            raise ValueError(f"{a} 与 {b} 的平面导体接触或相交，会发生短路")
    if shape["source"] == "gds":
        points = np.vstack([r[0] for r in rings.values()])
        lo, hi = points.min(axis=0), points.max(axis=0)
        side = 1.4 * float((hi-lo).max())
        if not 1e-3 <= side <= 1e6:
            raise ValueError("场求解域边长须在 0.001 至 1000000 µm 内")
        shape.update(side_um=side, origin_um=((lo+hi-side)/2).tolist())
    gaps = {k+"_q1": _gap(rings[k][0], rings["q1"][0]) for k in ("r1", "xy")}
    for key, value in gaps.items():
        if value is None:
            shape["warnings"].append(key + " 轮廓过于复杂，未计算最小间隙。")
        elif shape["source"] == "a01" and not math.isclose(value, shape["parameters_um"][key+"_gap_um"]):
            raise ValueError("A01 变体读回间隙与要求不符")
    shape.update(unit="µm", dbu_um=units, polygons_um=rings, area_um2=areas, gaps_um=gaps)
    return shape


def resolve(session, store, project_id, geometry):
    if project_id != "PRJ-SQ01" or not isinstance(geometry, dict):
        raise ValueError("请选择 SQ-01 项目版图")
    try:
        if geometry.get("source") == "a01":
            return _extract(*_concept(store, geometry))
        if geometry.get("source") == "gds":
            return _extract(*_delivery(session, store, project_id, geometry))
    except (RuntimeError, OSError, OverflowError) as exc:
        raise ValueError("GDS 读取或轮廓提取失败") from exc
    raise ValueError("未知版图来源")


def rasterize(shape, n):
    """Sample (x+½,y+½) with a half-open even-odd fill. Rows run bottom to top."""
    from scipy.ndimage import label

    if type(n) is not int or not 8 <= n <= 2048:
        raise ValueError("平面网格边长须为 8 至 2048 的整数")
    side = shape["side_um"]
    origin = np.asarray(shape["origin_um"], dtype=float)
    if not math.isfinite(side) or side <= 0 or origin.shape != (2,) or not np.isfinite(origin).all():
        raise ValueError("场求解域无效")
    mask = np.zeros((n, n), dtype=np.uint8)
    for code, key in enumerate(NETS, 1):
        contours = shape["polygons_um"].get(key)
        if key == "ground" and not contours and shape["layers"].get(key) is None:
            continue
        if not contours or len(contours) != 1:
            raise ValueError(f"{key} 需要一条完整外轮廓")
        xy = (np.asarray(contours[0], dtype=float)-origin)*(n/side)
        if xy.ndim != 2 or xy.shape[1] != 2 or not 3 <= len(xy) <= 40000 or not ((xy > 0) & (xy < n)).all():
            raise ValueError(f"{key} 轮廓无效或超出求解域")
        x, y = xy.T
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        for i in range(int(y.min()), min(n, math.ceil(y.max()))):
            h = i + .5
            cuts = (y <= h) != (y1 <= h)
            at = x[cuts] + (x1[cuts]-x[cuts]) * ((h-y[cuts]) / (y1[cuts]-y[cuts]))
            for left, right in np.ceil(np.sort(at)-.5).astype(int).reshape(-1, 2):
                if mask[i, left:right].any():
                    raise ValueError("离散金属相交，请核对层映射或加密网格")
                mask[i, left:right] = code
        if label(mask == code)[1] != 1:
            raise ValueError(f"网格无法保持 {key} 导体连通，请加密网格或增大线宽")
    for a, b in ((mask[:-1], mask[1:]), (mask[:, :-1], mask[:, 1:])):
        if ((a != 0) & (b != 0) & (a != b)).any():
            raise ValueError("网格无法分开相邻导体，请加密网格或增大间隙")
    return mask
