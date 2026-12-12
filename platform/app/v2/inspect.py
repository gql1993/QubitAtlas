"""Inspect delivered design files without pretending to be a geometry editor.

DXF and GDS are parsed for units, layers, top cells and extents. DWG is
reported as unsupported because parsing it requires ODA or an authorized CAD
engine; the caller must supply a DWG/DXF export or perform manual checks.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any


DXF_UNITS = {
    0: "unitless",
    1: "in",
    2: "ft",
    3: "mi",
    4: "mm",
    5: "cm",
    6: "m",
    7: "km",
    8: "uin",
    9: "mil",
    10: "yd",
    11: "angstrom",
    12: "nm",
    13: "um",
    14: "dm",
    15: "dam",
    16: "hm",
    17: "gm",
}

GDS_UNITS = {
    1.0: "m",
    1e-3: "mm",
    1e-6: "um",
    1e-9: "nm",
}


def _temp_path(data: bytes, *, suffix: str) -> str:
    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.flush()
    finally:
        handle.close()
    return path


def inspect_dxf(data: bytes) -> dict[str, Any]:
    import ezdxf

    # ``ezdxf.read`` on decoded text mis-detects modern/encoded DXF files and
    # can return an empty R12 modelspace. Let ezdxf's file reader handle the
    # encoding by writing the exact uploaded bytes to a temporary file.
    path = _temp_path(data, suffix=".dxf")
    try:
        try:
            document = ezdxf.readfile(path)
        except (ezdxf.DXFStructureError, IOError, OSError) as exc:
            raise ValueError("DXF cannot be parsed") from exc
        auditor = document.audit()
        units_code = int(document.header.get("$INSUNITS", 0) or 0)
        extmin = document.header.get("$EXTMIN")
        extmax = document.header.get("$EXTMAX")
        if (
            extmin is None
            or extmax is None
            or float(extmin[0]) > float(extmax[0])
        ):
            try:
                from ezdxf import bbox

                box = bbox.extents(document.modelspace())
                if box.has_data:
                    extmin, extmax = box.extmin, box.extmax
            except Exception:  # valid header extents are optional
                pass
    finally:
        os.unlink(path)

    def vector(value):
        if value is None:
            return None
        try:
            return [float(value[0]), float(value[1]), float(value[2])]
        except (TypeError, IndexError, ValueError):
            return None

    return {
        "format": "dxf",
        "status": "parsed",
        "units": {
            "code": units_code,
            "name": DXF_UNITS.get(units_code, f"insunits:{units_code}"),
        },
        "layers": sorted(layer.dxf.name for layer in document.layers),
        "entity_count": len(document.modelspace()),
        "block_count": len(document.blocks),
        "extents": {"min": vector(extmin), "max": vector(extmax)},
        "audit": {
            "errors": len(auditor.errors),
            "fixes": len(auditor.fixes),
        },
    }


def inspect_gds(data: bytes) -> dict[str, Any]:
    import gdstk

    handle = tempfile.NamedTemporaryFile(suffix=".gds", delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.close()
        library = gdstk.read_gds(path)
    except Exception as exc:  # gdstk raises RuntimeError/ValueError
        raise ValueError("GDS cannot be parsed") from exc
    finally:
        handle.close()
        try:
            os.unlink(path)
        except OSError:
            pass

    topcells = [cell.name for cell in library.top_level()]
    layers: set[tuple[int, int]] = set()
    boxes: list[tuple[tuple[float, float], tuple[float, float]]] = []
    labels: list[dict[str, Any]] = []
    polygon_count = 0
    for cell in library.cells:
        for polygon in cell.polygons:
            polygon_count += 1
            layers.add((int(polygon.layer), int(polygon.datatype)))
        for label in cell.labels:
            labels.append(
                {
                    "text": str(label.text),
                    "cell": cell.name,
                    "position": [
                        float(label.origin[0]),
                        float(label.origin[1]),
                    ],
                    "layer": int(label.layer),
                    "texttype": int(label.texttype),
                }
            )
        box = cell.bounding_box()
        if box is not None:
            boxes.append(box)

    if boxes:
        xs = [point[0] for box in boxes for point in box]
        ys = [point[1] for box in boxes for point in box]
        bounding_box = [[min(xs), min(ys)], [max(xs), max(ys)]]
    else:
        bounding_box = None

    unit = float(library.unit)
    return {
        "format": "gds",
        "status": "parsed",
        "name": library.name,
        "units": {
            "meters": unit,
            "name": GDS_UNITS.get(unit, f"meters:{unit}"),
        },
        "precision": float(library.precision),
        "topcells": topcells,
        "layers": [[layer, datatype] for layer, datatype in sorted(layers)],
        "polygon_count": polygon_count,
        "labels": labels,
        "bounding_box": bounding_box,
    }


def inspect_gds_port_shapes(
    data: bytes, layer: int, datatype: int = 0, edge_tolerance: float = 0.01
) -> dict[str, Any]:
    import gdstk

    handle = tempfile.NamedTemporaryFile(suffix=".gds", delete=False)
    path = handle.name
    try:
        handle.write(data)
        handle.close()
        library = gdstk.read_gds(path)
    except Exception as exc:
        raise ValueError("GDS cannot be parsed for port shapes") from exc
    finally:
        handle.close()
        try:
            os.unlink(path)
        except OSError:
            pass

    shapes = []
    for cell in library.cells:
        cell_box = cell.bounding_box()
        for polygon in cell.polygons:
            if int(polygon.layer) != int(layer):
                continue
            if int(polygon.datatype) != int(datatype):
                continue
            box = polygon.bounding_box()
            if box is None:
                continue
            side = "unknown"
            normal = [0.0, 0.0]
            if cell_box is not None:
                distances = {
                    "left": float(box[0][0]) - float(cell_box[0][0]),
                    "right": float(cell_box[1][0]) - float(box[1][0]),
                    "bottom": float(box[0][1]) - float(cell_box[0][1]),
                    "top": float(cell_box[1][1]) - float(box[1][1]),
                }
                side = min(distances, key=distances.get)
                if distances[side] > edge_tolerance:
                    side = "internal"
                normal = {
                    "left": [-1.0, 0.0],
                    "right": [1.0, 0.0],
                    "bottom": [0.0, -1.0],
                    "top": [0.0, 1.0],
                    "internal": [0.0, 0.0],
                }[side]
            shapes.append(
                {
                    "cell": cell.name,
                    "bounding_box": [
                        [float(box[0][0]), float(box[0][1])],
                        [float(box[1][0]), float(box[1][1])],
                    ],
                    "center": [
                        (float(box[0][0]) + float(box[1][0])) / 2.0,
                        (float(box[0][1]) + float(box[1][1])) / 2.0,
                    ],
                    "area": float(polygon.area()),
                    "side": side,
                    "normal": normal,
                }
            )
    return {
        "format": "gds",
        "layer": [int(layer), int(datatype)],
        "shapes": shapes,
    }


def inspect_file(data: bytes, filename: str) -> dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".dxf":
        return inspect_dxf(data)
    if suffix in {".gds", ".gdsii"}:
        return inspect_gds(data)
    if suffix == ".dwg":
        return {
            "format": "dwg",
            "status": "unsupported",
            "reason": "DWG parsing requires ODA or an authorized CAD engine; "
            "provide a DXF export or verify manually.",
        }
    return {
        "format": suffix.lstrip(".") or "unknown",
        "status": "skipped",
        "reason": "no inspector for this file type",
    }
