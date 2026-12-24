"""Audit an SQ-01 scale trial with Python 3.11+ and the klayout package.

    python check_trial_gds.py trial.gds trial.json A01-25.json 0.1

Read only. Both field reports must be original JSON exports. Hashes establish
consistency with those inputs. Source provenance requires a trusted A01 report.
"""
import argparse
from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path

from klayout import db


TRIAL = "SQ01_SCALE_TRIAL"
SOURCE = "SQ01_DRAFT_A01_NOT_MASK"
LAYERS = {"q1": [905, 0], "r1": [904, 0], "xy": [902, 0], "ground": [909, 0]}
DBU_UM = 0.001


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(items):
    result = dict(items)
    require(len(items) == len(result), "Duplicate JSON key")
    return result


def report(path, top):
    doc = json.loads(path.read_bytes(), object_pairs_hook=unique_keys)
    expected = doc.pop("sha256")
    canonical = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    require(sha256(canonical.encode()).hexdigest() == expected, f"{path.name} SHA-256 mismatch")
    shape = doc["geometry"]
    request = doc["request"]["geometry"]
    require(doc["request"]["project_id"] == "PRJ-SQ01" and shape["topcell"] == top,
            f"{path.name} has an unexpected project or TOP")
    require(shape["unit"] == "µm" and abs(shape["dbu_um"]-DBU_UM) < 1e-15,
            f"{path.name} must use micrometres and a 1 nm database unit")
    require(shape["layers"] == LAYERS and set(shape["polygons_um"]) == set(LAYERS),
            f"{path.name} conductor mapping mismatch")
    if top == SOURCE:
        require(shape["source"] == request["source"] == "a01" and shape["revision"] == "A01"
                and shape["q1_arm_pct"] == request["q1_arm_pct"] == 25,
                "Expected an A01 field report with 25% Q1 arm widths")
    else:
        require(shape["source"] == request["source"] == "gds" and request["layers"] == LAYERS
                and request["sha256"] == shape["gds_sha256"] and request["file_id"] == shape["file_id"],
                "Trial request disagrees with the reported GDS")
    return shape


def nm(value):
    require(type(value) in (float, int) and abs(value) < 2**31*DBU_UM, "Invalid coordinate")
    scaled = value / DBU_UM
    require(abs(round(scaled) - scaled) < 1e-6, "Report vertex is off the 1 nm grid")
    return round(scaled)


def simple(polygon, key):
    require(polygon is not None and polygon.area2() > 0 and polygon.holes() == 0,
            f"{key} must be a nonempty, hole-free polygon")
    region = db.Region(polygon)
    region.min_coherence = True
    merged = region.merged()
    require(region.strange_polygon_check().is_empty() and merged.count() == 1
            and not next(merged.each()).holes(), f"{key} has an invalid contour")
    return merged


def contour(shape, key):
    rings = shape["polygons_um"][key]
    require(len(rings) == 1 and 3 <= len(rings[0]) <= 40000, f"{key} needs one contour")
    pts = [db.Point(nm(x), nm(y)) for x, y in rings[0]]
    return simple(db.Polygon(pts), key)


def trial_regions(raw):
    require(raw[:4] == b"\x00\x06\x00\x02", "Expected a GDSII stream")
    layout = db.Layout()
    layout.read_bytes(raw)
    require(abs(layout.dbu - DBU_UM) < 1e-15, "Trial GDS must use a 1 nm database unit")
    require(layout.cells() == 1 and len(layout.top_cells()) == 1 and layout.top_cell().name == TRIAL,
            f"Expected one flat cell named {TRIAL}")
    top = layout.top_cell()
    require(not any(top.each_inst()), "Trial GDS contains instances")
    mapping = {tuple(pair): key for key, pair in LAYERS.items()}
    regions = {}
    for index in layout.layer_indexes():
        info = layout.get_info(index)
        for item in top.shapes(index).each():
            if info.layer == 999 and item.is_text():
                continue
            key = mapping.get((info.layer, info.datatype))
            require(key is not None, f"Unexpected shape on {info.layer}/{info.datatype}")
            require(key not in regions and (item.is_polygon() or item.is_box()),
                    f"{key} must consist of one flat polygon")
            regions[key] = simple(item.polygon, key)
    require(set(regions) == set(LAYERS), "Missing trial conductor")
    for a, b in combinations(regions, 2):
        require(regions[a].interacting(regions[b]).is_empty(), f"{a} and {b} touch or overlap")
    return regions


def scale_error(source, actual, scale, key):
    # KLayout gives both hulls clockwise. Account for a cyclic change in the
    # starting vertex after quantization. Matching corresponding edges also
    # bounds the displacement between any two corresponding edge points.
    a = list(next(source.each()).each_point_hull())
    b = list(next(actual.each()).each_point_hull())
    require(len(a) == len(b), f"{key} vertex count changed during scaling")

    def error(p, q):
        return math.hypot(p.x*scale - q.x, p.y*scale - q.y)

    for start, point in enumerate(b):
        if error(a[0], point) <= 1.000001:
            peak = max(error(p, b[(start+i) % len(b)]) for i, p in enumerate(a))
            if peak <= 1.000001:
                return peak
    raise ValueError(f"{key} deviates by more than 1 nm from the origin-scaled A01 contour")


def verify(gds_path, trial_path, source_path, scale):
    require(math.isfinite(scale) and scale > 0, "Scale must be finite and positive")
    trial = report(trial_path, TRIAL)
    source = report(source_path, SOURCE)
    raw = gds_path.read_bytes()
    digest = sha256(raw).hexdigest()
    require(digest == trial["gds_sha256"], "Trial GDS SHA-256 mismatch")
    actual = trial_regions(raw)
    # Independently anchor the 25% cross to the A01 dimensions in micrometres.
    vertical = db.Region(db.Box(6145000, 3400000, 6355000, 6660000))
    horizontal = db.Region(db.Box(4480000, 4910000, 8020000, 5090000))
    peak = 0.
    for key in LAYERS:
        require((actual[key] ^ contour(trial, key)).is_empty(), f"{key} report/GDS XOR is nonempty")
        original = contour(source, key)
        if key == "q1":
            require((original ^ (vertical | horizontal)).is_empty(), "A01 Q1 does not match the 25% cross")
        peak = max(peak, scale_error(original, actual[key], scale, key))
    return (f"{gds_path.name} PASS, TOP={TRIAL}, DBU=1 nm, 4 conductors, empty report/GDS XOR, "
            f"scale={scale:g}, max vertex error={peak:.6g} nm, GDS SHA-256={digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("scale", type=float)
    args = parser.parse_args()
    try:
        print(verify(args.gds, args.trial, args.source, args.scale))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        parser.error(str(exc))
