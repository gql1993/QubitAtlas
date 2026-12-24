"""Recheck the local CAD qualification kit without an HTTP service or MCP host."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

from klayout import db

from app.v2.cad_exchange import MAX_DXF_BYTES, compare_dxf
from scripts import sq01_geometry as geo


BASE = "SQ01-A01-PLAN.dxf"
STREAM = "SQ01-A01-CONCEPT.gds"
TRIAL = "SQ01-A01-TRIAL-GAP-160um"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_pair(dxf, gds, gap, directory):
    plan, stream = directory / "plan.dxf", directory / "plan.gds"
    plan.write_bytes(dxf)
    stream.write_bytes(gds)
    checks = geo.verify(geo.geometry({"r1_q1_gap_um": gap}), stream, plan)
    layout = db.Layout()
    layout.read_bytes(gds)
    r1, q1 = (db.Region(layout.top_cell().begin_shapes_rec(layout.find_layer(n, 0))).merged()
              for n in (904, 905))
    # Binary search the first distance at which KLayout reports a separation violation.
    lo, hi = 0, 1_000_000
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if r1.separation_check(q1, mid).is_empty():
            lo = mid
        else:
            hi = mid
    require(lo == gap * 1000, f"实测图形间距 {lo} nm 与预期 {gap} µm 不符")
    return {"gap_nm": lo, "equal_layers": checks["checked_layers"], "ports": checks["ports_checked"]}


def replay(folder, returned=None, target=130):
    if not __debug__:
        raise RuntimeError("请在未开启 Python 优化的环境复算")
    record = json.loads((folder / "MCP-check.json").read_bytes())
    trial = record["trial"]
    original = (folder / BASE).read_bytes()
    stream = (folder / STREAM).read_bytes()
    archive = folder / (TRIAL + ".zip")
    require(sha256(original).hexdigest() == trial["reference_sha256"] == record["roundtrip"]["reference_sha256"]
            and sha256(stream).hexdigest() == trial["reference_gds_sha256"]
            and sha256(archive.read_bytes()).hexdigest() == trial["trial_id"], "输入文件与 MCP 记录摘要不同")
    with ZipFile(archive) as z:
        require(sum(i.file_size for i in z.infolist()) <= MAX_DXF_BYTES, "试改包展开后超限")
        report = json.loads(z.read("report.json"))
        require(report == {k: v for k, v in trial.items() if k not in ("filename", "trial_id")},
                "包内报告与 MCP 记录不同")
        for suffix in (".dxf", ".gds", ".lyp"):
            name = TRIAL + suffix
            require(sha256(z.read(name)).hexdigest() == report["sha256"][name], f"摘要不同 {name}")
        changed, gds = z.read(TRIAL + ".dxf"), z.read(TRIAL + ".gds")
    with tempfile.TemporaryDirectory() as tmp:
        result = {"baseline": verify_pair(original, stream, 130, Path(tmp)),
                  "trial": verify_pair(changed, gds, 160, Path(tmp))}
    compared = compare_dxf(original, changed)
    differences = [layer for layer in compared["layers"] if not layer["match"]]
    require(compared["status"] == "changed" and differences == report["layer_differences"] ==
            [{"layer": "D904_R1", "match": False, "xor_um2": 81480.0}]
            and all(compared[k] for k in ("dimensions_preserved", "blocks_preserved", "ports_preserved")),
            "未复现预期 R1 层变化或标注、块、端口发生变化")
    result["differences"] = differences
    if returned:
        with returned.open("rb") as f:
            raw = f.read(MAX_DXF_BYTES + 1)
        require(0 < len(raw) <= MAX_DXF_BYTES, "回传 DXF 为空或超过 2 MiB")
        result["target_gap_um"] = target
        result["returned_sha256"] = sha256(raw).hexdigest()
        result["comparison"] = compare_dxf(original if target == 130 else changed, raw)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--return-dxf", type=Path)
    parser.add_argument("--target", type=int, choices=(130, 160), default=130)
    args = parser.parse_args()
    try:
        data = replay(args.folder, args.return_dxf, args.target)
    except (AssertionError, ValueError, KeyError, OSError, RuntimeError) as exc:
        parser.exit(2, f"复算失败 {exc}\n")
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if args.return_dxf and data["comparison"]["status"] != "match":
        raise SystemExit(1)
