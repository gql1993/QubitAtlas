"""Independently reconstruct SQ-01 spectra with NumPy, without the server or search code.

Run python -X utf8 check_qubit_design.py analysis.json in an extracted example
or pass the unmodified JSON downloaded from the design workbench.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path

import numpy as np


KEYS = ("ic1_na", "ic2_na", "capacitance_ff", "flux_phi0")
LIMITS = ((.01, 500.), (.01, 500.), (1., 1000.), (-1., 1.))
F, A, R = "f01_ghz", "anharmonicity_mhz", "ej_over_ec"
E, H = 1.602176634e-19, 6.62607015e-34


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def close(x, y):
    return math.isclose(x, y, rel_tol=1e-8, abs_tol=1e-6)


def valid(point):
    return all(lo <= point[k] <= hi for k, (lo, hi) in zip(KEYS, LIMITS))


def reconstruct(point):
    # Independent complex sum of the two junction phasors, dense eigensolver.
    require(valid(point), "parameter domain")
    a, b, cap, flux = (point[k] for k in KEYS)
    ej = abs(a + b * np.exp(2j*np.pi*flux)) * 1e-18 / (4*np.pi*E)
    ec = E**2/(2*cap*1e-15*H)*1e-9
    hopping = np.diag(np.full(128, -ej/2), k=1)
    matrix = np.diag(4*ec*np.arange(-64,65)**2) + hopping + hopping.T
    e0, e1, e2 = np.linalg.eigvalsh(matrix)[:3]
    return {F:e1-e0, "f12_ghz":e2-e1, "e02_ghz":e2-e0, A:1000*(e2-2*e1+e0),
            "ec_ghz":ec, "ej_eff_ghz":ej, R:ej/ec}


def check_point(point, recorded):
    for k, v in reconstruct(point).items():
        require(close(v, recorded[k]), f"{k} {point}")


def passes(result, target):
    return (all(target[k] is None or target[k][0] <= result[k] <= target[k][1] for k in (F, A))
            and result[R] >= target["min_ej_over_ec"])


def check_candidate(c, config):
    q, target = c["inputs"], config["targets"]
    require(all(lo <= q[k] <= hi for k, (lo,hi) in config["bounds"].items()), "search box")
    check_point(q, c["result"])
    require(c["verified"] and c["feasible"] == passes(c["result"], target), "nominal")
    samples = []
    axes = [(q[k]-config["tolerances"][k], q[k]+config["tolerances"][k]) for k in KEYS]
    for values in product(*axes):
        p = dict(zip(KEYS, values))
        if valid(p):
            samples.append(reconstruct(p))
    corners = c["corners"]
    good = sum(passes(row, target) for row in samples)
    require(corners["count"] == 16 and corners["passed"] == good
            and corners["invalid"] == 16-len(samples), "corner counts")
    require(c["robust"] == (c["feasible"] and good == 16), "corner decision")
    if samples:
        for key in (F,A):
            require(close(min(r[key] for r in samples), corners[key][0])
                    and close(max(r[key] for r in samples), corners[key][1]), "corner intervals")
        require(close(min(r[R] for r in samples), corners["min_ej_over_ec"]), "corner ratio")
    return len(samples)


def check(report):
    data = dict(report)
    digest = data.pop("sha256")
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    require(sha256(canonical.encode()).hexdigest() == digest, "SHA-256 mismatch")
    require(data["schema"] == "sq01-design-v1" and data["project_id"] == "PRJ-SQ01", "schema")
    base, origin, config = data["inputs"], data["baseline"], data["design"]
    require(data["solver"]["ng"] == 0 and data["solver"]["ncut"] == 64, "charge basis")
    if data["mode"] == "records":
        require({v["key"]:v["value"] for v in data["parameters"]} == base, "input records")
    check_point(base, origin)
    total = 0
    for k in KEYS:
        settings = data["scan_settings"][k]
        rows = data["scans"][k]
        require(len(rows) == settings["points"] and 3 <= len(rows) <= 301, f"{k} count")
        for x, row in zip(np.linspace(settings["start"], settings["stop"], len(rows)), rows):
            require(math.isclose(x, row["x"], abs_tol=1e-12), f"{k} axis")
            check_point({**base, k: row["x"]}, row)
            total += 1
    require(sorted(r["key"] for r in data["sensitivity"]) == sorted(KEYS), "sensitivity keys")
    for s in data["sensitivity"]:
        k, step = s["key"], s["step"]
        require(step > 0 and (not config or step == config["tolerances"][k]), "step")
        for sign, side in ((-1,"minus"), (1,"plus")):
            p = {**base, k:base[k]+sign*step}
            require(valid(p) == bool(s[side]), f"{k} domain")
            if s[side]:
                check_point(p, s[side])
        left, right = s["minus"] or origin, s["plus"] or origin
        denom = step * (2 if s["minus"] and s["plus"] else 1)
        for key, name, factor in ((F,"f01",1000), (A,"alpha",1)):
            change = max(abs(r[key] - origin[key]) for r in (left,right)) * factor
            require(close(change, s[f"max_d{name}_mhz"]), "excursion")
            require(close((right[key]-left[key])*factor/denom, s[f"d{name}_mhz_per_unit"]), "slope")
    count = corners = 0
    if config:
        if config["source"] == "project":
            r = data["requirement"]
            require(r["revision_id"] == config["requirement_revision_id"]
                    and config["targets"][F] == [r["min"], r["max"]]
                    and config["bounds"]["flux_phi0"] == [r["condition"]["flux_phi0"]]*2, "revision")
        candidates = data["inverse"]["candidates"]
        count = len(candidates)
        require(1 <= count <= 5 and (data["inverse"]["status"] == "feasible")
                == any(x["feasible"] for x in candidates), "candidate status")
        corners = sum(check_candidate(c, config) for c in candidates)
    return {"sha256":digest, "scan_points":total, "sensitivity_axes":4,
            "candidates":count, "valid_corners":corners}


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("report", type=Path, nargs="?", default=Path("analysis.json"))
    opts = args.parse_args()
    print(json.dumps(check(json.loads(opts.report.read_bytes())), indent=2))
