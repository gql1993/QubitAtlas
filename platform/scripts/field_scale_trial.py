"""Find an illustrative in-plane scale, then deliver and re-solve a trial GDS locally.

Run from platform/ with python -m scripts.field_scale_trial SOURCE DESIGN NEW_DIRECTORY
Inputs are a Q1 A01 field JSON and its linked parameter study with a feasible
candidate. Uses only temporary application storage. No project DB or network.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient
import gdstk
import numpy as np
from scipy.optimize import brentq

from app.v2 import device_solver, field_energy, field_geometry, field_solver
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from scripts.check_qubit_field import read, read_signed, require

TOP = "SQ01_SCALE_TRIAL"
PROJECT = {"project_id": "PRJ-SQ01"}


def stream(g, scale):
    layout = gdstk.Library(unit=1e-6, precision=1e-9)
    top = layout.new_cell(TOP)
    for key, rings in g["polygons_um"].items():
        layer, datatype = g["layers"][key]
        top.add(gdstk.Polygon(np.asarray(rings[0])*scale, layer=layer, datatype=datatype))
    top.add(gdstk.Label("SYNTHETIC SCALE TEST ONLY / NOT FOR FABRICATION", (0, 0), layer=999))
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"trial.gds"
        layout.write_gds(str(path), timestamp=datetime(2026, 12, 13), max_points=8190)
        return path.read_bytes()


def deliver(root, raw, config):
    app = create_v2_app(f"sqlite:///{(root/'trial.db').as_posix()}", data_dir=root)
    try:
        with app.state.sessions() as db:
            seed_golden_cases(db)
        with TestClient(app) as client:
            create = client.post("/v1/design-deliveries", json={
                **PROJECT, "object_id": "OBJ-CHIP", "name": "Synthetic scale trial only",
            })
            create.raise_for_status()
            upload = client.post(f"/v1/design-deliveries/{create.json()['id']}/revisions",
                data={"external_revision": "TRIAL-ONLY", "units": "um", "topcell": TOP},
                files={"files": ("scale-trial.gds", raw, "application/octet-stream")})
            upload.raise_for_status()
            info = client.get("/v1/device", params=PROJECT).json()["layouts"][0]
            config["geometry"].update(file_id=info["file_id"], sha256=info["sha256"])
            for grid in (512, 768):
                response = client.post("/v1/device/field", json={**config, "grid": grid})
                require(response.is_success, response.text[:400])
                yield grid, response.content
    finally:
        app.state.engine.dispose()


def run(source, design, output):
    base, study = read(source), read_signed(design)
    g, request = base["geometry"], base["request"]
    require(g["source"] == "a01" and g["layers"] == field_geometry.A01_LAYERS, "Need A01 geometry")
    require(study.get("field_reference_sha256") == base["sha256"]
            and study["inputs"] == base["energy"]["inputs"], "Use a linked design report")
    candidate = next((c for c in study["inverse"]["candidates"] if c["feasible"] and c["verified"]), None)
    require(candidate is not None, "No feasible verified candidate")
    chosen = candidate["inputs"].copy()
    target = chosen.pop("capacitance_ff")
    circuit = {**request["circuit"], **chosen}
    medium = request["medium"]
    # Mirror the imported GDS domain (1.4 times the bounding box), not the A01 die.
    points = np.vstack([v[0] for v in g["polygons_um"].values()])
    side = 1.4*np.ptp(points, axis=0).max()
    origin = (points.max(axis=0) + points.min(axis=0) - side)/2
    # Uniform planar scaling preserves the unrounded mask only. Keep z lengths fixed.
    mask = field_geometry.rasterize({**g, "side_um": side, "origin_um": origin}, 768)
    trace = []

    def residual(scale):
        matrix = field_solver.solve(mask, side*scale, medium)["matrix_ff"]
        energy = field_energy.predict(matrix, circuit)
        require(energy["status"] == "predicted", energy["reason"])
        s = energy["spectrum"]
        trace.append([scale, energy["capacitance_ff"], s["f01_ghz"], s["anharmonicity_mhz"]])
        return energy["capacitance_ff"] - target

    require(residual(.05)*residual(.45) <= 0, "Target outside the trial bracket")
    scale = round(brentq(residual, .05, .45, xtol=1.e-6), 6)
    raw = stream(g, scale)
    settings = {**PROJECT, "medium": medium, "circuit": circuit,
                "geometry": {"source": "gds", "layers": g["layers"]}}
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"PLATFORM_V2_AUTH_REQUIRED": "0"}):
        reports = dict(deliver(Path(temp), raw, settings))
    output.mkdir(parents=True, exist_ok=False)
    (output/"scale-trial.gds").write_bytes(raw)
    with (output/"search.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("unrounded_scale", "Csum_fF", "f01_GHz", "alpha_MHz"))
        writer.writerows(trace)
    summary = {"purpose": "Synthetic planar scale test only. Not for fabrication.",
               "source_sha256": base["sha256"], "design_sha256": study["sha256"],
               "target": candidate["inputs"], "scale": scale, "readback": {}}
    for grid, content in reports.items():
        (output/f"trial-{grid}.json").write_bytes(content)
        doc = json.loads(content)
        energy = doc["energy"]
        summary["readback"][str(grid)] = {
            "sha256": doc["sha256"], "gds_sha256": doc["geometry"]["gds_sha256"],
            "Csum_ff": energy["capacitance_ff"], "spectrum": energy["spectrum"],
            "delta_f_mhz": doc["mesh"]["delta_f_mhz"],
        }
    summary["sha256"] = device_solver.digest(summary)
    (output/"trial-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "design", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    run(args.source, args.design, args.output)
