"""Review resolution, edge sampling and lateral period at fixed conductor geometry.

The budgets are explicitly provisional. Passing never qualifies a chip, a
process or even the suitability of this electrostatic approximation.
"""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
from threading import BoundedSemaphore

import numpy as np
from pydantic import Field, StrictFloat

from . import device_solver, field_energy, field_geometry, field_solver
from .field_study import Data, FieldRequest

VERSION = "sq01-grid-review-v1"
_LOCK = BoundedSemaphore(1)


class Budget(Data):
    total_percent: StrictFloat = Field(3., gt=0, le=100)
    mutual_percent: StrictFloat = Field(5., gt=0, le=100)
    frequency_mhz: StrictFloat = Field(10., gt=0, le=1000)


class Review(Data):
    field: FieldRequest
    budget: Budget = Field(default_factory=Budget)


def plate_test(medium):
    """At equal potential, three abutting strips reduce to one uniform plate."""
    side = 1200.
    mask = np.repeat(np.array([[1, 2, 3]], np.uint8), 16, axis=1).repeat(48, axis=0)
    computed = float(np.sum(field_solver.solve(mask, side, medium)["matrix_ff"]))
    exact = field_solver.EPS_FF_UM*side**2*(medium["epsilon_r"]/medium["substrate_um"] + 1/medium["lid_um"])
    error = abs(computed-exact)/exact
    return {"side_um": side, "grid": len(mask), "computed_ff": computed, "analytic_ff": exact,
            "relative_error": error, "passed": bool(error <= 1e-8)}


def _point(mask, side, medium, circuit, dual=False):
    if dual:
        # Complementary formulation using interface potentials. The verifier
        # also computes E01 with a distinct complex Hermitian Hamiltonian.
        from scripts import check_qubit_field as check
        matrix, _ = check.solve(mask, side, medium, field_solver.EPS_FF_UM)
        cap, f01, *_ = check.spectrum(matrix, circuit)
        matrix = matrix.tolist()
        diagnostics = {"method": "gap_potentials"}
    else:
        result = field_solver.solve(mask, side, medium)
        matrix = result["matrix_ff"]
        energy = field_energy.predict(matrix, circuit)
        if energy["spectrum"] is None:
            raise ValueError(energy["reason"])
        cap = energy["capacitance_ff"]
        f01 = energy["spectrum"]["f01_ghz"]
        diagnostics = {"method": "electrode_charges", "max_residual_v": result["max_residual"],
                       "reciprocity_ff": result["reciprocity_ff"],
                       "ncut_delta_mhz": energy["convergence"]["max_delta_mhz"]}
    return {"grid": len(mask), "pitch_um": side/len(mask), "side_um": side,
            "mask_sha256": sha256(mask.tobytes()).hexdigest(), "matrix_ff": matrix,
            "capacitance_ff": float(cap), "q1_r1_ff": -float(matrix[0][1]),
            "f01_ghz": float(f01), **diagnostics}


def compare(point, base, budget, dual=False):
    change = {}
    for name, metric in (("total_percent", "capacitance_ff"), ("mutual_percent", "q1_r1_ff")):
        denom = abs(base[metric])
        change[name] = 100*abs(point[metric] - base[metric])/denom if denom > 1e-9 else None
    change["frequency_mhz"] = 1000*abs(point["f01_ghz"]-base["f01_ghz"])
    matrix_delta = np.abs(np.asarray(point["matrix_ff"]) - base["matrix_ff"])
    flags = [k for k, limit in budget.items() if change[k] is None or change[k] > limit]
    if dual:
        if not np.allclose(point["matrix_ff"], base["matrix_ff"], atol=1e-6, rtol=1e-8):
            flags.append("reference_matrix")
        if change["frequency_mhz"] > 1e-4:
            flags.append("reference_frequency")
    return {"delta": change, "max_matrix_delta_ff": float(matrix_delta.max()),
            "flags": flags, "status": "outside" if flags else "within"}


def evaluate(shape, settings, budget, original_sha256=None):
    """Review a trusted server-resolved geometry or a locally supplied report."""
    n = settings["grid"]
    side = shape["side_um"]
    medium, circuit = settings["medium"], settings["circuit"]
    mask = field_geometry.rasterize(shape, n)
    base = _point(mask, side, medium, circuit)
    rows = []
    # Enlarge the lateral period by zero padding. This keeps both the metal
    # discretisation and the pitch identical, isolating lateral-image coupling.
    cases = [("mesh", 0, 0), ("edge_x", .5, 0), ("edge_y", 0, .5),
             ("edge_xy", .5, .5), ("period_125", 0, 0), ("period_150", 0, 0), ("dual", 0, 0)]
    for name, dx, dy in cases:
        record = {"test": name, "origin_shift_cells": [dx, dy]}
        try:
            length = side
            if name == "mesh":
                cells = field_geometry.rasterize(shape, n//2)
            elif name.startswith("edge_"):
                origin = np.asarray(shape["origin_um"]) + np.asarray([dx, dy])*(side/n)
                cells = field_geometry.rasterize({**shape, "origin_um": origin.tolist()}, n)
            elif name.startswith("period_"):
                pad = n//8 if name == "period_125" else n//4
                cells = np.pad(mask, pad)
                length = side*len(cells)/n
            else:
                cells = mask
            point = _point(cells, length, medium, circuit, dual=name == "dual")
            record.update(point, **compare(point, base, budget, dual=name == "dual"))
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            record.update(status="unavailable", reason=str(exc), flags=["unavailable"])
        rows.append(record)
    reasons = [dict(test=r["test"], flags=r["flags"]) for r in rows if r["flags"]]
    plate = plate_test(medium)
    if not plate["passed"]:
        reasons.append({"test": "uniform_plate", "flags": ["analytic_reference"]})
    result = {
        "schema": VERSION, "solver": field_solver.VERSION,
        "packages": {k: version(k) for k in ("numpy", "scipy", "scqubits")},
        "source_report_sha256": original_sha256, "geometry": shape, "request": settings, "budget": budget,
        "baseline": base, "tests": rows, "plate": plate, "reasons": reasons,
        "status": "exploratory" if reasons else "within_trial_budget",
        "warnings": ["预算为试算设置，未冻结为项目验收条件。差值按基准细网格归一，近零互容不报相对差。",
                     "平移采样网格只评估边缘离散，未改变金属尺寸。扩域使用原掩码补零，仍为横向周期边界。",
                     "对偶解与主解使用同一离散模型。平行板解析检验只覆盖均匀场，均未标定真实工艺和封装。"],
    }
    return {**result, "sha256": device_solver.digest(result)}


def run(session, store, request):
    if not _LOCK.acquire(blocking=False):
        raise ValueError("已有精度复核在运行，请稍后再试")
    try:
        settings = request.field.model_dump(mode="json")
        shape = field_geometry.resolve(session, store, settings["project_id"], settings["geometry"])
        return evaluate(shape, settings, request.budget.model_dump())
    finally:
        _LOCK.release()
