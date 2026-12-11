"""DRC rule execution for GDS deliveries.

Primary engine: KLayout's Python ``klayout.db`` module (width, spacing and
area checks). If KLayout is unavailable, the fallback evaluates ``min_area``
with gdstk and marks width/spacing as unsupported so the caller cannot mistake
an unevaluated rule for a pass.
"""

from __future__ import annotations

import os
import tempfile
from typing import Any


def _layer_key(value: Any) -> tuple[int, int] | None:
    try:
        if isinstance(value, (list, tuple)):
            return (int(value[0]), int(value[1]) if len(value) > 1 else 0)
        return (int(value), 0)
    except (TypeError, ValueError, IndexError):
        return None


def _temp_path(data: bytes) -> str:
    handle = tempfile.NamedTemporaryFile(suffix=".gds", delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.flush()
    finally:
        handle.close()
    return path


def _check_klayout(path: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    import klayout.db as pya

    layout = pya.Layout()
    layout.read(path)
    top = layout.top_cell()
    if top is None:
        raise ValueError("GDS has no top cell")
    dbu = float(layout.dbu) or 0.001
    layer_indices = {}
    for index in layout.layer_indexes():
        info = layout.get_info(index)
        layer_indices[(int(info.layer), int(info.datatype))] = index

    results: list[dict[str, Any]] = []
    for rule in rules:
        name = str(rule.get("name") or rule.get("type") or "rule")
        rule_type = str(rule.get("type") or "")
        try:
            value = float(rule.get("value"))
        except (TypeError, ValueError):
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "status": "unsupported",
                    "reason": "rule value is not numeric",
                    "engine": "klayout",
                }
            )
            continue

        requested_layers = [
            key for key in (_layer_key(item) for item in rule.get("layers", []))
            if key is not None
        ]
        missing_layers = [key for key in requested_layers if key not in layer_indices]
        selected = (
            [layer_indices[key] for key in requested_layers if key in layer_indices]
            if requested_layers
            else list(layer_indices.values())
        )
        if missing_layers:
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "unsupported",
                    "reason": "rule layer not present in GDS",
                    "missing_layers": [list(key) for key in missing_layers],
                    "engine": "klayout",
                }
            )
            continue

        if rule_type == "min_width":
            distance = int(round(value / dbu))
            count = 0
            boxes = []
            for index in selected:
                region = pya.Region(top.begin_shapes_rec(index))
                violations = region.width_check(distance)
                count += violations.count()
                if violations.count() > 0:
                    box = violations.bbox()
                    boxes.append(
                        [
                            float(box.left) * dbu,
                            float(box.bottom) * dbu,
                            float(box.right) * dbu,
                            float(box.top) * dbu,
                        ]
                    )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if count == 0 else "fail",
                    "count": count,
                    "violation_boxes": boxes,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_space":
            distance = int(round(value / dbu))
            count = 0
            boxes = []
            for index in selected:
                region = pya.Region(top.begin_shapes_rec(index))
                violations = region.space_check(distance)
                count += violations.count()
                if violations.count() > 0:
                    box = violations.bbox()
                    boxes.append(
                        [
                            float(box.left) * dbu,
                            float(box.bottom) * dbu,
                            float(box.right) * dbu,
                            float(box.top) * dbu,
                        ]
                    )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if count == 0 else "fail",
                    "count": count,
                    "violation_boxes": boxes,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_area":
            violations = []
            for index in selected:
                info = layout.get_info(index)
                region = pya.Region(top.begin_shapes_rec(index))
                for polygon in region.each():
                    area = float(polygon.area()) * dbu * dbu
                    if area + 1e-12 < value:
                        box = polygon.bbox()
                        violations.append(
                            {
                                "layer": int(info.layer),
                                "datatype": int(info.datatype),
                                "area": area,
                                "bounding_box": [
                                    float(box.left) * dbu,
                                    float(box.bottom) * dbu,
                                    float(box.right) * dbu,
                                    float(box.top) * dbu,
                                ],
                            }
                        )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if not violations else "fail",
                    "violations": violations,
                    "engine": "klayout",
                }
            )
        elif rule_type in {"min_enclosure", "via_enclosure"}:
            other_requested = [
                key
                for key in (
                    _layer_key(item) for item in rule.get("other_layers", [])
                )
                if key is not None
            ]
            other_missing = [
                key for key in other_requested if key not in layer_indices
            ]
            if not other_requested or other_missing:
                results.append(
                    {
                        "name": name,
                        "type": rule_type,
                        "value": value,
                        "status": "unsupported",
                        "reason": "enclosure requires valid other_layers",
                        "missing_layers": [list(key) for key in other_missing],
                        "engine": "klayout",
                    }
                )
                continue
            other_region = pya.Region()
            for key in other_requested:
                other_region += pya.Region(
                    top.begin_shapes_rec(layer_indices[key])
                )
            distance = int(round(value / dbu))
            count = 0
            boxes = []
            for index in selected:
                region = pya.Region(top.begin_shapes_rec(index))
                violations = region.enclosing_check(other_region, distance)
                count += violations.count()
                if violations.count() > 0:
                    box = violations.bbox()
                    boxes.append(
                        [
                            float(box.left) * dbu,
                            float(box.bottom) * dbu,
                            float(box.right) * dbu,
                            float(box.top) * dbu,
                        ]
                    )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "other_layers": [list(key) for key in other_requested],
                    "status": "pass" if count == 0 else "fail",
                    "count": count,
                    "violation_boxes": boxes,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_via_count":
            region = pya.Region()
            for index in selected:
                region += pya.Region(top.begin_shapes_rec(index))
            count = region.merged().count()
            passed = count >= value
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if passed else "fail",
                    "count": count,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_via_per_metal":
            other_requested = [
                key
                for key in (
                    _layer_key(item) for item in rule.get("other_layers", [])
                )
                if key is not None
            ]
            other_missing = [
                key for key in other_requested if key not in layer_indices
            ]
            if not other_requested or other_missing:
                results.append(
                    {
                        "name": name,
                        "type": rule_type,
                        "value": value,
                        "status": "unsupported",
                        "reason": "via array check requires valid other_layers",
                        "missing_layers": [list(key) for key in other_missing],
                        "engine": "klayout",
                    }
                )
                continue
            metal_region = pya.Region()
            for index in selected:
                metal_region += pya.Region(top.begin_shapes_rec(index))
            via_region = pya.Region()
            for key in other_requested:
                via_region += pya.Region(top.begin_shapes_rec(layer_indices[key]))
            violations = []
            for polygon in metal_region.each():
                count = (via_region & pya.Region(polygon)).merged().count()
                if count < value:
                    box = polygon.bbox()
                    violations.append(
                        {
                            "metal_bounding_box": [
                                float(box.left) * dbu,
                                float(box.bottom) * dbu,
                                float(box.right) * dbu,
                                float(box.top) * dbu,
                            ],
                            "via_count": count,
                        }
                    )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "other_layers": [list(key) for key in other_requested],
                    "status": "pass" if not violations else "fail",
                    "metal_count": metal_region.count(),
                    "violations": violations,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_hole":
            region = pya.Region()
            for index in selected:
                region += pya.Region(top.begin_shapes_rec(index))
            holes = region.holes()
            distance = int(round(value / dbu))
            violations = holes.width_check(distance)
            count = violations.count()
            boxes = []
            if count > 0:
                box = violations.bbox()
                boxes.append(
                    [
                        float(box.left) * dbu,
                        float(box.bottom) * dbu,
                        float(box.right) * dbu,
                        float(box.top) * dbu,
                    ]
                )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if count == 0 else "fail",
                    "hole_count": holes.count(),
                    "count": count,
                    "violation_boxes": boxes,
                    "engine": "klayout",
                }
            )
        elif rule_type == "min_hole_space":
            region = pya.Region()
            for index in selected:
                region += pya.Region(top.begin_shapes_rec(index))
            holes = region.holes()
            distance = int(round(value / dbu))
            violations = holes.space_check(distance)
            count = violations.count()
            boxes = []
            if count > 0:
                box = violations.bbox()
                boxes.append(
                    [
                        float(box.left) * dbu,
                        float(box.bottom) * dbu,
                        float(box.right) * dbu,
                        float(box.top) * dbu,
                    ]
                )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if count == 0 else "fail",
                    "hole_count": holes.count(),
                    "count": count,
                    "violation_boxes": boxes,
                    "engine": "klayout",
                }
            )
        elif rule_type == "antenna_ratio":
            other_requested = [
                key
                for key in (
                    _layer_key(item) for item in rule.get("other_layers", [])
                )
                if key is not None
            ]
            other_missing = [
                key for key in other_requested if key not in layer_indices
            ]
            if not other_requested or other_missing:
                results.append(
                    {
                        "name": name,
                        "type": rule_type,
                        "value": value,
                        "status": "unsupported",
                        "reason": "antenna ratio requires valid other_layers",
                        "missing_layers": [list(key) for key in other_missing],
                        "engine": "klayout",
                    }
                )
                continue
            metal_region = pya.Region()
            for index in selected:
                metal_region += pya.Region(top.begin_shapes_rec(index))
            other_region = pya.Region()
            for key in other_requested:
                other_region += pya.Region(top.begin_shapes_rec(layer_indices[key]))
            metal_area = float(metal_region.area()) * dbu * dbu
            other_area = float(other_region.area()) * dbu * dbu
            if other_area <= 0:
                results.append(
                    {
                        "name": name,
                        "type": rule_type,
                        "value": value,
                        "status": "unsupported",
                        "reason": "other_layers have zero area",
                        "engine": "klayout",
                    }
                )
                continue
            ratio = metal_area / other_area
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if ratio <= value else "fail",
                    "ratio": ratio,
                    "metal_area": metal_area,
                    "other_area": other_area,
                    "method": "area_ratio_proxy",
                    "note": "面积比代理，不等同于连通性天线检查；正式签认需天线引擎",
                    "engine": "klayout",
                }
            )
        elif rule_type in {"min_density", "max_density"}:
            region = pya.Region()
            for index in selected:
                region += pya.Region(top.begin_shapes_rec(index))
            area = float(region.area()) * dbu * dbu
            box = region.bbox()
            window = rule.get("window")
            step = rule.get("step")
            if window is not None and step is not None:
                try:
                    window = float(window)
                    step = float(step)
                except (TypeError, ValueError):
                    results.append(
                        {
                            "name": name,
                            "type": rule_type,
                            "status": "unsupported",
                            "reason": "window/step must be numeric",
                            "engine": "klayout",
                        }
                    )
                    continue
                if window <= 0 or step <= 0:
                    results.append(
                        {
                            "name": name,
                            "type": rule_type,
                            "status": "unsupported",
                            "reason": "window/step must be positive",
                            "engine": "klayout",
                        }
                    )
                    continue
                if box.empty():
                    densities = [0.0]
                    violation_windows = []
                    window_count = 1
                else:
                    window_dbu = max(1, int(round(window / dbu)))
                    step_dbu = max(1, int(round(step / dbu)))

                    def positions(low: int, high: int) -> list[int]:
                        if high - low <= window_dbu:
                            return [low]
                        values = []
                        current = low
                        while current + window_dbu <= high:
                            values.append(current)
                            current += step_dbu
                        if not values or values[-1] + window_dbu < high:
                            values.append(max(low, high - window_dbu))
                        return values

                    xs = positions(box.left, box.right)
                    ys = positions(box.bottom, box.top)
                    if len(xs) * len(ys) > 10000:
                        results.append(
                            {
                                "name": name,
                                "type": rule_type,
                                "status": "unsupported",
                                "reason": "too many density windows",
                                "engine": "klayout",
                            }
                        )
                        continue
                    window_area = (window_dbu * dbu) ** 2
                    densities = []
                    violation_windows = []
                    for x in xs:
                        for y in ys:
                            window_region = pya.Region(
                                pya.Box(
                                    x,
                                    y,
                                    x + window_dbu,
                                    y + window_dbu,
                                )
                            )
                            clipped = region & window_region
                            window_actual_area = float(clipped.area()) * dbu * dbu
                            density = (
                                window_actual_area / window_area
                                if window_area > 0
                                else 0.0
                            )
                            densities.append(density)
                            bad = (
                                density < value
                                if rule_type == "min_density"
                                else density > value
                            )
                            if bad and len(violation_windows) < 50:
                                violation_windows.append(
                                    {
                                        "bounding_box": [
                                            x * dbu,
                                            y * dbu,
                                            (x + window_dbu) * dbu,
                                            (y + window_dbu) * dbu,
                                        ],
                                        "density": density,
                                        "area": window_actual_area,
                                    }
                                )
                    window_count = len(densities)
                passed = not violation_windows
                results.append(
                    {
                        "name": name,
                        "type": rule_type,
                        "value": value,
                        "status": "pass" if passed else "fail",
                        "density_min": min(densities) if densities else 0.0,
                        "density_max": max(densities) if densities else 0.0,
                        "window_count": window_count,
                        "window": window,
                        "step": step,
                        "violations": violation_windows,
                        "engine": "klayout",
                    }
                )
                continue
            bbox_area = (
                float(box.width()) * dbu * float(box.height()) * dbu
                if not box.empty()
                else 0.0
            )
            density = area / bbox_area if bbox_area > 0 else 0.0
            if rule_type == "min_density":
                passed = density >= value
            else:
                passed = density <= value
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if passed else "fail",
                    "density": density,
                    "area": area,
                    "bounding_box": (
                        [
                            float(box.left) * dbu,
                            float(box.bottom) * dbu,
                            float(box.right) * dbu,
                            float(box.top) * dbu,
                        ]
                        if not box.empty()
                        else None
                    ),
                    "engine": "klayout",
                }
            )
        else:
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "status": "unsupported",
                    "reason": "unsupported rule type",
                    "engine": "klayout",
                }
            )

    if any(item["status"] == "unsupported" for item in results):
        status = "blocked"
    elif any(item["status"] == "fail" for item in results):
        status = "fail"
    else:
        status = "pass"
    return {
        "status": status,
        "passed": status == "pass",
        "engine": "klayout",
        "units": {
            "dbu_meters": dbu,
            "topcell": top.name,
        },
        "rules": results,
    }


def _check_gdstk(path: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    import gdstk

    library = gdstk.read_gds(path)
    polygons = [polygon for cell in library.cells for polygon in cell.polygons]
    results: list[dict[str, Any]] = []
    for rule in rules:
        name = str(rule.get("name") or rule.get("type") or "rule")
        rule_type = str(rule.get("type") or "")
        try:
            value = float(rule.get("value"))
        except (TypeError, ValueError):
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "status": "unsupported",
                    "reason": "rule value is not numeric",
                    "engine": "gdstk",
                }
            )
            continue
        layer_keys = {
            key for key in (_layer_key(item) for item in rule.get("layers", []))
            if key is not None
        }
        selected = [
            polygon
            for polygon in polygons
            if not layer_keys
            or (int(polygon.layer), int(polygon.datatype)) in layer_keys
        ]
        if rule_type == "min_area":
            violations = []
            for polygon in selected:
                area = float(polygon.area())
                if area + 1e-12 < value:
                    box = polygon.bounding_box()
                    violations.append(
                        {
                            "layer": int(polygon.layer),
                            "datatype": int(polygon.datatype),
                            "area": area,
                            "bounding_box": [
                                [float(box[0][0]), float(box[0][1])],
                                [float(box[1][0]), float(box[1][1])],
                            ],
                        }
                    )
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "value": value,
                    "status": "pass" if not violations else "fail",
                    "violations": violations,
                    "engine": "gdstk",
                }
            )
        else:
            results.append(
                {
                    "name": name,
                    "type": rule_type,
                    "status": "unsupported",
                    "reason": "width/spacing requires KLayout or a DRC engine",
                    "engine": "gdstk",
                }
            )

    if any(item["status"] == "unsupported" for item in results):
        status = "blocked"
    elif any(item["status"] == "fail" for item in results):
        status = "fail"
    else:
        status = "pass"
    return {
        "status": status,
        "passed": status == "pass",
        "engine": "gdstk",
        "units": {
            "user_unit_meters": float(library.unit),
            "precision_meters": float(library.precision),
        },
        "rules": results,
    }


def check_gds(data: bytes, rules: list[dict[str, Any]]) -> dict[str, Any]:
    path = _temp_path(data)
    try:
        try:
            import klayout.db  # noqa: F401

            return _check_klayout(path, rules)
        except ImportError:
            return _check_gdstk(path, rules)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
