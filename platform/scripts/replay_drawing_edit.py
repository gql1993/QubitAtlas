"""Recompute a drawing edit from the downloaded JSON and CAD originals, without a server.

For a timing report supply the two DXFs. For a layout supply the two GDS files
and optionally both DXFs. A separately trusted report hash also checks the outer
record, including its source references. A self-contained digest alone cannot
verify who created a report.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from numbers import Real
from pathlib import Path
import sys
import tempfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2 import device_solver, draft_feedback, draft_timing
from app.v2.cad_exchange import MAX_DXF_BYTES, compare_dxf
from scripts.cad_replay import require, verify_pair

RTOL = 1e-7
ATOL = 1e-8
SIDES = ("before", "after")
_UNPINNED = object()


def _load(path, expected):
    with Path(path).open("rb") as f:
        raw = f.read(MAX_DXF_BYTES + 1)
    require(0 < len(raw) <= MAX_DXF_BYTES, f"{path} 为空或超过 2 MiB")
    if expected is not _UNPINNED:
        require(sha256(raw).hexdigest() == expected, f"{path} SHA-256 不符")
    return raw


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 含重复字段")
    return obj


def _match(expected, actual, path):
    if isinstance(actual, dict):
        require(isinstance(expected, dict) and actual.keys() == expected.keys(), f"{path} 字段不同")
        for key, item in actual.items():
            _match(expected[key], item, f"{path}.{key}")
    elif isinstance(actual, list):
        require(isinstance(expected, list) and len(actual) == len(expected), f"{path} 数据长度不同")
        for n, item in enumerate(actual):
            _match(expected[n], item, f"{path}[{n}]")
    elif isinstance(actual, Real) and not isinstance(actual, bool):
        require(type(expected) in (int, float) and math.isfinite(actual)
                and math.isclose(expected, actual, rel_tol=RTOL, abs_tol=ATOL), f"{path} 数值超出复算容差")
    else:
        require(type(expected) is type(actual) and expected == actual, f"{path} 不一致")


def _pulse(edit, files):
    feedback = edit["feedback"]
    original, changed = [draft_timing._validated(raw) for raw in files]
    first, last = original[0], changed[0]
    require(first["editable"] and last["editable"] and last["working_copy"], "不是已支持的 Rabi 改图")
    for key in ("xy_handles", "xy_peak_drawing_units", "time_scale", "read_start_ns"):
        require(first[key] == last[key], f"时序图 {key} 发生非预期变化")
    require(draft_timing._untouched(original[1], first["xy_handles"]) ==
            draft_timing._untouched(changed[1], last["xy_handles"]), "非 XY 图元发生变化")
    # The inverse-design decision is verified separately against recomputed P1.
    evidence = dict(edit["readback"])
    if "study" in edit:
        evidence.pop("selection", None)
    _match(evidence, {"before": first, "after": last}, "readback")
    return draft_feedback.compare_pulse(first["pulse_ns"], last["pulse_ns"],
                                        feedback["drive_mhz"], feedback["detuning_mhz"])


def _layout(edit, files, dxfs):
    feedback = edit["feedback"]
    gaps = [feedback[side]["gap_um"] for side in SIDES]
    require(all(type(g) in (int, float) and int(g) == g for g in gaps), "间隙必须为整数微米")
    gaps = list(map(int, gaps))
    require(edit["readback"]["gap_checked_nm"] == 1000*gaps[1], "版图读回间距不一致")
    result = draft_feedback.compare_layout(*files, *gaps, feedback["grid"],
                                           medium=feedback["medium"], circuit=feedback["circuit"])
    if dxfs:
        require(__debug__, "请关闭 Python 优化模式以启用完整的跨格式核验")
        diff = compare_dxf(*dxfs)
        changed = [item for item in diff["layers"] if not item["match"]]
        require(diff["status"] == "changed" and [c["layer"] for c in changed] == ["D904_R1"]
                and all(diff[k] for k in ("ports_preserved", "dimensions_preserved", "blocks_preserved")),
                "DXF 存在超出计划的改动")
        _match(edit["readback"]["layers"], changed, "readback.layers")
        with tempfile.TemporaryDirectory() as temp:
            for dxf, gds, gap in zip(dxfs, files, gaps):
                verify_pair(dxf, gds, gap, Path(temp))
    return result


def replay(report, before, after, before_dxf=None, after_dxf=None, report_sha256=None):
    raw = _load(report, report_sha256 if report_sha256 is not None else _UNPINNED)
    edit = json.loads(raw, object_pairs_hook=_unique)
    feedback, intent = edit["feedback"], edit["intent"]
    material = {k: v for k, v in feedback.items() if k != "sha256"}
    require(device_solver.digest(material) == feedback["sha256"], "报告内的仿真结果 SHA-256 不符")
    mode = feedback["kind"]
    require(mode in {"layout", "pulse"} and intent["mode"] == mode, "报告类型与改图意图不匹配")
    require((before_dxf is None) == (after_dxf is None), "须同时提供两份 DXF")
    paths = (before, after)
    if mode == "pulse":
        require(before_dxf is None, "时序复算请直接将 DXF 作为 before 和 after")
        files = [_load(p, edit[side+"_sha256"]) for p, side in zip(paths, SIDES)]
        result = _pulse(edit, files)
        key = "pulse_ns"
    else:
        files = [_load(p, feedback[side]["gds_sha256"]) for p, side in zip(paths, SIDES)]
        dxfs = ([_load(p, edit[side+"_sha256"]) for p, side in zip((before_dxf, after_dxf), SIDES)]
                if before_dxf is not None else None)
        result = _layout(edit, files, dxfs)
        key = "gap_um"
    require(intent["parameter"] == key and intent["unit"] == ("ns" if mode == "pulse" else "µm"),
            "改图目标或单位不一致")
    _match(intent["before"], result["before"][key], "intent.before")
    _match(intent["target"], result["after"][key], "intent.target")
    _match(intent["delta"], result["delta"][key], "intent.delta")
    for name in ("status", "evidence_kind", *SIDES, "delta", "coarse_delta"):
        if name in result:
            _match(feedback[name], result[name], name)
    extra = {}
    require(("study" in edit) == (intent.get("engine") == "inverse_design"), "反推记录与方法不匹配")
    if "study" in edit:
        from scripts.replay_goal_check import verify
        require(edit["study"]["source_fingerprint"] == edit["fingerprint"], "反推底稿不一致")
        extra["selection"] = verify(edit["study"], result, edit["readback"]["selection"])
    return {
        **extra, "ok": True, "kind": mode, "status": result["status"], "summary": result["summary"],
        "report_sha256": sha256(raw).hexdigest(), "external_digest_checked": report_sha256 is not None,
        "feedback_sha256": feedback["sha256"], "recomputed_sha256": result["sha256"],
        "exact_feedback_digest": result["sha256"] == feedback["sha256"],
        "dxf_checked": mode == "pulse" or before_dxf is not None,
        "rtol": RTOL, "atol": ATOL, "delta": result["delta"], "warnings": result["warnings"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("report", "before", "after", "before-dxf", "after-dxf"):
        parser.add_argument("--" + option, type=Path, required=not option.endswith("-dxf"))
    parser.add_argument("--report-sha256", help="从独立归档取得的报告原件 SHA-256")
    args = parser.parse_args(argv)
    try:
        result = replay(**vars(args))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError, RuntimeError, ArithmeticError) as exc:
        print(json.dumps({"ok": False, "error": str(exc) or type(exc).__name__}, ensure_ascii=False),
              file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
