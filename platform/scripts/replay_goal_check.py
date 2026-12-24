"""Check the executed point of an inverse-design study, without the web app.

The caller supplies feedback independently recomputed from the actual CAD.
This does not replay other trial geometries, classify a prompt, prove a global
optimum, or authenticate the archive in place of an external report digest.
"""
from __future__ import annotations

from hashlib import sha256
import json
import math


def _require(condition, field):
    if not condition:
        raise ValueError(f"目标反推复核未通过，检查 {field}")


def _number(value):
    _require(type(value) in (float, int) and math.isfinite(value), "有限数值")
    return value


def _match(actual, expected, field):
    if isinstance(expected, dict):
        _require(isinstance(actual, dict) and actual.keys() == expected.keys(), field)
        for k in expected:
            _match(actual[k], expected[k], field + "." + k)
    elif type(expected) in (int, float):
        _require(math.isclose(_number(actual), _number(expected), rel_tol=1e-7, abs_tol=1e-8), field)
    else:
        _require(type(actual) is type(expected) and actual == expected, field)


def _layout(row, feedback, side, metric, target, tol):
    point = feedback[side]
    _match(row["status"], "source" if side == "before" else feedback["status"], side + ".status")
    _match(row["mask_sha256"], point["mask_sha256"], side + ".mask_sha256")
    # KLayout may rewrite timestamps when regenerating a trial. Only the
    # source GDS is byte-identical by construction. The caller separately
    # pins the executed GDS bytes and verifies its full geometry.
    if side == "before":
        _match(row["gds_sha256"], point["gds_sha256"], side + ".gds_sha256")
    _match(row["metrics"], {k: point[k] for k in (
        "mutual_ff", "capacitance_ff", "f01_ghz", "anharmonicity_mhz")}, side + ".metrics")
    coarse = (point["mesh"]["coarse"] or {}).get(metric)
    _match(row["coarse"], coarse, side + ".coarse")
    worst = None if coarse is None else max(abs(row["value"] - target), abs(row["coarse"] - target))
    _match(row["worst"], worst, side + ".worst")
    _require(row["both"] is (worst is not None and worst <= tol), side + ".both")


def _verify(study, feedback, selection):
    material = {k: v for k, v in study.items() if k != "sha256"}
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    _require(sha256(raw.encode()).hexdigest() == study["sha256"], "study.sha256")
    mode, goal = study["mode"], study["goal"]
    _require(mode in ("pulse", "layout") and mode == feedback["kind"], "mode")
    pulse = mode == "pulse"
    metric = goal["metric"]
    target, tol = _number(goal["target"]), _number(goal["tolerance"])
    lo, hi = map(_number, study["bounds"])
    rows = study["candidates"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= 6, "candidates")
    if pulse:
        key, digits = "pulse_ns", 3
        _require(metric == "p1" and goal["unit"] == "" and 0 <= target <= 1 and 0 < tol <= 1, "goal")
        _require(1 <= lo < hi <= 42 and study["budget"] is None, "bounds")
        _require(study["step_ns"] == .001 and study["grid_count"] == round((hi-lo)*1000) + 1, "grid_count")
        _match(study["settings"], {k: feedback[k] for k in ("drive_mhz", "detuning_mhz")}, "settings")
    else:
        key, digits = "gap_um", 0
        units = {"mutual_ff": "fF", "capacitance_ff": "fF", "f01_ghz": "GHz"}
        _require(metric in units and goal["unit"] == units[metric] and 0 < tol < target, "goal")
        _require(50 <= lo < hi <= 250, "bounds")
        _require(type(study["budget"]) is int and max(2, len(rows)) <= study["budget"] <= 6, "budget")
        _require(feedback["grid"] in (512, 768), "grid")
        _match(study["settings"], {"grid": feedback["grid"]}, "settings")
        for k in ("medium", "circuit"):
            _match(study[k], feedback[k], k)
    _require(round(lo, digits) == lo and round(hi, digits) == hi, "bounds")
    params = [_number(r["parameter"]) for r in rows]
    _require(len(set(params)) == len(params) and all(
        lo <= p <= hi and round(p, digits) == p and p != feedback["before"][key]
        and (pulse or p != 130) for p in params), "candidates.parameter")
    chosen = _number(selection["parameter"])
    _require(chosen in params and chosen == _number(feedback["after"][key]), "selection.parameter")
    row = rows[params.index(chosen)]
    for side, recorded in (("before", study["baseline"]), ("after", row)):
        point = feedback[side]
        _require(_number(recorded["parameter"]) == _number(point[key]), side + "." + key)
        _match(recorded["value"], _number(point[metric]), side + ".value")
        # Check archived decisions using archived values. Cross-platform
        # solver roundoff at a tolerance boundary must not flip a decision.
        error = recorded["value"] - target
        _match(recorded["error"], error, side + ".error")
        inside = abs(error) <= tol and (not pulse or lo <= point[key] <= hi)
        _require(recorded["in_band"] is inside, side + ".in_band")
        if not pulse:
            _layout(recorded, feedback, side, metric, target, tol)
    _match(selection["value"], feedback["after"][metric], "selection.value")
    _match(selection["error"], selection["value"] - target, "selection.error")
    _require(selection["trial_rechecked"] is True, "selection.trial_rechecked")
    pick = study["selected"]
    _require(selection["chosen_by_search"] is (chosen == pick), "selection.chosen_by_search")
    if pick is not None:
        _require(_number(pick) in params, "selected")
        recommendation = rows[params.index(pick)]
        _require(recommendation["in_band"] is True, "selected.in_band")
        if not pulse:
            _require(recommendation["both"] is True and recommendation["status"] == "consistent_trend"
                     and all(1 <= _number(x["metrics"]["capacitance_ff"]) <= 1000
                             for x in [study["baseline"], *rows]), "selected.both")
    allowed = ("already_met", "unreachable") if pulse else ("retain", "outside", "review")
    if pick is not None:
        allowed = ("feasible",) if pulse else ("predicted",)
    _require(study["status"] in allowed, "status")
    if pulse:
        _require(study["baseline"]["in_band"] is (study["status"] == "already_met"), "baseline.in_band")
    return {"ok": True, "sha256": study["sha256"], "metric": metric, "target": target, "tolerance": tol,
            "parameter": chosen, "value": row["value"], "error": row["error"], "in_band": row["in_band"],
            "both": row.get("both") if not pulse else None, "chosen_by_search": selection["chosen_by_search"]}


def verify(study, feedback, selection):
    """Return the checked point, including whether the search recommended it."""
    try:
        return _verify(study, feedback, selection)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError("反推报告或复算结果缺少有效字段") from exc
