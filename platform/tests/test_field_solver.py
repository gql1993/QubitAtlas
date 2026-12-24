"""Benchmarks independent of any private drawing, manifest or hardware."""
import numpy as np
import pytest
from scipy.constants import epsilon_0

from app.v2 import field_solver as es, field_study as study

SLAB = dict(epsilon_r=11.7, substrate_um=4., lid_um=7.)


def pattern(n=16):
    mask = np.zeros((n, n), np.uint8)
    mask[2:6, 2:6] = 1
    mask[9:14, 2:4] = 2
    mask[4:10, 10:13] = 3
    mask[12:14, 7:12] = 4
    return mask


def test_plate_charge_and_upper_field():
    # For equal voltages, three strips covering the entire plane act as a single plate.
    n, side = 24, 60.
    mask = np.tile(np.repeat([1, 2, 3], n//3), (n, 1))
    result = es.solve(mask, side, SLAB)
    expected = epsilon_0 * 1e9 * side**2 * (11.7/4 + 1/7)
    np.testing.assert_allclose(np.sum(result["matrix_ff"], axis=0), expected/3, rtol=1e-10)
    k, _ = es.symbol(n, side/n, SLAB)
    plane = es._upper_field(np.ones_like(mask), k, side/n, 7., 2.)
    np.testing.assert_allclose(plane, 1000/7, rtol=1e-12)


def test_exact_slab_response_for_each_lateral_mode():
    # Independently diagonalise the 2-D periodic difference matrix (no FFT).
    n, dx = 8, 1.75
    eye = np.eye(n)
    lap = (2*eye - np.roll(eye, 1, 0) - np.roll(eye, -1, 0))/dx**2
    lam, modes = np.linalg.eigh(np.kron(lap, eye) + np.kron(eye, lap))
    k = np.sqrt(np.maximum(lam, 0))
    k[0] = 1e-14
    admittance = epsilon_0*1e9*dx**2*k*(11.7/np.tanh(k*4) + 1/np.tanh(k*7))
    op = (modes*admittance) @ modes.T
    mask = np.zeros((n, n), np.uint8)
    mask[1:4, 1:3], mask[5:7, 2:4], mask[2:4, 5:7], mask[6, 6] = 1, 2, 3, 4
    # Solve Dirichlet data on metal, zero charge in the gaps.
    terminals = (mask.ravel()[:, None] == np.arange(1, 4)).astype(float)
    gap = mask.ravel() == 0
    potential = terminals.copy()
    potential[gap] = np.linalg.solve(op[np.ix_(gap, gap)], -(op @ terminals)[gap])
    expected = terminals.T @ op @ potential
    got = es.solve(mask, n*dx, SLAB, display=True)
    np.testing.assert_allclose(got["raw_matrix_ff"], expected, atol=1e-9)
    for i, case in enumerate(got["field"]["excitations"]):
        np.testing.assert_allclose(np.ravel(case["potential_v"]), potential[:, i], atol=6e-8)
        assert np.min(case["field_kv_m"]) >= 0


def test_dimensional_scaling_and_permutation():
    mask = pattern()
    result = es.solve(mask, 28., SLAB, display=True)
    larger = es.solve(mask, 56., dict(SLAB, substrate_um=8., lid_um=14.), display=True)
    original = np.asarray(result["matrix_ff"])
    np.testing.assert_allclose(larger["matrix_ff"], 2*original, atol=1e-10)
    for case, twice in zip(result["field"]["excitations"], larger["field"]["excitations"]):
        np.testing.assert_allclose(case["field_kv_m"], 2*np.asarray(twice["field_kv_m"]), atol=2e-6)
    swapped = es.solve(np.array([0, 2, 1, 3, 4])[mask], 28., SLAB)
    np.testing.assert_allclose(swapped["matrix_ff"], original[[1, 0, 2]][:, [1, 0, 2]], atol=1e-10)
    assert result["max_residual"] < 2*es.RESIDUAL
    assert result["reciprocity_ff"] < 1e-8
    for d in result["excitations"]:
        assert d["charge_imbalance_fc"] < 1e-9
        assert d["planar_ground_fc"] < 0 and d["screen_charge_fc"] < 0


@pytest.mark.parametrize("mask,side,medium", [
    (np.zeros((8, 8)), 1., SLAB), (pattern()[:, :5], 1., SLAB),
    (pattern()+1, 1., SLAB), (pattern(), 0., SLAB), (pattern(), np.nan, SLAB),
    (pattern(), 1., dict(SLAB, epsilon_r=np.inf)), (pattern(), 1., dict(SLAB, lid_um=0.)),
])
def test_reject_invalid_domains(mask, side, medium):
    with pytest.raises(ValueError):
        es.solve(mask, side, medium)


def test_cannot_claim_mesh_check_when_coarse_net_disappears(monkeypatch):
    from app.v2 import field_geometry
    def sample(shape, n):
        if n == 128:
            raise ValueError("missing trace")
        return pattern()
    monkeypatch.setattr(field_geometry, "rasterize", sample)
    shape = {"side_um": 320., "gaps_um": {}}
    report = study.assemble(shape, {**study.defaults(), "grid": 256})
    assert report["mesh"]["coarse_matrix_ff"] is None
    assert report["mesh"]["delta_c_percent"] is None
    assert report["mesh"]["delta_f_mhz"] is None
    assert any("missing trace" in warning for warning in report["warnings"])
