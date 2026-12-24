"""Offline analysis for the SQ-01 calibration (A) and independent check (B).

Requires Python 3.10+, NumPy and SciPy 1.15+. No database or network access.

The fit minimises sum(shots * (n1/shots - model)**2). Times are scaled
to [0, 1] internally. The periodogram finds a starting frequency, then
nonlinear least squares estimates offset, quadratures, cycles and decay.
Reported standard errors linearise this local fit, conditional on the chosen
frequency branch. They omit timebase error, block drift and readout bias.
The residual variance factor is floored at 1/4, the upper bound on
shots * Var(n1/shots) for independent Bernoulli trials. A perfect rounded
trace therefore does not imply exact frequency knowledge. The screening
rules (frequency window, decay, R² and precision) detect poor fits. They
are heuristics for identifiability, not acceptance criteria for a device.

For B, Wilson score intervals and Newcombe's independent-proportions score
intervals are descriptive, pointwise 95% intervals. Pooling assumes stable
conditions. Repeated blocks are also reported separately for drift review.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections import defaultdict
from statistics import NormalDist

import numpy as np
from scipy.optimize import least_squares
from scipy.signal import lombscargle


SCAN_HEADER = "sample_serial,run_id,block_id,drive_hz,duration_ns,n0,n1,n_other,shots"
CHECK_HEADER = "sample_serial,run_id,block_id,sequence,pulse_ns_per_X,n0,n1,n_other,shots"
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
MAX_TIMES = 2048
MAX_NS = 1_000_000
COUNTS = ("n0", "n1", "n_other", "shots")
SEQUENCES = ("I", "X", "XX")
Z95 = NormalDist().inv_cdf(0.975)


def _number(value, field: str, upper=MAX_NS) -> float:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{field} 应为数值")
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{field} 应为数值") from exc
    if not math.isfinite(number) or not 0 <= number <= upper:
        raise ValueError(f"{field} 超出范围 [0, {upper}]")
    return number


def _rows(raw: bytes, header: str) -> list[dict]:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("每份 CSV 须非空且不超过 2 MiB")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if sorted(reader.fieldnames or []) != sorted(header.split(",")):
            raise ValueError(f"CSV 表头应为 {header}")
        rows = []
        seen = set()
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise ValueError(f"CSV 数据行数超过 {MAX_ROWS}")
            if None in row or None in row.values():
                raise ValueError(f"CSV 第 {reader.line_num} 行列数错误")
            for key in ("sample_serial", "run_id", "block_id"):
                if not re.fullmatch(r"[^\W_][\w.:-]{0,95}", row[key]):
                    raise ValueError(f"{key} 需以字母、汉字或数字开头，仅可另含 _ . : -，最多 96 字符")
            for key in COUNTS:
                if not re.fullmatch(r"[0-9]{1,10}", row[key]):
                    raise ValueError(f"{key} 需为非负整数")
                row[key] = int(row[key])
            if not 0 < row["shots"] <= 1_000_000_000:
                raise ValueError("shots 需在 1 到 10⁹ 之间")
            if row["n0"] + row["n1"] + row["n_other"] != row["shots"]:
                raise ValueError(f"CSV 第 {reader.line_num} 行 n0 + n1 + n_other 与 shots 不相等")
            if header == SCAN_HEADER:
                row["drive_hz"] = _number(row["drive_hz"], "drive_hz", 10**12)
                if not row["drive_hz"]:
                    raise ValueError("drive_hz 应大于 0")
                row["duration_ns"] = _number(row["duration_ns"], "duration_ns")
                index = row["duration_ns"]
            else:
                if row["sequence"] not in SEQUENCES:
                    raise ValueError("sequence 仅允许 I、X、XX")
                row["pulse_ns_per_X"] = _number(row["pulse_ns_per_X"], "pulse_ns_per_X")
                index = row["sequence"]
            key = (row["block_id"], index)
            if key in seen:
                raise ValueError("同一 block_id 内存在重复时长或重复序列")
            seen.add(key)
            rows.append(row)
    except (csv.Error, UnicodeDecodeError) as exc:
        raise ValueError("请提供格式正确的 UTF-8 CSV") from exc
    if not rows:
        raise ValueError("CSV 缺少数据行")
    for key in ("sample_serial", "run_id", "drive_hz"):
        if key in rows[0] and len({r[key] for r in rows}) != 1:
            raise ValueError(f"每份 CSV 的 {key} 必须唯一")
    return rows


def _group(rows):
    by_block = defaultdict(list)
    for row in rows:
        by_block[row["block_id"]].append(row)
    return by_block


def _oscillation(t, offset, cosine, sine, cycles, decay):
    phase = 2 * np.pi * cycles * t
    return offset + np.exp(-decay * t) * (cosine * np.cos(phase) + sine * np.sin(phase))


def _solve(t, y, shots, limit):
    # Eight periodogram bins per cycle across the scan. Bound peak memory
    # even for highly irregular traces and large spectral search windows.
    grid = np.linspace(1.0, limit, math.ceil(8 * limit))
    centered = y - np.average(y, weights=shots)
    power = np.empty_like(grid)
    for i in range(0, len(grid), 128):
        # SciPy 1.15 normalizes weights in place and returns a scalar for
        # a single frequency. Slice assignment also handles that final bin.
        angular = 2 * np.pi * grid[i:i + 128]
        power[i:i + 128] = lombscargle(t, centered, angular, weights=shots.copy())
    if not np.all(np.isfinite(power)) or power.max() <= 0:
        raise ValueError("无法识别扫描信号的主频")
    initial = grid[np.argmax(power)]
    angle = 2 * np.pi * initial * t
    basis = np.column_stack((np.ones_like(t), np.cos(angle), np.sin(angle)))
    weight = np.sqrt(shots)
    abc = np.linalg.lstsq(basis * weight[:, None], y * weight, rcond=None)[0]
    start = np.clip(abc, [0, -1, -1], [1, 1, 1])
    solution = least_squares(
        lambda p: weight * (_oscillation(t, *p) - y),
        [*start, initial, 0.5],
        bounds=([0, -1, -1, 1, 0], [1, 1, 1, limit, 50]),
        max_nfev=150,
    )
    if not solution.success or np.linalg.cond(solution.jac) > 1e8:
        raise ValueError("振荡拟合未收敛或参数不可辨识")
    return solution


def _fit(rows):
    time = np.array([r["duration_ns"] for r in rows])
    y = np.array([r["n1"] / r["shots"] for r in rows])
    shots = np.array([r["shots"] for r in rows], dtype=float)
    unique, inverse = np.unique(time, return_inverse=True)
    if not 12 <= len(unique) <= MAX_TIMES:
        raise ValueError(f"A 批次须有 12 至 {MAX_TIMES} 个不同时长")
    origin, span = unique[0], unique[-1] - unique[0]
    if span < 1e-6 or np.ptp(y) < 1e-10:
        raise ValueError("扫描无可辨识振荡或时长跨度过小")
    t = (unique - origin) / span
    # Repeated durations collapse exactly in the objective. Use the original
    # rows below to retain between-block residuals and degrees of freedom.
    total = np.bincount(inverse, weights=shots)
    mean = np.bincount(inverse, weights=shots * y) / total
    limit = min(len(t) - 1, 1 / max(np.median(np.diff(t)), 1e-10)) / 2
    try:
        solution = _solve(t, mean, total, limit)
        offset, cosine, sine, cycles, decay = solution.x
        prediction = _oscillation(t, *solution.x)[inverse]
        sse = np.sum(shots * (y - prediction) ** 2)
        sst = np.sum(shots * (y - np.average(y, weights=shots)) ** 2)
        r2 = 1 - sse / sst
        variance = max(0.25, sse / (len(y) - len(solution.x)))
        covariance = variance * np.linalg.inv(solution.jac.T @ solution.jac)
    except (np.linalg.LinAlgError, FloatingPointError) as exc:
        raise ValueError("扫描点分布无法支持振荡拟合") from exc
    if cycles < 1.5 or cycles >= 0.8 * limit:
        raise ValueError("扫描范围或采样密度不足，请覆盖至少 1.5 周期且每周期多于 2.5 个采样点")
    if decay > 2 * cycles:
        raise ValueError("振幅在一个周期内已衰减超过约 86%，请复核扫描前段和瞬态干扰")
    if not np.all(np.isfinite(covariance)) or covariance[3, 3] <= 0:
        raise ValueError("无法估计振荡频率的不确定度")
    relative_se = math.sqrt(covariance[3, 3]) / cycles
    if r2 < 0.5 or relative_se > 0.1 or (sst - sse) / variance < 25:
        raise ValueError("信号不足以可靠识别振荡频率，请复查计数、扫描跨度和重复次数")
    frequency = 1000 * cycles / span
    pi_ns = 500 / frequency
    fit = {
        "frequency_mhz": float(frequency),
        "frequency_se_mhz": float(frequency * relative_se),
        "pi_ns": float(pi_ns),
        "pi_se_ns": float(pi_ns * relative_se),
        "r2": float(r2),
        "origin_ns": float(origin),
        "offset": float(offset),
        "cosine": float(cosine),
        "sine": float(sine),
        "decay_per_us": float(1000 * decay / span),
        "cycles": float(cycles),
        "unique_times": len(unique),
        "rmse": float(math.sqrt(sse / shots.sum())),
    }
    return fit, prediction


def _wilson(rows):
    counts = {key: sum(r[key] for r in rows) for key in COUNTS}
    n = counts["shots"]
    p = counts["n1"] / n
    center = (p + Z95**2 / (2 * n)) / (1 + Z95**2 / n)
    radius = Z95 * math.sqrt(p * (1 - p) / n + Z95**2 / (4 * n**2)) / (1 + Z95**2 / n)
    return {
        **counts, "p1": p, "other_fraction": counts["n_other"] / n,
        "low": 0.0 if p == 0 else center - radius,
        "high": 1.0 if p == 1 else center + radius,
    }


def _difference(a, b):
    delta = a["p1"] - b["p1"]
    return {
        "value": delta,
        "low": delta - math.hypot(a["p1"] - a["low"], b["high"] - b["p1"]),
        "high": delta + math.hypot(a["high"] - a["p1"], b["p1"] - b["low"]),
    }


def _summary(rows):
    series = {s: _wilson([r for r in rows if r["sequence"] == s]) for s in SEQUENCES}
    return {
        "sequences": series,
        "contrast": _difference(series["X"], series["I"]),
        "return_error": _difference(series["XX"], series["I"]),
    }


def _validate(rows, sample_serial, run_id, pulse):
    if rows[0]["sample_serial"] != sample_serial:
        raise ValueError("A、B 两批次的 sample_serial 必须相同")
    if rows[0]["run_id"] == run_id:
        raise ValueError("独立验证须使用不同于标定的 run_id")
    for row in rows:
        target = 0.0 if row["sequence"] == "I" else pulse
        if row["pulse_ns_per_X"] != target:
            raise ValueError("I 的 pulse_ns_per_X 须为 0，X 和 XX 须等于冻结的单脉冲时长")
    blocks = []
    for block_id, group in _group(rows).items():
        if len(group) != 3:
            raise ValueError("B 每个区组须有且仅有 I、X、XX 各一行")
        blocks.append({"block_id": block_id, **_summary(group)})
    return {"run_id": rows[0]["run_id"], "pulse_ns": pulse, **_summary(rows), "blocks": blocks}


def analyze(scan: bytes, check: bytes | None = None, pulse_ns: float | None = None) -> dict:
    """Parse raw CSV bytes. B never influences the calibration estimate."""
    if pulse_ns is not None:
        pulse_ns = _number(pulse_ns, "pulse_ns")
        if not pulse_ns:
            raise ValueError("冻结的单脉冲时长须大于 0")
    elif check is not None:
        raise ValueError("验证前请先冻结 pulse_ns")
    rows = _rows(scan, SCAN_HEADER)
    sample, run = rows[0]["sample_serial"], rows[0]["run_id"]
    check_rows = _rows(check, CHECK_HEADER) if check is not None else []
    validation = _validate(check_rows, sample, run, pulse_ns) if check_rows else None
    fit, prediction = _fit(rows)
    warnings = [
        "半周期只在近共振矩形脉冲且忽略边沿与相位误差时可作 π 时长估计。须按硬件时钟和实际波形确认。",
        "标准误仅反映局部拟合，无法排除混叠、区组漂移、时基及读出系统误差。",
    ]
    if any(r["n_other"] for r in rows + check_rows):
        warnings.append("存在 n_other，保留全部 shots 作分母。仅报告判 1 比例，须另查泄漏与未分类事件。")
    if fit["r2"] < 0.9 or fit["cycles"] < 3 or fit["unique_times"] < 5 * fit["cycles"]:
        warnings.append("建议扩大扫描范围或增加采样密度，检查拟合残差与振荡周期。")
    if prediction.min() < 0 or prediction.max() > 1:
        warnings.append("部分拟合值超出 [0, 1]，请复核模型适用性和读出标定。")
    fit_blocks = []
    groups = _group(rows)
    for block_id, group in groups.items():
        try:
            block_fit = fit if len(groups) == 1 else _fit(group)[0]
            fit_blocks.append({"block_id": block_id, "fit": block_fit, "error": None})
        except ValueError as exc:
            fit_blocks.append({"block_id": block_id, "fit": None, "error": str(exc)})
    if any(b["error"] for b in fit_blocks):
        warnings.append("存在无法单独拟合的标定区组，请检查分组明细。")
    if validation:
        warnings.append("95% 区间按独立计数估算，合并前须检查各区组漂移。仅凭 Z 基读出无法判断旋转轴或门保真度。")
        if len(validation["blocks"]) < 3:
            warnings.append("验证少于三个区组，难以检查重复性和漂移。")
    points = []
    for row, fitted in zip(rows, prediction):
        observed = row["n1"] / row["shots"]
        points.append({
            **{k: row[k] for k in ("block_id", "duration_ns", *COUNTS)},
            "observed": observed, "fitted": float(fitted), "residual": observed - float(fitted),
            "other_fraction": row["n_other"] / row["shots"],
        })
    return {
        "sample_serial": sample, "run_id": run, "drive_hz": rows[0]["drive_hz"],
        "fit": fit, "fit_blocks": fit_blocks, "pulse_ns": pulse_ns,
        "points": sorted(points, key=lambda p: (p["duration_ns"], p["block_id"])),
        "warnings": warnings, "validation": validation,
    }
