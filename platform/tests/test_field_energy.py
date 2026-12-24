"""Electrostatic terminations and conditional Q1 spectrum on numerical fixtures."""

import json
import math

import numpy as np
import pytest

from app.v2 import device_solver, field_energy as energy, field_solver


M = [[75., -10., -5.], [-10., 55., -8.], [-5., -8., 20.]]
BASE = {"ic1_na": 20., "ic2_na": 18., "flux_phi0": .1, "junction_ff": 5., "termination": "grounded"}


def test_grounded_preserves_design_and_counts_junction_once():
    r = energy.predict(M, BASE)
    assert r["status"] == "predicted" and r["can_transfer"] and r["convergence"]["passed"]
    assert r["inputs"] == {k: device_solver.EXAMPLE[k] for k in device_solver.REQUIRED}
    assert r["mutual_ff"] == pytest.approx({"q1_r1": 10., "q1_xy": 5., "r1_xy": 8.})
    assert r["ground_ff"] == pytest.approx({"Q1": 60., "R1": 37., "XY": 7.})
    assert r["grounded"] == ["R1", "XY"] and r["floating"] == []
    check = device_solver.solve(r["inputs"])
    for key in ("f01_ghz", "f12_ghz", "anharmonicity_mhz", "ec_ghz", "ej_over_ec"):
        assert r["spectrum"][key] == pytest.approx(check[key], abs=1e-7)
    json.dumps(r, allow_nan=False)


@pytest.mark.parametrize("mode,names", [("floating_r1", ["R1"]), ("floating_both", ["R1", "XY"])])
def test_schur_complement_and_zero_charge(mode, names):
    r = energy.predict(np.array(M), {**BASE, "termination": mode})
    single = 75. - 100./55.
    expected = 1./np.linalg.inv(M)[0, 0] if len(names) == 2 else single
    assert r["geometry_ff"] == pytest.approx(expected)
    assert r["capacitance_ff"] == pytest.approx(expected + 5.)
    assert r["floating"] == names
    assert r["geometry_ff"] < M[0][0]
    potentials = r["node_potential_v"]
    voltage = np.array([potentials[key] for key in field_solver.TERMINALS])
    charges = M @ voltage
    assert charges[0] == pytest.approx(expected)
    for i, name in enumerate(field_solver.TERMINALS[1:], 1):
        if name in names:
            assert charges[i] == pytest.approx(0.)
        else:
            assert voltage[i] == 0.


def test_grounded_design_limit_survives_matrix_normalization():
    matrix = np.diag([1000., 1159., 35.])
    r = energy.predict(matrix, {**BASE, "junction_ff": 0.})
    assert r["capacitance_ff"] == 1000. and r["can_transfer"]


def test_extended_capacitance_preserved_with_larger_charge_basis():
    r = energy.predict(np.array(M)*24, BASE)
    assert r["inputs"]["capacitance_ff"] == 1805
    assert r["status"] == "predicted" and not r["can_transfer"]
    assert r["spectrum"]["ec_ghz"] == pytest.approx(19.37022932466/1805)
    assert r["convergence"]["check_ncut"] > r["convergence"]["ncut"]
    assert r["convergence"]["max_delta_mhz"] <= r["convergence"]["tolerance_mhz"]
    with pytest.raises(ValueError):
        device_solver.solve(r["inputs"])


def test_low_ratio_warning_and_no_added_shunt():
    r = energy.predict(M, {**BASE, "junction_ff": 0., "flux_phi0": .5, "ic1_na": 18.})
    assert r["spectrum"]["ej_over_ec"] < 1e-9
    assert r["spectrum"]["f12_ghz"] == pytest.approx(0., abs=1e-9)
    assert r["geometry_ff"] == r["capacitance_ff"]
    assert any("EJ,eff/EC" in item for item in r["warnings"])


def test_cutoff_drift_does_not_silently_produce_a_spectrum():
    r = energy.predict(np.eye(3)*1e6, {**BASE, "flux_phi0": 0., "ic1_na": 500., "ic2_na": 500.})
    assert r["status"] == "blocked" and not r["can_transfer"]
    assert not r["convergence"]["passed"] and r["spectrum"] is None
    assert r["convergence"]["max_delta_mhz"] > r["convergence"]["tolerance_mhz"]
    assert r["geometry_ff"] == 1e6 and r["reason"]


@pytest.mark.parametrize("matrix", [
    np.eye(2), [[1, 2, 3], [4], []], np.zeros((3,3)), np.diag([10, -2, 1]),
    np.diag([1., 0., 3.]), [[1,-1,0], [-1,1,0], [0,0,1]], np.diag([1., math.nan, 3.]),
    [[10,0,0], [0,1,-2], [0,-2,10]], [[1,.1,0],[.1,1,0],[0,0,1]],
    [[10.,-2,0],[-1,10,0],[0,0,1]], [[True,0,0],[0,1,0],[0,0,1]],
    [["10",0,0],[0,1,0],[0,0,1]],
])
def test_invalid_maxwell_rejected(matrix):
    with pytest.raises(ValueError):
        energy.predict(matrix, BASE)


@pytest.mark.parametrize("changes", [
    {"junction_ff": -1}, {"junction_ff": "4"}, {"ic1_na": True}, {"ic2_na": 0},
    {"ic1_na": math.inf}, {"flux_phi0": 1.1}, {"termination": "other"}, {"termination": []},
    {"capacitance_ff": 44},
])
def test_invalid_circuit_rejected(changes):
    with pytest.raises(ValueError):
        energy.predict(M, {**BASE, **changes})


def test_slab_to_charge_model():
    mask = np.zeros((64,64), np.uint8)
    mask[22:42, 22:40], mask[45:50, 22:40], mask[26:36, 15:18] = 1, 2, 3
    slab = field_solver.solve(mask, 1024., {"epsilon_r": 11.7, "substrate_um": 430., "lid_um": 500.})
    r = energy.predict(slab["matrix_ff"], BASE)
    assert r["status"] == "predicted" and r["convergence"]["passed"]
    assert r["mutual_ff"]["q1_r1"] > 0.
    assert r["geometry_ff"] == pytest.approx(slab["matrix_ff"][0][0])
    assert r["spectrum"]["f01_ghz"] > 0.
