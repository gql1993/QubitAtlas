"""Bounded, deterministic inverse design on the same spectrum used by the scans."""

from __future__ import annotations

from itertools import product
import math

from scipy.optimize import least_squares
from scipy.stats import qmc

from .design_analysis import KEYS, LIMITS


FREQ = "f01_ghz"
ALPHA = "anharmonicity_mhz"
RATIO = "ej_over_ec"


def _criteria(metrics, targets):
    """Use exact limits for decisions. Scaling only affects search and ordering."""
    reasons, distance, center = [], [], []
    for key, label, unit, floor in ((FREQ, "f₀₁", "GHz", 0.001), (ALPHA, "α", "MHz", 1.0)):
        if targets.get(key) is None:
            continue
        lo, hi = targets[key]
        value = metrics[key]
        scale = max((hi - lo) / 2, floor)
        distance.append((value - min(max(value, lo), hi)) / scale)
        center.append((value - (hi + lo) / 2) / scale)
        if not lo <= value <= hi:
            reasons.append(f"{label} 未落入 [{lo:g}, {hi:g}] {unit}")
    lower = targets["min_ej_over_ec"]
    distance.append(min(0.0, metrics[RATIO] - lower) / max(1.0, lower))
    if metrics[RATIO] < lower:
        reasons.append(f"EJ/EC 低于 {lower:g}")
    return reasons, distance, center


def _corners(inputs, tolerances, targets, evaluate):
    """Perturb even locked controls. Never clamp a physical out-of-range corner."""
    axes = []
    for key in KEYS:
        x, dx = inputs[key], tolerances[key]
        axes.append((x - dx, x + dx) if dx else (x,))
    valid = []
    count = passed = 0
    for values in product(*axes):
        count += 1
        if any(not LIMITS[k][0] <= v <= LIMITS[k][1] for k, v in zip(KEYS, values)):
            continue
        row = evaluate(dict(zip(KEYS, values)))
        valid.append(row)
        if not _criteria(row, targets)[0]:
            passed += 1

    def interval(key):
        values = [r[key] for r in valid]
        return [min(values), max(values)] if values else None

    return {
        "count": count, "passed": passed, "invalid": count - len(valid),
        FREQ: interval(FREQ), ALPHA: interval(ALPHA),
        "min_ej_over_ec": min((r[RATIO] for r in valid), default=None),
    }


def _separated(ordered, limit, gap):
    """Suppress nearly identical designs in unit-box coordinates."""
    picked = []
    for x in ordered:
        if all(any(abs(a - b) >= gap for a, b in zip(x, y)) for y in picked):
            picked.append(x)
            if len(picked) == limit:
                break
    return picked


def inverse(base, bounds, targets, tolerances, evaluate):
    """Search nominal inputs. Probe up to 52 distinct designs at tolerance corners.

    Four controls give at most 16 box vertices and 16 tolerance corners.
    Eight local starts have at most 18 residual steps each, including up to
    four extra calls per step to approximate the Jacobian.
    """
    free = [k for k in KEYS if bounds[k][0] < bounds[k][1]]
    fixed = {k: bounds[k][0] for k in KEYS}
    trials = {}
    evaluations = 0

    def probe(inputs):
        nonlocal evaluations
        evaluations += 1
        return evaluate(inputs)

    def residual(unit):
        x = tuple(map(float, unit))
        if x not in trials:
            inputs = fixed.copy()
            for k, t in zip(free, x):
                lo, hi = bounds[k]
                inputs[k] = hi if t >= 1 else min(hi, lo + (hi - lo) * t)
            result = probe(inputs)
            reasons, distance, center = _criteria(result, targets)
            trials[x] = {
                "candidate": {"inputs": inputs, "result": result, "feasible": not reasons,
                              "violations": reasons, "score": math.hypot(*(distance if reasons else center))},
                # The hinge terms prioritize feasibility. A small center term
                # resolves flat interiors and avoids favoring a band edge.
                "residual": [*distance, *(0.01 * z for z in center)],
            }
        return trials[x]["residual"]

    def rank(x):
        item = trials[x]["candidate"]
        return not item["feasible"], item["score"]

    d = len(free)
    if d:
        residual([max(0., min(1., (base[k] - bounds[k][0]) / (bounds[k][1] - bounds[k][0])))
                  for k in free])
        residual([0.5] * d)
        for x in product((0., 1.), repeat=d):
            residual(x)
        # Include interior extrema of the SQUID response, even for asymmetric flux ranges.
        if "flux_phi0" in free:
            lo, hi = bounds["flux_phi0"]
            for flux in (-0.5, 0., 0.5):
                if lo < flux < hi:
                    x = [0.5] * d
                    x[free.index("flux_phi0")] = (flux - lo) / (hi - lo)
                    residual(x)
        for x in qmc.Halton(d=d, scramble=False).random(384):
            residual(x)
        for x in _separated(sorted(trials, key=rank), 8, 0.1):
            least_squares(residual, x, bounds=(0., 1.), max_nfev=18, method="trf")
    else:
        residual(())

    ordered = sorted(trials, key=rank)
    feasible = [x for x in ordered if trials[x]["candidate"]["feasible"]]
    tested = _separated(feasible, 52, 0.02) if feasible else ordered[:1]
    for x in tested:
        candidate = trials[x]["candidate"]
        corners = _corners(candidate["inputs"], tolerances, targets, probe)
        candidate["corners"] = corners
        candidate["robust"] = candidate["feasible"] and corners["passed"] == corners["count"]
    tested.sort(key=lambda x: not trials[x]["candidate"]["robust"])  # stable, preserves nominal ranking
    return {
        "status": "feasible" if feasible else "not_found",
        "evaluations": evaluations,
        "method": (
            ("确定性 Halton 采样与多起点有界最小二乘，" if d else "所有参数锁定，仅核算指定点，")
            + "优先标称与容差角点均满足的方案，再按标称值到目标区间中点的归一化距离排序。"
            "未找到时列出归一化越界距离最小的已搜索点。角点检查不覆盖区间内部，结果不保证全局最优。"
        ),
        "candidates": [trials[x]["candidate"] for x in _separated(tested, 5, 0.04)],
    }
