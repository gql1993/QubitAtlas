"""Inverse design of a fixed-peak XY pulse on the timing DXF's 1 ps edit grid.

Searches the shifted Gaussian used in draft_feedback, including the noncommuting
detuned case. Only QuTiP-checked values are returned as design candidates.
"""
from __future__ import annotations

import math

import numpy as np

from . import draft_feedback
from .rabi_model import _number

_TICKS = 1000
_MAX_ROWS = 6
_CHECK = 1e-7


def _detuned(widths, drive, detuning):
    """Integrate multiple widths in parallel in normalized time u=t/width."""
    from scipy.integrate import solve_ivp

    scale = -1j * math.pi / 1000 * widths
    edge = draft_feedback._PULSE_EDGE

    def rhs(u, state):
        omega = drive * (math.exp(-18 * (u - .5)**2) - edge) / (1 - edge)
        g, e = state.reshape(2, -1)
        return np.concatenate((scale * (detuning*g + omega*e), scale * (omega*g - detuning*e)))

    start = np.zeros((2, len(widths)), dtype=complex)
    start[0] = 1
    result = solve_ivp(rhs, (0., 1.), start.ravel(), method="DOP853", t_eval=[1.],
                       rtol=1e-12, atol=1e-13, max_step=.025)
    if not result.success:
        raise ValueError("失谐脉冲积分失败，请检查驱动频率和失谐")
    populations = abs(result.y[:, -1].reshape(2, -1))**2
    if not np.all(np.abs(populations.sum(axis=0) - 1.) < 1e-8):
        raise ValueError("失谐脉冲的归一化检查未通过")
    return populations[1]


def _screen(widths, drive, detuning):
    """Predict final populations on the full grid before exact candidate checks."""
    area = draft_feedback._area(1.)
    if not detuning:
        return np.sin(math.pi * drive * area / 1000 * widths)**2

    from scipy.fft import dct

    # For H(u,T) = T*h(u), B >= integral ||h|| du. Differentiating the
    # density-matrix propagator n times gives |P1^(n)(T)| <= (2B)^n.
    # At n Chebyshev roots on [a,b] the interpolation error in exact
    # arithmetic is therefore <= 2 * (B * (b-a)/2)^n / n!.
    radius = (widths[-1] - widths[0]) / 2
    center = widths[0] + radius
    bound = math.pi * (abs(detuning) + drive * area) / 1000
    n, error = 0, 2.
    while error > 1e-13:
        n += 1
        error *= bound * radius / n
    n = max(16, n)
    if len(widths) <= n:
        return _detuned(widths, drive, detuning)
    nodes = center + radius * np.cos(math.pi * (np.arange(n) + .5) / n)
    samples = _detuned(nodes, drive, detuning)
    coeffs = dct(samples, type=2) / n
    coeffs[0] *= .5
    values = np.polynomial.chebyshev.chebval((widths - center) / radius, coeffs)
    if not np.all((values >= -_CHECK) & (values <= 1 + _CHECK)):
        raise ValueError("初筛概率超出范围，未生成脉宽方案")
    return np.clip(values, 0., 1.)


def _shortlist(widths, errors, before, tolerance):
    """One minimum-change option per feasible band plus local best fits."""
    eligible = errors <= tolerance
    starts = np.flatnonzero(eligible & ~np.r_[False, eligible[:-1]])
    ends = np.flatnonzero(eligible & ~np.r_[eligible[1:], False])
    # A pulse outside the current band has a unique closest boundary.
    # Inside a band the original pulse itself is evaluated separately.
    choices = {int(i if before < widths[i] else j): "容差内改动最小"
               for i, j in zip(starts, ends) if before < widths[i] or before > widths[j]}
    minima = np.flatnonzero((errors < np.r_[np.inf, errors[:-1]]) &
                            (errors <= np.r_[errors[1:], np.inf]))
    for i in minima:
        if eligible[i] or not len(starts):
            choices.setdefault(int(i), "接近目标中心")

    def priority(i):
        shift = abs(widths[i] - before)
        return (shift, errors[i], i) if eligible[i] else (errors[i], shift, i)

    return sorted((i for i in choices if widths[i] != before), key=priority)[:_MAX_ROWS], choices


def search(before_ns, limits, target_p1, tolerance, drive_mhz=30., detuning_mhz=0.) -> dict:
    """Minimize |T-T0| subject to an absolute population tolerance and width limits.

    The baseline may be outside a user-imposed interval. In that case even a
    perfect population match cannot qualify the original as already suitable.
    """
    before = _number("原脉宽 ns", before_ns, 1, 42)
    drive = _number("峰值驱动 MHz", drive_mhz, 1e-9, 1000.)
    detuning = _number("失谐 MHz", detuning_mhz, -1000., 1000.)
    target = _number("目标 P₁", target_p1, 0., 1.)
    tol = _number("P₁ 容差", tolerance, 0., 1.)
    if tol == 0:
        raise ValueError("P₁ 容差必须大于零")
    if not isinstance(limits, (tuple, list)) or len(limits) != 2:
        raise ValueError("请给出 XY 脉宽上下限")
    lo = _number("最小脉宽 ns", limits[0], 1., 42.)
    hi = _number("最大脉宽 ns", limits[1], lo, 42.)
    # Include exact decimal endpoints even when their binary product with
    # 1000 rounds down. The mask prevents widening user constraints.
    widths = np.arange(math.floor(lo * _TICKS), math.ceil(hi * _TICKS) + 1) / _TICKS
    widths = widths[(widths >= lo) & (widths <= hi)]
    if not len(widths):
        raise ValueError("区间内没有可用三位小数表示的脉宽")
    predictions = _screen(widths, drive, detuning)
    errors = np.abs(predictions - target)
    indices, reasons = _shortlist(widths, errors, before, tol)

    def row(data, reason):
        width, p = data["pulse_ns"], data["p1"]
        error = abs(p - target)
        return {"pulse_ns": width, "p1": p, "error": error,
                "delta_ns": round(width - before, 9),
                "feasible": lo <= width <= hi and error <= tol, "reason": reason}

    # Only a bounded shortlist is re-integrated with QuTiP. Check a neighbor
    # if rounding at the tolerance boundary changes feasibility.
    reports = {}
    pool = list(indices)
    checked = []
    while pool:
        index = pool.pop(0)
        if index in reports:
            continue
        result = draft_feedback.compare_pulse(before, float(widths[index]), drive, detuning)
        reports[index] = result
        item = row(result["after"], reasons[index])
        if abs(item["p1"] - predictions[index]) > _CHECK:
            raise ValueError("脉宽初筛与 QuTiP 复核不一致，已停止推荐")
        if not item["feasible"]:
            item["reason"] = "超出目标容差"
            if errors[index] <= tol and index in indices:
                adjacent = index + (1 if widths[index] > before else -1)
                if 0 <= adjacent < len(widths) and errors[adjacent] <= tol:
                    reasons[adjacent] = "边界内相邻脉宽"
                    pool.append(adjacent)
        checked.append(item)
    reference = (next(iter(reports.values())) if reports else
                 draft_feedback.compare_pulse(before, before, drive, detuning))
    baseline = row(reference["before"], "原图" if lo <= before <= hi else "原图超出限定脉宽")
    fits = [item for item in checked if item["feasible"]]
    if fits:
        rows = sorted(fits, key=lambda r: (abs(r["delta_ns"]), r["error"], r["pulse_ns"]))
    else:
        rows = sorted(checked, key=lambda r: (r["error"], abs(r["delta_ns"]), r["pulse_ns"]))
    selected = None
    if baseline["feasible"]:
        status, summary = "already_met", "原图已满足设定的脉宽和末态概率约束，建议保留。"
    elif fits:
        selected = rows[0]
        status = "feasible"
        summary = f"在给定模型下，优先选取满足目标且改动最小的 {selected['pulse_ns']:g} ns 脉宽。"
    else:
        status, summary = "unreachable", "在限定脉宽及图纸精度内未找到满足目标的方案。"
    return {
        "status": status, "summary": summary, "goal": {"target_p1": target, "tolerance": tol,
            "drive_mhz": drive, "detuning_mhz": detuning, "limits": [lo, hi]},
        "baseline": baseline, "candidates": rows[:_MAX_ROWS], "selected": selected,
        "grid_count": len(widths), "step_ns": 1 / _TICKS,
        "method": ("共振脉冲面积解析初筛" if not detuning else "失谐两能级时域积分初筛")
                  + "，按 0.001 ns 图纸精度搜索，逐项用 QuTiP 复核。",
        "warnings": [*reference["warnings"], "图纸精度不代表仪器的时钟步长或脉宽精度。"],
    }
