"""Constrained end-of-XY population design, independent of a live project."""
import json
import math

import numpy as np
import pytest

from app.v2 import draft_feedback, draft_pulse_search as pulse, draft_timing
from test_draft_timing import _example


def test_resonant_shortlist_is_editable_and_minimal_on_entire_dxf_grid():
    raw = _example()
    info = draft_timing.recognize(raw)
    result = pulse.search(info["pulse_ns"], info["editable_range_ns"], .90, .005)
    assert result["status"] == "feasible"
    assert result["baseline"]["pulse_ns"] == 40.
    assert result["grid_count"] == 41_001 and result["step_ns"] == .001
    assert result["goal"] == {"target_p1": .9, "tolerance": .005, "drive_mhz": 30.,
                              "detuning_mhz": 0., "limits": [1., 42.]}
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    rows = result["candidates"]
    assert result["selected"] == rows[0]
    assert [r["pulse_ns"] for r in rows] == [32.534, 32.317]
    assert all(r["feasible"] for r in rows)
    assert any("门保真度" in warning for warning in result["warnings"])
    widths = np.arange(1000, 42001) / 1000
    diff = np.abs(np.sin(math.pi * 30 * info["normalized_area"] * widths / 1000)**2 - .90)
    allowed = widths[diff <= .005]
    assert rows[0]["pulse_ns"] == allowed[np.argmin(abs(allowed - 40.))]
    assert rows[1]["pulse_ns"] == widths[np.argmin(diff)]
    for row in rows:
        edited = draft_timing.edit(raw, row["pulse_ns"])
        verified = draft_timing.recognize(edited["dxf"])
        assert verified["read_start_ns"] == 42
        checked = draft_feedback.compare_pulse(info["pulse_ns"], verified["pulse_ns"])
        assert row["p1"] == checked["after"]["p1"]
        assert row["error"] == abs(row["p1"] - .90) <= .005
        assert row["delta_ns"] == pytest.approx(verified["pulse_ns"] - info["pulse_ns"])


def test_nonzero_detuning_changes_reachability_and_keeps_correct_boundary():
    missed = pulse.search(40, [1, 42], .9, .005, 30., 10.)
    assert missed["status"] == "unreachable" and missed["selected"] is None
    assert not missed["baseline"]["feasible"]
    best = missed["candidates"][0]
    assert not best["feasible"] and best["pulse_ns"] == 37.513
    assert best["p1"] == pytest.approx(.8423520954, abs=1e-8)
    fit = pulse.search(40, [1, 42], .64, .003, 30., -10.)
    assert fit["status"] == "feasible"
    row = fit["selected"]
    assert row["pulse_ns"] == 25.298 and row["feasible"]
    comparison = draft_feedback.compare_pulse(row["pulse_ns"], 25.299, 30., -10.)
    assert row["p1"] == comparison["before"]["p1"]
    assert abs(comparison["after"]["p1"] - .64) > .003
    reflected = pulse.search(40, [1, 42], .64, .003, 30., 10.)
    assert reflected["selected"]["pulse_ns"] == row["pulse_ns"]
    assert reflected["selected"]["p1"] == pytest.approx(row["p1"], abs=1e-10)


@pytest.mark.parametrize("limits, status, expected", [
    ([1, 42], "already_met", None),
    ([40, 40], "already_met", None),
    ([40.08, 40.09], "feasible", 40.08),
    ([39.99, 39.999], "feasible", 39.999),
    ([41., 41.], "feasible", 41.),
    ([1., 10.], "unreachable", None),
])
def test_before_must_obey_bounds_to_qualify(limits, status, expected):
    result = pulse.search(40, limits, 1., .01)
    assert result["status"] == status
    assert result["baseline"]["feasible"] == (status == "already_met")
    if expected is None:
        assert result["selected"] is None
    else:
        assert result["selected"]["pulse_ns"] == expected
    assert all(limits[0] <= x["pulse_ns"] <= limits[1] and x["pulse_ns"] != 40.
               for x in result["candidates"])


def test_multiple_oscillations_ranked_and_limited():
    out = pulse.search(22., [1., 42.], .5, .01, 500., 2.)
    rows = out["candidates"]
    assert 2 < len(rows) <= 6
    assert len(set(x["pulse_ns"] for x in rows)) == len(rows)
    assert all(x["feasible"] and x["pulse_ns"] != 22 for x in rows)
    assert out["selected"] == rows[0]
    assert rows == sorted(rows, key=lambda r: (abs(r["delta_ns"]), r["error"], r["pulse_ns"]))


def test_large_detuning_interpolation_matches_direct_time_evolution():
    grid = np.arange(1000, 42001) / 1000
    estimate = pulse._screen(grid, 300., -270.)
    for i in (0, 947, 13124, 20578, 40999, 41000):
        actual = draft_feedback.compare_pulse(40, float(grid[i]), 300., -270.)["after"]["p1"]
        assert estimate[i] == pytest.approx(actual, abs=1e-8)
    single = pulse.search(40., [14.377, 14.377], 0., 1., 17., 10.)
    assert single["grid_count"] == 1 and single["selected"]["pulse_ns"] == 14.377


@pytest.mark.parametrize("args", [
    (False, [1, 42], .3, .01), (43., [1, 42], .3, .01), (40., [0, 42], .3, .01),
    (40., [1, 43], .3, .01), (40., [32, 31], .3, .01), (40., [1, 2, 3], .3, .01),
    (40., [1.0001, 1.0009], .3, .01), (40., None, .3, .01),
    (40., [1, 42], 1.1, .01), (40., [1, 42], float("nan"), .01),
    (40., [1, 42], .9, True), (40., [1, 42], .9, 0), (40., [1, 42], .9, 2),
    (40., [1, 42], .9, .01, -3.), (40., [1, 42], .9, .01, 30., float("inf")),
])
def test_invalid_bounds_fail_before_solver(args, monkeypatch):
    monkeypatch.setattr(pulse, "_screen", lambda *_: pytest.fail("unexpected simulation"))
    with pytest.raises(ValueError):
        pulse.search(*args)


def test_rejects_disagreement_between_screen_and_qubit_solver(monkeypatch):
    monkeypatch.setattr(pulse, "_screen", lambda widths, *_: np.full_like(widths, .9))
    with pytest.raises(ValueError, match="QuTiP"):
        pulse.search(40., [1., 3.], .9, .01)
