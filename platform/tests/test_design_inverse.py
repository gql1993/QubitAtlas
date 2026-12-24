"""Bounded search, locked controls, constraint direction and corner accounting."""

from itertools import product
import math

import pytest

from app.v2.design_analysis import DEFAULT_STEPS, EXAMPLE, KEYS, LIMITS, spectrum
from app.v2.design_inverse import inverse


TARGETS = {"f01_ghz": [4., 6.], "anharmonicity_mhz": [-350., -180.], "min_ej_over_ec": 20.}
BOUNDS = dict(zip(KEYS, [(10., 50.), (10., 50.), (50., 110.), (.5, .5)]))
LOCK = {key: (value, value) for key, value in EXAMPLE.items()}
ZERO = dict.fromkeys(KEYS, 0.)


def test_repeatable_project_flux_search_and_corner_recomputation():
    def solve():
        calls = []
        def checked(inputs):
            assert all(LIMITS[k][0] <= v <= LIMITS[k][1] for k, v in inputs.items())
            calls.append(inputs)
            return spectrum(inputs)
        result = inverse(EXAMPLE, BOUNDS, TARGETS, DEFAULT_STEPS, checked)
        assert result["evaluations"] == len(calls) <= 2200
        return result

    result = solve()
    assert result == solve()
    assert result["status"] == "feasible"
    options = result["candidates"]
    assert 2 <= len(options) <= 5 and options[0]["robust"]
    assert len({tuple(o["inputs"].values()) for o in options}) == len(options)
    order = [(not o["robust"], o["score"]) for o in options]
    assert order == sorted(order)
    for opt in options:
        values = opt["inputs"]
        assert values["flux_phi0"] == .5
        assert all(lo <= values[k] <= hi for k, (lo, hi) in BOUNDS.items())
        assert opt["feasible"] and not opt["violations"]
        assert spectrum(values) == opt["result"]
        points = [spectrum(dict(zip(KEYS, vals))) for vals in product(
            *[(values[k] - DEFAULT_STEPS[k], values[k] + DEFAULT_STEPS[k]) for k in KEYS])]
        corners = opt["corners"]
        assert corners["count"] == 16 and corners["invalid"] == 0
        assert corners["min_ej_over_ec"] == min(p["ej_over_ec"] for p in points)
        for key in ("f01_ghz", "anharmonicity_mhz"):
            assert corners[key] == [min(p[key] for p in points), max(p[key] for p in points)]
        assert corners["passed"] == sum(
            4 <= p["f01_ghz"] <= 6 and -350 <= p["anharmonicity_mhz"] <= -180 and p["ej_over_ec"] >= 20
            for p in points)
        assert opt["robust"] == (corners["passed"] == 16)


@pytest.mark.parametrize("key", KEYS)
def test_one_free_dimension_can_recover_a_narrow_target(key):
    desired = spectrum(EXAMPLE)
    targets = {"f01_ghz": [desired["f01_ghz"] - 1e-4, desired["f01_ghz"] + 1e-4],
               "anharmonicity_mhz": None, "min_ej_over_ec": 20.}
    bounds = {**LOCK, key: LIMITS[key]}
    result = inverse({**EXAMPLE, key: LIMITS[key][0]}, bounds, targets, ZERO, spectrum)
    assert result["status"] == "feasible"
    top = result["candidates"][0]
    assert top["robust"] and top["corners"]["count"] == 1
    assert abs(top["result"]["f01_ghz"] - desired["f01_ghz"]) <= 1e-4
    assert all(top["inputs"][k] == EXAMPLE[k] for k in KEYS if k != key)


def test_locked_nominal_is_distinct_from_satisfying_tolerances():
    mid = spectrum(EXAMPLE)["f01_ghz"]
    target = {**TARGETS, "f01_ghz": [mid - .001, mid + .001]}
    result = inverse(EXAMPLE, LOCK, target, {**ZERO, "capacitance_ff": 1.}, spectrum)
    assert len(result["candidates"]) == 1
    opt = result["candidates"][0]
    assert opt["feasible"] and not opt["robust"]
    assert opt["corners"]["count"] == 2 and opt["corners"]["passed"] == 0


def test_violations_and_nearest_point_remain_explicit():
    target = {"f01_ghz": [12., 15.], "anharmonicity_mhz": [180., 350.], "min_ej_over_ec": 400.}
    result = inverse(EXAMPLE, LOCK, target, ZERO, spectrum)
    assert result["status"] == "not_found" and len(result["candidates"]) == 1
    opt = result["candidates"][0]
    assert len(opt["violations"]) == 3
    assert not opt["feasible"] and not opt["robust"]
    assert math.isfinite(opt["score"]) and opt["score"] > 0


def test_four_open_controls_and_joint_target():
    target = {**TARGETS, "f01_ghz": [4.999, 5.001], "anharmonicity_mhz": [-270.1, -269.9]}
    result = inverse(EXAMPLE, LIMITS, target, DEFAULT_STEPS, spectrum)
    assert result["status"] == "feasible" and result["evaluations"] <= 2200
    for opt in result["candidates"]:
        assert 4.999 <= opt["result"]["f01_ghz"] <= 5.001
        assert -270.1 <= opt["result"]["anharmonicity_mhz"] <= -269.9


def test_invalid_corners_cannot_pass_by_clipping():
    bounds = {**LOCK, "flux_phi0": (1., 1.)}
    opt = inverse(EXAMPLE, bounds, TARGETS, DEFAULT_STEPS, spectrum)["candidates"][0]
    assert opt["feasible"] and not opt["robust"]
    assert opt["corners"]["invalid"] == 8 and opt["corners"]["count"] == 16
    opt = inverse(EXAMPLE, LOCK, TARGETS, {**ZERO, "flux_phi0": 2.}, spectrum)["candidates"][0]
    assert opt["corners"]["invalid"] == 2 and opt["corners"]["f01_ghz"] is None
    assert opt["corners"]["min_ej_over_ec"] is None
