"""Reduce a referenced planar Maxwell matrix to a one-island charge model.

Q = C V with Q1 first. R1 and XY have either imposed zero voltage or zero
net charge. This is an electrostatic termination, with no resonator dynamics.
The supplied two-junction shunt is outside the simulated geometry.
"""

from __future__ import annotations

from importlib.metadata import version
import math
from numbers import Real

import numpy as np
from scipy.constants import e, h

from . import design_analysis as design
from .field_solver import TERMINALS


_FLOATING = {"grounded": (), "floating_r1": (1,), "floating_both": (1, 2)}
_CHECK_NCUT = 96
_TOLERANCE_MHZ = 1e-3  # Numerical cutoff check only. No engineering acceptance threshold.


def _number(x):
    if isinstance(x, bool) or not isinstance(x, Real):
        raise ValueError("电容矩阵与电路参数须使用有限实数")
    try:
        value = float(x)
    except OverflowError as exc:
        raise ValueError("电路数值超出表示范围") from exc
    if not math.isfinite(value):
        raise ValueError("电容矩阵与电路参数须使用有限实数")
    return value


def _maxwell(matrix_ff):
    # Preserve element types for validation instead of coercing bool or str to float.
    raw = np.asarray(matrix_ff, dtype=object)
    if raw.shape != (3, 3):
        raise ValueError("需要按 Q1、R1、XY 排列的 3×3 对地 Maxwell 矩阵")
    matrix = np.array([[_number(v) for v in row] for row in raw])
    scale = float(np.max(np.abs(matrix)))
    if not scale:
        raise ValueError("电容矩阵须为正定矩阵")
    normalized = matrix / scale
    if np.max(np.abs(normalized - normalized.T)) > 1e-7:
        raise ValueError("Maxwell 矩阵未满足互易性")
    c = (normalized + normalized.T) * .5
    if np.linalg.eigvalsh(c)[0] <= np.finfo(float).eps * 3:
        raise ValueError("Maxwell 矩阵非正定或近奇异")
    if max(c[0, 1], c[0, 2], c[1, 2]) > 1e-8 or c.sum(axis=1).min() < -1e-8:
        raise ValueError("Maxwell 矩阵非对角元应非正且对地行和应非负")
    return c, scale, float(matrix[0, 0])


def _reduction(matrix_ff, termination):
    c, scale, cqq = _maxwell(matrix_ff)
    ids = list(_FLOATING[termination])
    voltage = np.array([1., 0., 0.])
    if ids:
        # C_FF V_F + C_FQ V_Q = 0. At V_Q = 1 V, the resulting Q_Q
        # is the Schur complement C_QQ - C_QF inv(C_FF) C_FQ in fF.
        voltage[ids] = np.linalg.solve(c[np.ix_(ids, ids)], -c[ids, 0])
    # Keep the input diagonal exact at the inclusive design limits.
    effective = cqq + float(c[0, 1:] @ voltage[1:]) * scale
    if not 0 < effective < math.inf:
        raise ValueError("折算后的几何电容不可用")
    return {
        "termination": termination,
        "floating": [TERMINALS[i] for i in ids],
        "grounded": [TERMINALS[i] for i in (1, 2) if i not in ids],
        "node_potential_v": dict(zip(TERMINALS, voltage.tolist())),
        "geometry_ff": effective,
        # Clamp sign noise only in the displayed positive branch capacitances.
        "mutual_ff": {key: max(0., -float(c[i, j])*scale)
                      for key, i, j in (("q1_r1", 0, 1), ("q1_xy", 0, 2), ("r1_xy", 1, 2))},
        "ground_ff": {k: max(0., float(x)*scale) for k, x in zip(TERMINALS, c.sum(axis=1))},
    }


def _cutoff_delta(inputs, metrics):
    """Recompute with a larger charge basis via scqubits.TunableTransmon."""
    import scqubits as scq

    a, b = inputs["ic1_na"], inputs["ic2_na"]
    q = scq.TunableTransmon(
        EJmax=(a+b)*1e-18/(4*math.pi*e), d=(b-a)/(a+b),
        EC=e**2/(2*inputs["capacitance_ff"]*1e-15*h)/1e9,
        flux=inputs["flux_phi0"], ng=0., ncut=_CHECK_NCUT,
    )
    e0, e1, e2 = map(float, q.eigenvals(evals_count=3))
    return max(
        abs(e1-e0-metrics["f01_ghz"])*1000,
        abs(e2-e1-metrics["f12_ghz"])*1000,
        abs(e2-e0-metrics["e02_ghz"])*1000,
        abs((e2-2*e1+e0)*1000-metrics["anharmonicity_mhz"]),
    )


def predict(matrix_ff, circuit):
    """Extract geometry, add the junction shunt once, and predict a conditional spectrum."""
    if not isinstance(circuit, dict) or set(circuit) != {
        "termination", "junction_ff", "ic1_na", "ic2_na", "flux_phi0"
    }:
        raise ValueError("请明确端接方式、两结附加总电容、临界电流和磁通比")
    termination = circuit["termination"]
    if not isinstance(termination, str) or termination not in _FLOATING:
        raise ValueError("未知的端口静电边界")
    inputs = {k: _number(circuit[k]) for k in ("ic1_na", "ic2_na", "flux_phi0")}
    for key, value in inputs.items():
        lo, hi = design.LIMITS[key]
        if not lo <= value <= hi:
            raise ValueError(f"{key} 超出模型范围 [{lo}, {hi}]")
    junction = _number(circuit["junction_ff"])
    if junction < 0:
        raise ValueError("两结附加总电容不能为负")
    reduced = _reduction(matrix_ff, termination)
    cap = reduced["geometry_ff"] + junction
    if not math.isfinite(cap):
        raise ValueError("总岛电容超出数值表示范围")
    inputs["capacitance_ff"] = cap
    lo, hi = design.LIMITS["capacitance_ff"]
    standard = lo <= cap <= hi
    warnings = ["静电端接与单岛能谱忽略腔模动力学、传输线阻抗和回路电感。互电容不能直接作为耦合频率。"]
    if junction == 0:
        warnings.append("两结附加总电容假设为零，请核对实际结电容与几何模型是否重复计入。")
    if not standard:
        warnings.append("总岛电容超出参数设计范围 1–1000 fF。保留原值作独立能谱估算，不能带回四轴设计。")
    convergence = {"ncut": design.NCUT, "check_ncut": _CHECK_NCUT, "max_delta_mhz": None,
                   "tolerance_mhz": _TOLERANCE_MHZ, "passed": False}
    report = {
        **reduced, "junction_ff": junction, "capacitance_ff": cap, "inputs": inputs,
        "solver": {"name": "scqubits.TunableTransmon", "version": version("scqubits"), "ng": 0.},
        "status": "blocked", "can_transfer": False, "spectrum": None,
        "convergence": convergence, "warnings": warnings, "reason": "",
    }
    try:
        # Never send overflowed Hamiltonian coefficients to LAPACK.
        ec = e**2/(2*cap*1e-15*h)/1e9
        if not (0 < ec*4*_CHECK_NCUT**2 < math.inf):
            raise ValueError("充电能量超出数值表示范围")
        metrics = design.spectrum(inputs)
        if not all(math.isfinite(v) for v in metrics.values()):
            raise ValueError("无效能谱")
        if standard:
            design.check_solver(inputs, metrics)
        delta = _cutoff_delta(inputs, metrics)
        if not math.isfinite(delta):
            raise ValueError("截断复核失效")
    except (ValueError, ArithmeticError, RuntimeError, np.linalg.LinAlgError):
        report["reason"] = "能谱数值复核失败，请检查总岛电容与求解器。"
        return report
    convergence["max_delta_mhz"] = delta
    if delta > _TOLERANCE_MHZ:
        report["reason"] = "增大电荷基截断后的能谱变化超过 1 kHz，暂不输出预测。"
        return report
    convergence["passed"] = True
    if metrics["ej_over_ec"] < 20:
        warnings.append("EJ,eff/EC < 20，需核对电荷色散及弱非谐近似。")
    return {**report, "status": "predicted", "can_transfer": standard, "spectrum": metrics}
