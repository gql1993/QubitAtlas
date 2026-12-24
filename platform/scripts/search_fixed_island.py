"""Single-coordinate trial on the four-conductor teaching coupon. No DB writes.

Keep the actual coupon frame, three other electrodes, pin coordinates and four
Q1 tip positions fixed. Vary the two arm widths together, then re-read every
trial GDS at database precision. No claim of a fabricated port or process.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import tempfile

import gdstk
from klayout import db
import numpy as np

from app.v2 import design_analysis, field_accuracy, field_energy, field_geometry, field_solver, field_study
from app.v2.device_solver import digest
from scripts.check_layout_network import Network, audit
from scripts.check_qubit_field import read, require, verify


def resize(points, pct):
    if not 60 <= pct <= 135:
        raise ValueError("Scale outside coupon limits")
    original = np.asarray(points, dtype=float)
    require(original.shape == (12,2), "Expected a 12-vertex cross")
    modified = original.copy()
    for axis in (0,1):
        x = original[:,axis]
        unique, counts = np.unique(x, return_counts=True)
        require(counts.tolist()==[2,4,4,2], "Expected simple cross")
        _, lo, hi, _ = unique
        center = (lo+hi)*.5
        arms = (x==lo) | (x==hi)
        modified[arms,axis] = center+(x[arms]-center)*pct/100.
    return modified.round(3)


def candidate(raw, study, pct):
    geom = study["geometry"]
    require(geom["topcell"]=="SQ01_SCALE_TRIAL" and geom["layers"]==field_geometry.A01_LAYERS,
            "Only SQ01_SCALE_TRIAL is supported")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"coupon.gds"
        path.write_bytes(raw)
        layout = gdstk.read_gds(str(path),unit=1e-6)
        top = layout.top_level()[0]
        require(len(layout.cells)==1 and not top.references and not top.paths, "Flat trial polygons required")
        selected = [poly for poly in top.polygons if [poly.layer,poly.datatype]==geom["layers"]["q1"]]
        require(len(selected)==1 and len(top.polygons)==4,"Unexpected trial GDS contents")
        poly = selected[0]
        points = resize(poly.points, pct)
        top.remove(poly)
        top.add(gdstk.Polygon(points, layer=poly.layer, datatype=poly.datatype))
        layout.write_gds(str(path),timestamp=datetime(2026,12,13))
        encoded = path.read_bytes()

    check = db.Layout()
    check.read_bytes(encoded)
    src = {k:deepcopy(geom[k]) for k in ("source","topcell","layers")}
    src.update(gds_sha256=sha256(encoded).hexdigest(),status="synthetic",warnings=[
        "只改单一岛臂宽度的合成试件，不含实物引脚、贯通读出或 Z 线。未通过生产工艺核对。"])
    shape = field_geometry._extract(check,None,src)
    for k in ("r1","xy","ground"):
        require(shape["polygons_um"][k]==geom["polygons_um"][k],f"{k} moved")
    require(shape["side_um"]==geom["side_um"] and shape["origin_um"]==geom["origin_um"], "Frame moved")
    require(np.allclose(sorted(shape["polygons_um"]["q1"][0]), sorted(points.tolist()), rtol=0., atol=1.e-7),
            "GDS Q1 readback mismatch")
    return encoded,shape


def _screen(shape, settings, n):
    mask = field_geometry.rasterize(shape,n)
    matrix = field_solver.solve(mask,shape["side_um"],settings["medium"])["matrix_ff"]
    energy = field_energy.predict(matrix, settings["circuit"])
    require(energy["status"]=="predicted", "Spectrum unavailable at this trial")
    return {"grid":n,"mask_sha256":sha256(mask.tobytes()).hexdigest(),
            "capacitance_ff":energy["capacitance_ff"],"f01_ghz":energy["spectrum"]["f01_ghz"],
            "alpha_mhz":energy["spectrum"]["anharmonicity_mhz"], "inputs":energy["inputs"]}


def search(raw, study, spec, frequency, window, out):
    require(1. <= frequency <= 10 and 1.e-6 <= window <= 1000, "Check target and window")
    source_rules = audit(raw,spec,study)
    require(not source_rules["findings"],"Invalid source pin/geometry checks")
    settings = study["request"]

    def passes(point):
        return abs(point["f01_ghz"]-frequency)*1000 <= window and -300<=point["alpha_mhz"]<=-250

    trials = []
    for pct in (80,85,90,95,100,105,110):
        gds, shape = candidate(raw,study,pct)
        rules = audit(gds,spec)
        point = _screen(shape,settings,512)
        trials.append({**point,"arm_percent":pct,"gds_sha256":shape["gds_sha256"],
                       "issues":rules["findings"],"nominal_ok":bool(passes(point) and not rules["findings"])})
    valid = [r for r in trials if not r["issues"]]
    require(bool(valid),"No geometrically usable trial")
    # Choose on the search grid only. A tied mask should not force maximum deformation.
    best = min(valid,key=lambda r:(not r["nominal_ok"], abs(r["f01_ghz"]-frequency), abs(r["arm_percent"]-100)))
    pct = best["arm_percent"]
    gds, shape = candidate(raw,study,pct)
    alternate = {**settings,"grid":768,"geometry":{**settings["geometry"],
                 "file_id":"TRIAL-ONLY","sha256":shape["gds_sha256"]}}
    fresh = field_study.assemble(shape,alternate)
    check = audit(gds,spec,fresh)
    y = fresh["energy"]["spectrum"]
    validation = {"grid":768,"f01_ghz":y["f01_ghz"],"alpha_mhz":y["anharmonicity_mhz"],
                  "capacitance_ff":fresh["energy"]["capacitance_ff"]}
    corners = []
    for width in (-2,2):
        corner_gds, variant = candidate(raw,study,pct+width)
        issues = audit(corner_gds,spec)["findings"]
        base = _screen(variant,settings,768)
        for da,db in product((-.2,.2),repeat=2):
            values = {**base["inputs"], "ic1_na":base["inputs"]["ic1_na"]+da,
                      "ic2_na":base["inputs"]["ic2_na"]+db}
            require(all(design_analysis.LIMITS[k][0]<=v<=design_analysis.LIMITS[k][1] for k,v in values.items()),
                    "Corner outside spectrum domain")
            spectrum = design_analysis.spectrum(values)
            row = {"arm_percent":pct+width,"inputs":values, "mask_sha256":base["mask_sha256"],
                   "gds_sha256":variant["gds_sha256"], "f01_ghz":spectrum["f01_ghz"],
                   "alpha_mhz":spectrum["anharmonicity_mhz"],"issues":issues}
            corners.append({**row,"ok":bool(passes(row) and not issues)})
    reasons = []
    if not best["nominal_ok"]:
        reasons.append("没有标称点同时满足试算窗口与试件规则，输出最接近的几何供排查")
    if check["findings"] or not passes(validation):
        reasons.append("独立网格或重新读回的几何未通过试算条件")
    if any(not row["ok"] for row in corners):
        reasons.append("存在超出试算窗口或规则的扰动角落")
    distinct_masks = len({row["mask_sha256"] for row in corners})
    if distinct_masks < 2:
        reasons.append("两档宽度角落在复核网格中投影相同，宽度扰动不可分辨。需加密网格或采用保形边界。")
    accuracy = field_accuracy.evaluate(shape,alternate,field_accuracy.Budget().model_dump(),fresh["sha256"])
    if accuracy["reasons"]:
        reasons.append("精度复核超出试算预算，请查看 accuracy.json")
    result = {"schema":"sq01-fixed-island-v1","source_sha256":study["sha256"],
              "target_ghz":frequency,"window_mhz":window,"alpha_range_mhz":[-300,-250],
              "trials":trials, "selected":best, "validation":validation,"corners":corners,
              "corner_budget":{"arm_percentage_points":2,"ic_na":.2},
              "candidate_report_sha256":fresh["sha256"],"pin_check_sha256":check["sha256"],
              "accuracy_sha256":accuracy["sha256"], "distinct_width_masks":distinct_masks,
              "status":"exploratory" if reasons else "within_trial_windows","reasons":reasons,
              "scope":"Only four-metal coupon, assumed limits. No production ports, full readout, yield or fabrication approval."}
    out.mkdir(exist_ok=False, parents=True)
    (out/"candidate.gds").write_bytes(gds)
    result["sha256"]=digest(result)
    for name, record in (("candidate",fresh),("pin-check",check),("search",result),("accuracy",accuracy)):
        (out/(name+".json")).write_text(json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    print(verify(out/"candidate.json"))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds",type=Path)
    parser.add_argument("field",type=Path)
    parser.add_argument("--rules",type=Path,default=Path(__file__).with_name("sq01-trial-pins.json"))
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--frequency-ghz",type=float,default=5.1)
    parser.add_argument("--window-mhz",type=float,default=100.)
    args = parser.parse_args()
    result = search(args.gds.read_bytes(),read(args.field),Network.model_validate_json(args.rules.read_bytes()),
                    args.frequency_ghz,args.window_mhz,args.out)
    print(result["status"],result["selected"]["arm_percent"],result["validation"],result["reasons"])
