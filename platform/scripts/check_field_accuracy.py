"""Offline review of a QubitAtlas field JSON. Run from platform/ with -m scripts.check_field_accuracy."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

from app.v2 import field_accuracy
from scripts.check_qubit_field import read, require


def run(source, budget, destination):
    report = read(source)
    settings = field_accuracy.FieldRequest.model_validate(report["request"]).model_dump(mode="json")
    result = field_accuracy.evaluate(report["geometry"], settings, budget.model_dump(), report["sha256"])
    base = result["baseline"]
    require(base["mask_sha256"] == report["mesh"]["mask_sha256"], "Mask mismatch")
    np.testing.assert_allclose(base["matrix_ff"], report["matrix_ff"], rtol=1e-8, atol=1e-6)
    np.testing.assert_allclose([base["f01_ghz"], base["capacitance_ff"]],
                               [report["energy"]["spectrum"]["f01_ghz"], report["energy"]["capacitance_ff"]],
                               rtol=1e-8, atol=1e-8)
    destination.mkdir(exist_ok=True, parents=True)
    data = destination / (source.stem + "-review.json")
    data.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    fields = ["test", "status", "grid", "side_um", "pitch_um", "capacitance_ff", "q1_r1_ff", "f01_ghz",
              "total_percent", "mutual_percent", "frequency_mhz", "max_matrix_delta_ff", "flags", "mask_sha256"]
    with data.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerow({**base, "test": "baseline"})
        for row in result["tests"]:
            writer.writerow({**row, **row.get("delta", {}), "flags": "/".join(row["flags"])})
    return {"file": str(data), "status": result["status"], "reasons": result["reasons"], "sha256": result["sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    for key, default in field_accuracy.Budget().model_dump().items():
        parser.add_argument("--"+key.replace("_", "-"), type=float, default=default)
    args = parser.parse_args()
    thresholds = field_accuracy.Budget.model_validate({k: vars(args)[k] for k in field_accuracy.Budget.model_fields})
    for path in args.reports:
        print(json.dumps(run(path, thresholds, args.out), ensure_ascii=False), flush=True)
