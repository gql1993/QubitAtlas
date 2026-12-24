"""Compare sheet and extruded-metal electrostatics on the four-net SQ-01 scale trial.

python -m scripts.check_box_field scale-trial.gds trial-768.json --out NEW
The output is an independent experiment and never becomes an approved parameter.
"""
from hashlib import sha256
from pathlib import Path
import argparse
import csv
import json

import numpy as np

from app.v2 import box_field, field_geometry, field_energy, device_solver
from scripts import check_trial_gds as trial


def inputs(gds, report):
    doc = json.loads(report.read_bytes(), object_pairs_hook=trial.unique_keys)
    geometry = trial.report(report, trial.TRIAL)
    raw = gds.read_bytes()
    trial.require(sha256(raw).hexdigest() == geometry["gds_sha256"], "GDS digest mismatch")
    actual = trial.trial_regions(raw)
    for net in trial.LAYERS:
        trial.require((actual[net] ^ trial.contour(geometry,net)).is_empty(), net+" geometry mismatch")
    trial.require(doc["request"]["grid"]==768, "Select the 768 trial for the sheet reference")
    return doc


def cases(doc):
    for n in (384,512,768):
        shape, req = doc["geometry"],doc["request"]
        labels=field_geometry.rasterize(shape,n)
        key=sha256(labels.tobytes()).hexdigest()
        if n==768:
            trial.require(key==doc["mesh"]["mask_sha256"], "Reference raster mismatch")
        variants=[("periodic",0.,1),("grounded",0.,1),("insulated",0.,1),
                  ("grounded",.2,2),("periodic",.2,2)]
        if n==512:
            variants.extend([("grounded",.2,1),("grounded",.2,4),("grounded",1.,2)])
        for wall,t,m in variants:
            result=box_field.solve(labels,shape["side_um"],req["medium"],t,m,wall)
            if n==768 and not t and wall=="periodic":
                np.testing.assert_allclose(result["matrix_ff"],doc["matrix_ff"],rtol=1.e-8,atol=1.e-6)
            result.update(mask_sha256=key,energy=field_energy.predict(result["matrix_ff"],req["circuit"]),
                          area_um2={net:float(np.count_nonzero(labels==i)*result["pitch_um"]**2)
                                    for i,net in enumerate(("q1","r1","xy","ground"),1)})
            yield result


def summary(result):
    spec=result["energy"]["spectrum"]
    return {"grid":result["grid"],"wall":result["wall"],"metal_um":result["metal_um"],
            "z_planes":result["z_planes"], "pitch_um":result["pitch_um"],
            "capacitance_ff":result["energy"]["capacitance_ff"],
            "q1_r1_ff":-result["matrix_ff"][0][1], "q1_xy_ff":-result["matrix_ff"][0][2],
            "frequency_ghz":spec["f01_ghz"],"anharmonicity_mhz":spec["anharmonicity_mhz"],
            "reciprocity_ff":result["reciprocity_ff"],
            "max_energy_error_ff":max(i["energy_error_ff"] for i in result["excitations"])}


def run(gds, report, folder):
    doc=inputs(gds,report)
    if folder.exists():
        raise ValueError("请选择新的输出目录，保留先前结果")
    results=[]
    for result in cases(doc):
        results.append(result)
        row=summary(result)
        print(row["grid"],row["wall"],row["metal_um"],row["z_planes"],
              "%.7f fF %.8f GHz"%(row["capacitance_ff"],row["frequency_ghz"]),flush=True)
    data={"scope":"Electrostatic sensitivity only. Synthetic trial, unverified metal thickness and enclosure.",
          "assumptions":"Signal and ground metal extruded upward. Grounded bottom and lid at unchanged z.",
          "report_sha256":doc["sha256"],"gds_sha256":doc["geometry"]["gds_sha256"],
          "request":doc["request"],"version":box_field.VERSION,"rows":results}
    data["sha256"]=device_solver.digest(data)
    folder.mkdir(parents=True)
    (folder/"box.json").write_text(json.dumps(data,allow_nan=False,indent=2),encoding="utf8")
    with (folder/"box.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(summary(results[0])))
        writer.writeheader()
        writer.writerows(summary(r) for r in results)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds",type=Path)
    parser.add_argument("report",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    run(args.gds,args.report,args.out)
