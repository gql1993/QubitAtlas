"""SQ-01 transmon sweeps and conditional design, in nA, fF, Φ₀ and GHz.

This module is also usable offline. No inferred layout properties or writes.
"""

from __future__ import annotations

import math
from functools import lru_cache
from importlib.metadata import version

import numpy as np
from scipy.constants import e, h
from scipy.linalg import eigh_tridiagonal

from . import device_solver as solver


VERSION = "sq01-design-v1"
KEYS = solver.REQUIRED
LIMITS = dict(zip(KEYS, ((0.01, 500.), (0.01, 500.), (1., 1000.), (-1., 1.))))
DEFAULT_STEPS = dict(zip(KEYS, (.2, .2, .8, .005)))
EXAMPLE = {k: solver.EXAMPLE[k] for k in KEYS}
NCUT = 64
CHARGE = 4. * np.arange(-NCUT, NCUT + 1, dtype=float)**2
COUPLING = np.full(2 * NCUT, -.5)


def spectrum(inputs):
    """Three lowest charge-basis energies at ng=0, matching TunableTransmon."""
    a, b, cap, flux = (inputs[k] for k in KEYS)
    angle = math.pi * flux
    ej = math.hypot((a+b) * math.cos(angle), (b-a) * math.sin(angle)) * 1e-18 / (4*math.pi*e)
    ec = e**2 / (2 * cap * 1e-15 * h) / 1e9
    lowest = eigh_tridiagonal(ec*CHARGE, ej*COUPLING, eigvals_only=True,
                               select="i", select_range=(0, 2), check_finite=False)
    e0, e1, e2 = map(float, lowest)
    return {
        "f01_ghz": e1-e0, "f12_ghz": e2-e1, "e02_ghz": e2-e0,
        "anharmonicity_mhz": ((e2-e1) - (e1-e0))*1000.,
        "ej_eff_ghz": ej, "ec_ghz": ec, "ej_over_ec": ej/ec,
    }


def check_solver(inputs, metrics):
    """Re-evaluate a reported solution via the project's existing scqubits model."""
    reference = solver.solve(inputs)
    for k in ("f01_ghz", "f12_ghz", "anharmonicity_mhz", "ej_eff_ghz", "ec_ghz", "ej_over_ec"):
        if not math.isclose(metrics[k], reference[k], rel_tol=1e-8,
                            abs_tol=1e-6 if k == "anharmonicity_mhz" else 1e-9):
            raise ValueError(f"能谱与 scqubits 复核结果不一致，请检查 {k} 的单位或模型版本")
    return reference


def sensitivity(inputs, baseline, steps, evaluate):
    """Signed finite differences and actual endpoint excursions, including sweet spots."""
    rows = []
    for k in KEYS:
        step = steps[k]
        lo, hi = LIMITS[k]
        minus = evaluate({**inputs, k: inputs[k]-step}) if inputs[k]-step >= lo else None
        plus = evaluate({**inputs, k: inputs[k]+step}) if inputs[k]+step <= hi else None
        if not (plus or minus):
            raise ValueError(f"{k} 扰动两端均超出模型范围，请减小扰动")
        left, right = minus or baseline, plus or baseline
        span = step * (2 if minus and plus else 1)
        rows.append({
            "key": k, "step": step, "minus": minus, "plus": plus,
            "scheme": "central" if minus and plus else "forward" if plus else "backward",
            "df01_mhz_per_unit": (right["f01_ghz"] - left["f01_ghz"]) * 1000 / span,
            "dalpha_mhz_per_unit": (right["anharmonicity_mhz"] - left["anharmonicity_mhz"]) / span,
            "max_df01_mhz": max(abs(r["f01_ghz"]-baseline["f01_ghz"]) for r in (left, right))*1000,
            "max_dalpha_mhz": max(abs(r["anharmonicity_mhz"]-baseline["anharmonicity_mhz"])
                                  for r in (left, right)),
        })
    return sorted(rows, key=lambda row: -row["max_df01_mhz"])


def calculate(inputs, scans, design):
    """Cache exact points only within this request. No user records are shared."""
    @lru_cache(maxsize=5000)
    def cached(point):
        return spectrum(dict(zip(KEYS, point)))

    def evaluate(params):
        point = tuple(float(params[k]) for k in KEYS)
        if any(not LIMITS[k][0] <= v <= LIMITS[k][1] for k, v in zip(KEYS, point)):
            raise ValueError("计算点超出模型的输入范围")
        return cached(point)

    baseline = evaluate(inputs)
    reference = check_solver(inputs, baseline)
    curves = {}
    for k in KEYS:
        axis = scans[k]
        xs = np.linspace(axis["start"], axis["stop"], axis["points"])
        if not np.all(np.diff(xs) > 0):
            raise ValueError(f"{k} 扫描步距过小，无法区分相邻点")
        curves[k] = [{"x": float(x), **evaluate({**inputs, k: float(x)})} for x in xs]

    steps = design["tolerances"] if design else DEFAULT_STEPS
    local = sensitivity(inputs, baseline, steps, evaluate)
    search = None
    if design:
        from .design_inverse import inverse
        search = inverse(inputs, design["bounds"], design["targets"], steps, evaluate)
        for candidate in search["candidates"]:
            check_solver(candidate["inputs"], candidate["result"])
            candidate["verified"] = True

    return {
        "baseline": baseline, "scans": curves, "sensitivity": local, "inverse": search,
        "solver": {
            "model_version": solver.MODEL, "name": reference["solver"], "version": reference["solver_version"],
            "method": "scipy.linalg.eigh_tridiagonal", "scipy_version": version("scipy"),
            "numpy_version": version("numpy"), "ng": 0., "ncut": NCUT,
            "checked": "基线及全部返回候选的标称值经 scqubits 复算",
            "assumptions": reference["assumptions"],
        },
    }
