"""Single-objective searches against a verified drawing. No text-to-code path."""
from __future__ import annotations

import math
import re
import unicodedata

from . import draft_assist

_FIELDS = {
    "p1": ("末态激发概率", "", {"%": .01, "个百分点": .01, "": 1.}),
    "mutual_ff": ("R1–Q1 互电容", "fF", {"ff": 1., "pf": 1000., "飞法": 1., "皮法": 1000.}),
    "capacitance_ff": ("总岛电容", "fF", {"ff": 1., "pf": 1000., "飞法": 1., "皮法": 1000.}),
    "f01_ghz": ("工作频率 f₀₁", "GHz", {"ghz": 1., "mhz": .001, "吉赫": 1., "兆赫": .001}),
}
_NAMES = {
    "p1": r"(?:末态|结束时)?(?:激发态?概率|激发态布居|p1)",
    "mutual_ff": r"(?:(?:r1(?:和|与|[-–/])q1|q1(?:和|与|[-–/])r1)的?)?(?:互电容|耦合电容)",
    "capacitance_ff": r"(?:总岛电容|总电容|岛总电容|cσ)",
    "f01_ghz": r"(?:q1的?)?(?:量子比特频率|工作频率|跃迁频率|f01)",
}
_NUMBER = r"(?:[0-9]{1,7}(?:\.[0-9]{1,10})?|\.[0-9]{1,10})"
_SYSTEM = """判读一项工程反向设计目标。只返回 JSON 对象，键为 metric、target、tolerance。
metric 选 p1、mutual_ff、capacitance_ff 或 f01_ghz。概率统一为 0 至 1，电容用 fF，频率用 GHz。
容差为同单位的绝对值。不明确时返回 {}，禁止提供操作命令。"""


def parse(prompt, mode, use_model=False):
    """Units and the complete scope must be explicit even with model consensus."""
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", prompt).lower()).rstrip("。")
    prefix = r"(?:请)?(?:通过调整(?:xy)?脉宽|通过调整(?:r1与q1的)?间隙)?(?:希望|让|将|使|把)?(?:目标|目标为)?"
    suffix = (rf"(?:目标|目标值)?(?:调至|调到|调整到|达到|设为|控制在|为|到|=|:)?({_NUMBER})([a-z%飞法皮吉赫兆]*)"
              rf"(?:,?(?:误差|容差|允许误差)(?:为|:|=)?(?:±)?|±|\+/-)({_NUMBER})([a-z%飞法皮吉赫兆个百分点]*)")
    for metric, name in _NAMES.items():
        if (mode == "pulse") != (metric == "p1"):
            continue
        if ("间隙" in s and mode == "pulse") or ("脉宽" in s and mode != "pulse"):
            continue
        m = re.fullmatch(prefix + name + suffix, s)
        if m:
            break
    else:
        sample = "末态激发概率 95% ± 0.1%" if mode == "pulse" else "互电容 46 fF ± 2 fF"
        raise ValueError(f"请输入与底图匹配的单一目标和绝对容差，例如“{sample}”。")
    label, unit, scales = _FIELDS[metric]
    value, a, tol, b = m.groups()
    if (a not in scales or b not in scales or a == "个百分点" or
            metric == "p1" and (bool(a) != bool(b))):
        raise ValueError("请同时标明目标和容差的单位。概率可同时使用小数或百分数。")
    target, tolerance = float(value)*scales[a], float(tol)*scales[b]
    if metric == "p1":
        if target > 1 or not 0 < tolerance <= 1:
            raise ValueError("激发概率应在 0 到 1 之间，绝对容差应大于零且不超过 1。")
    elif not 0 < tolerance < target:
        raise ValueError("目标值必须为正，绝对容差应大于零且小于目标值。")
    if use_model:
        model = draft_assist._model(prompt, {"mode": mode}, system=_SYSTEM)
        if not (isinstance(model, dict) and set(model) == {"metric","target","tolerance"}
                and model["metric"] == metric and all(type(model[k]) in (int,float)
                    and math.isclose(model[k], v, rel_tol=1e-9, abs_tol=1e-12)
                    for k,v in (("target",target),("tolerance",tolerance)))):
            raise ValueError("本机模型与独立解析的工程目标不一致，已停止搜索。")
    return dict(metric=metric, label=label, unit=unit, target=target, tolerance=tolerance,
                prompt=prompt, engine="local_model" if use_model else "local_rules",
                model=draft_assist.capabilities()["model_name"] if use_model else None)


def _next_gap(lo, hi, points):
    """Use a safeguarded secant inside a bracket, otherwise split an unsampled interval."""
    available = set(range(lo, hi + 1)) - points.keys() - {130}
    if not available:
        return None
    inside = sorted(k for k in points if lo <= k <= hi)
    if not inside or min(available) < inside[0]:
        return min(available), "探查允许范围下端"
    if max(available) > inside[-1]:
        return max(available), "探查允许范围上端"
    spans = [(a,b) for a,b in zip(inside,inside[1:]) if any(a < g < b for g in available)]
    bracket = [(a,b) for a,b in spans if points[a]["error"]*points[b]["error"] < 0]
    if bracket:
        left,right = min(bracket, key=lambda t: max(abs(points[x]["error"]) for x in t))
        x,y = points[left]["error"],points[right]["error"]
        fraction = max(.25, min(.75, x / (x-y)))
        reason = "目标两侧插值后重画并求解"
    else:
        left,right = max(spans, key=lambda t: (t[1]-t[0], -min(abs(points[x]["error"]) for x in t)))
        fraction = .5
        reason = "加测未覆盖区间，检查非单调变化"
    expected = left + (right-left)*fraction
    return min((g for g in available if left < g < right), key=lambda x:(abs(x-expected),x)), reason


def _layout_row(point, goal, status, reason):
    key = goal["metric"]
    value = point[key]
    if value is None or not math.isfinite(value):
        raise ValueError("该候选缺少可核对的目标物理量，未作排名。")
    coarse = (point["mesh"]["coarse"] or {}).get(key)
    error = value - goal["target"]
    worst = max(abs(error), abs(coarse-goal["target"])) if coarse is not None else None
    return dict(parameter=point["gap_um"], value=value, error=error, coarse=coarse, worst=worst,
                in_band=abs(error) <= goal["tolerance"], both=worst is not None and worst <= goal["tolerance"],
                status=status, reason=reason, gds_sha256=point["gds_sha256"], mask_sha256=point["mask_sha256"],
                metrics={k:point[k] for k in ("mutual_ff","capacitance_ff","f01_ghz","anharmonicity_mhz")})


def layout_search(original, bounds, goal, budget, evaluate):
    lo,hi = map(int,bounds)
    observed, trials = {}, []
    baseline = None
    for _ in range(budget):
        choice = _next_gap(lo,hi,observed or {original:{"error":0}})
        if choice is None:
            break
        gap, reason = choice
        report = evaluate(gap)
        if baseline is None:
            baseline = observed[original] = _layout_row(report["before"],goal,"source","当前底稿")
        row = _layout_row(report["after"],goal,report["status"],reason)
        if row["parameter"] != gap or report["before"]["gds_sha256"] != baseline["gds_sha256"]:
            raise ValueError("候选与预期参数或原版图不一致。")
        trials.append(row)
        observed[gap] = row
    if not trials:
        raise ValueError("区间内没有可试改的整数间隙，请放宽范围。")
    def rank(row):
        return (row["worst"] is None, row["worst"] if row["worst"] is not None else abs(row["error"]),
                abs(row["error"]), abs(row["parameter"]-original))
    best = min(trials,key=rank)
    inside = lo <= original <= hi
    pick = None
    if inside and (baseline["both"] or rank(baseline) <= rank(best)):
        status, summary = "retain", "底稿的双网格结果已在目标范围内，或试改未改善最差偏差。建议保留底稿。"
    elif not best["both"]:
        status, summary = "outside", "本次试算没有候选同时在两档网格进入容差。可选择试改点作对照。"
    elif best["status"] != "consistent_trend":
        status, summary = "review", "有候选数值进入容差，但网格复核未通过。只供比较，需加密复核。"
    else:
        status, summary = "predicted", "候选在两档网格均进入容差，仍需完整电磁模型和实物验证。"
        pick = best["parameter"]
    warnings = ["只改变 R1–Q1 间隙。搜索未穷举全部几何，不能证明全局最优。"]
    if any(not 1 <= r["metrics"]["capacitance_ff"] <= 1000 for r in observed.values()):
        warnings.append("总岛电容超出 1–1000 fF 设计范围，勿将试算结果写回器件参数。")
        if pick is not None:
            status, summary, pick = "review", "候选数值进入容差，但总岛电容超出设计范围，仅作对照。", None
    if any(r["status"] != "consistent_trend" for r in trials):
        warnings.append("部分试改对网格敏感或未分辨。排序采用两档网格中较大的绝对偏差，不能作为性能结论。")
    return dict(baseline=baseline, candidates=trials, selected=pick, closest=best["parameter"], status=status,
                summary=summary, warnings=warnings, method="受限区间试改 · 双网格最大绝对偏差排序",
                medium=report["medium"], circuit=report["circuit"])


def pulse_search(original, bounds, goal, drive_mhz, detuning_mhz):
    from . import draft_pulse_search
    study = draft_pulse_search.search(original,bounds,goal["target"],goal["tolerance"],drive_mhz,detuning_mhz)
    def row(p):
        return dict(parameter=p["pulse_ns"], value=p["p1"], error=p["p1"]-goal["target"],
                    in_band=p["feasible"], reason=p.get("reason","当前底稿"))
    candidates = [row(p) for p in study["candidates"]]
    pick = study["selected"]
    return dict(baseline=row(study["baseline"]), candidates=candidates,
                selected=pick["pulse_ns"] if pick else None,
                closest=min(candidates, key=lambda p:abs(p["error"]))["parameter"] if candidates else None,
                **{k:study[k] for k in ("status","summary","method","warnings","step_ns","grid_count")})
