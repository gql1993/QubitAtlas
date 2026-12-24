"""Generate two synthetic mechanical STEP fixtures or check one returned file."""
import argparse
import hashlib
import io
from importlib.metadata import version
import json
import math
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


OUTPUT = Path(__file__).resolve().parents[2] / "output" / "CAD-interoperability" / "STEP"
XY = [(5, 5), (35, 5), (35, 25), (5, 25)]
EPS_MM = 1e-4
EPS_MM3 = 1e-3


def plate(height):
    shape = BRepPrimAPI_MakeBox(40, 30, height).Shape()
    for x, y in XY:
        axis = gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1))
        tool = BRepPrimAPI_MakeCylinder(axis, 2, height + 2).Shape()
        shape = BRepAlgoAPI_Cut(shape, tool).Shape()
    return shape


def elements(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return (box.GetXMin(), box.GetYMin(), box.GetZMin(),
            box.GetXMax(), box.GetYMax(), box.GetZMax())


def hole_walls(shape):
    # CAD systems may split one cylinder along its seam.
    holes = []
    for face in elements(shape, TopAbs_FACE):
        surface = BRepAdaptor_Surface(TopoDS.Face(face))
        if surface.GetType() != GeomAbs_Cylinder:
            continue
        cylinder = surface.Cylinder()
        axis = cylinder.Axis()
        if abs(axis.Direction().Z()) < 1 - 1e-10:
            continue
        p = axis.Location()
        key = (p.X(), p.Y(), 2 * cylinder.Radius())
        for other in holes:
            if math.dist(key, other) <= EPS_MM:
                break
        else:
            holes.append(key)
    return sorted(holes)


def export(path, height):
    writer = STEPControl_Writer()
    stream = io.BytesIO()
    if (writer.Transfer(plate(height), STEPControl_AsIs) != IFSelect_RetDone
            or writer.WriteStream(stream) != IFSelect_RetDone):
        raise ValueError("STEP export failed")
    path.write_bytes(stream.getvalue())


def check(path, height):
    raw = path.read_bytes()
    reader = STEPControl_Reader()
    if (reader.ReadStream("plate.step", io.BytesIO(raw)) != IFSelect_RetDone
            or not reader.TransferRoots()):
        raise ValueError("Cannot read solid")
    shape = reader.OneShape()
    bbox = bounds(shape)
    measured = volume(shape)
    expected = (40 * 30 - 16 * math.pi) * height
    walls = hole_walls(shape)
    checks = {
        "valid": BRepCheck_Analyzer(shape).IsValid(),
        "one_solid": len(list(elements(shape, TopAbs_SOLID))) == 1,
        "bounds": all(abs(a-b) <= EPS_MM for a, b in zip(bbox, (0, 0, 0, 40, 30, height))),
        "volume": abs(measured - expected) <= EPS_MM3,
        "cylinders": len(walls) == 4 and all(
            any(math.dist((x, y, 4), wall) <= EPS_MM for wall in walls) for x, y in XY),
    }
    diff = None
    if checks["valid"] and checks["one_solid"]:
        # Compare all material, including the full depth of the bores.
        common = BRepAlgoAPI_Common(shape, plate(height)).Shape()
        diff = abs(measured + expected - 2 * volume(common))
    checks["through_holes_and_shape"] = diff is not None and diff <= EPS_MM3
    return {
        "expected_height_mm": height, "sha256": hashlib.sha256(raw).hexdigest(),
        "bounds_mm": bbox, "holes_x_y_diameter_mm": walls, "volume_mm3": measured,
        "expected_volume_mm3": expected, "symmetric_difference_mm3": diff,
        "checks": checks, "passed": all(checks.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="Read-only check of an external STEP file")
    parser.add_argument("--thickness", type=int, choices=[5, 6])
    parser.add_argument("--output", type=Path, default=OUTPUT, help="Generation directory")
    args = parser.parse_args()
    if bool(args.check) != bool(args.thickness):
        parser.error("--check and --thickness must be used together")
    results = []
    if not args.check:
        args.output.mkdir(parents=True, exist_ok=True)
    for height in ([args.thickness] if args.check else [5, 6]):
        path = args.check or args.output / f"plate-{height}mm.step"
        try:
            if not args.check:
                export(path, height)
            result = check(path, height)
        except Exception as exc:
            result = {"expected_height_mm": height, "passed": False, "error": type(exc).__name__}
        if not args.check:
            result["file"] = path.name
        results.append(result)
    report = {
        "mode": "external" if args.check else "local_roundtrip",
        "cadquery-ocp-novtk": version("cadquery-ocp-novtk"),
        "tolerance_mm": EPS_MM, "tolerance_mm3": EPS_MM3,
        "results": results, "passed": all(r["passed"] for r in results),
    }
    data = json.dumps(report, indent=2, allow_nan=False)
    if not args.check:
        (args.output / "results.json").write_text(data + "\n", encoding="utf-8")
    print(data)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
