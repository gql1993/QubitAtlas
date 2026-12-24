"""Independent tensor-product and limiting checks for the joint SQUID/LC solution."""
from copy import deepcopy
import json
import math

import pytest

from app.v2 import circuit_quantum as solver, design_analysis

import numpy as np
from scipy.constants import elementary_charge,Planck,hbar
from scipy.linalg import eigvalsh

MAT = [[84., -4.], [-4., 104.]]
PARAMS = {"ic1_na":20., "ic2_na":18., "flux_phi0":.15, "inductance_nh":9.}


@pytest.fixture(scope="module")
def example():
    return solver.solve(MAT,PARAMS)


def direct(mat, params, cutoff=20, numbers=12):
    """Charge/Fock product with complex Josephson hops and unrotated charge quadrature."""
    e = elementary_charge
    inv = np.linalg.inv(np.asarray(mat) * 1e-15)
    l = params["inductance_nh"] * 1e-9
    omega = np.sqrt(inv[1,1] / l)
    charge = 2*e*np.arange(-cutoff, cutoff+1)
    step = np.diag(np.ones(len(charge)-1),k=1)
    ej = (params["ic1_na"] + params["ic2_na"] * np.exp(2j*np.pi*params["flux_phi0"])) * 1e-9*hbar/(2*e)
    hq = 0.5 * (inv[0,0]*np.diag(charge**2)-ej*step-ej.conjugate()*step.T)
    a = np.diag(np.sqrt(np.arange(1,numbers)), 1)
    qr = 1j * np.sqrt(hbar*omega/(2*inv[1,1])) * (a.T-a)
    hr = np.diag(hbar*omega*(np.arange(numbers)+.5))
    total = (np.kron(hq,np.eye(numbers)) + np.kron(np.eye(len(charge)),hr)
             + inv[0,1]*np.kron(np.diag(charge),qr))
    eigs = eigvalsh(total/(Planck*1e9), subset_by_index=(0,7))
    return eigs-eigs[0]


@pytest.mark.parametrize("flux", [.15, .175, .5])
def test_projected_spectrum_against_full_complex_charge_fock_basis(flux):
    # Independent 492-dimensional check. No parity blocks, pre-diagonalized
    # transmon, sqrt(EJ1^2+...) expression or quadrature rotation here.
    params = dict(PARAMS,flux_phi0=flux)
    result = solver.solve(MAT,params)["result"]
    spectrum = direct(MAT,params)
    assert [level["ghz"] for level in result["levels"]] == pytest.approx(spectrum, abs=5e-8, rel=0)
    if flux != .5:
        assert [result["lower_ghz"],result["upper_ghz"]] == pytest.approx(spectrum[1:3], abs=2e-10, rel=0)
    else:
        # The resonator branch is not the second excitation at this detuning.
        assert result["upper_ghz"] > spectrum[2] + 1


def test_example_anticrossing_and_branch_weights(example):
    result, curve = example["result"], example["curve"]["points"]
    assert result["g_mhz"] == pytest.approx(112.753929, abs=1e-6)
    assert result["split_mhz"] == pytest.approx(259.003249, abs=1e-6)
    assert result["ambiguous"]
    assert len(curve)==201 and (curve[0]["x"],curve[100]["x"],curve[-1]["x"]) == (-.5,0.,.5)
    minimum = min(curve, key=lambda p:p["split_mhz"])
    assert abs(minimum["x"]) == .175
    assert minimum["split_mhz"] == pytest.approx(223.064937, abs=1e-6)
    assert .45 < minimum["lower_q_weight"] < .55 and minimum["ambiguous"]
    assert curve[100]["lower_r_weight"] > .9 and curve[-1]["lower_q_weight"] > .9
    for sample, mirror in zip(curve,reversed(curve)):
        assert sample == dict(mirror,x=-mirror["x"])
        assert 0 < sample["y"] < sample["upper"]
        for band in ("lower", "upper"):
            wq = sample[band+"_q_weight"]
            wr = sample[band+"_r_weight"]
            assert 0 <= wq <= wq+wr <= 1.000000001
    # Check that the trace shift from the counter-rotating terms is present.
    assert abs(result["lower_ghz"]+result["upper_ghz"]-result["bare_q_ghz"]-result["bare_r_ghz"]) > 1.e-4


def _rebuild(data):
    packed = json.loads(json.dumps(data["hamiltonian"]["matrix"],allow_nan=False))
    assert packed["unit"] == "GHz" and packed["index_base"] == 0
    assert len(set(packed["basis"])) == packed["dimension"] == 80
    order = packed["bare_indices"]
    assert [packed["basis"][order[name]] for name in ("ground", "qubit", "resonator")] == [
        "|0,0⟩", "|1,0⟩", "|0,1⟩"]
    h = np.zeros((packed["dimension"],)*2)
    for row,col,value in packed["upper"]:
        assert 0 <= row <= col < packed["dimension"]
        assert h[row,col] == 0 and value != 0
        h[row,col] = h[col,row] = value
    assert h[order["ground"],order["ground"]] == 0
    eig, vec = np.linalg.eigh(h)
    relative = eig[:8]-eig[0]
    expected = data["result"]["levels"]
    np.testing.assert_allclose(relative, [row["ghz"] for row in expected], atol=1.e-10, rtol=0.)
    return vec,order


def test_rebuild_from_archived_real_matrix_and_check_states(example):
    vec, order = _rebuild(example)
    levels = example["result"]["levels"]
    for name, key in (("qubit","qubit_weight"),("resonator","resonator_weight")):
        np.testing.assert_allclose(vec[order[name],:8]**2, [r[key] for r in levels], atol=2e-10, rtol=0.)


@pytest.mark.parametrize("k,bias,ic2", [(0.,.12,18.), (4.,-.123,18.), (4.,-.5,20.)])
def test_rebuild_sparse_and_degenerate_workpoints(k,bias,ic2):
    result = solver.solve([[80+k,-k],[-k,100+k]],dict(PARAMS,flux_phi0=bias,ic2_na=ic2))
    _rebuild(result)
    if k == 0:
        assert all(i == j for i,j,_ in result["hamiltonian"]["matrix"]["upper"])


def test_charge_eigenvector_signs_cannot_change_matrix_archive(example,monkeypatch):
    original = solver.eigh_tridiagonal
    def flipped(*args, **kwargs):
        values, eigenvectors = original(*args, **kwargs)
        eigenvectors[:,::2] *= -1
        return values,eigenvectors
    monkeypatch.setattr(solver,"eigh_tridiagonal",flipped)
    assert solver.solve(MAT,PARAMS) == example


def test_analytic_coefficients_and_convergence(example):
    ham, result = example["hamiltonian"],example["result"]
    inverse = np.linalg.inv(np.array(MAT)*1.e-15)
    np.testing.assert_allclose(ham["inverse_cap_per_ff"],inverse*1.e-15)
    assert ham["ec_ghz"] == pytest.approx(elementary_charge**2*inverse[0,0]/(2*Planck*1e9))
    assert ham["fr_ghz"] == pytest.approx(math.sqrt(inverse[1,1]/9e-9)/(2*math.pi*1e9))
    assert abs(ham["coupling_ghz"])*ham["n01"]*1e3 == pytest.approx(result["g_mhz"])
    assert not ham["rotating_wave"]
    q = example["convergence"]
    assert q["passed"] and q["points"] == len(example["curve"]["points"])
    assert q["max_delta_mhz"] < q["tolerance_mhz"]
    assert all(q["expanded"][k] > v for k,v in q["base"].items())
    assert json.loads(json.dumps(example,allow_nan=False)) == example
    assert example == solver.solve(deepcopy(MAT), dict(PARAMS))


def test_zero_coupling_matches_independent_charging_and_lc_frequencies():
    params = dict(PARAMS,flux_phi0=.123456)
    solution = solver.solve([[80.,0],[0,100.]],params)
    curve = solution["curve"]["points"]
    assert len(curve) == 202
    assert any(p["x"] == params["flux_phi0"] for p in curve)
    resonator = 1e-9/(2*math.pi*math.sqrt(9e-9*100e-15))
    for p in curve:
        q = design_analysis.spectrum(dict(params,capacitance_ff=80.,flux_phi0=p["x"]))["f01_ghz"]
        assert p["g_mhz"] == 0
        assert [p["y"],p["upper"]] == pytest.approx(sorted([q,resonator]),abs=1e-9,rel=0)
        assert {p["lower_q_weight"],p["upper_q_weight"]} == {0.,1.}


def test_uncoupled_resonance_is_crossing_not_spurious_gap():
    f = design_analysis.spectrum(dict(PARAMS,capacitance_ff=80.))["f01_ghz"]*1e9
    inductance = 1e9/(100e-15*(2*math.pi*f)**2)
    data = solver.solve([[80.,0],[0,100.]],dict(PARAMS,inductance_nh=inductance))
    assert data["result"]["ambiguous"]
    assert abs(data["result"]["split_mhz"]) < 1e-6


def test_symmetric_half_flux_free_rotor_is_charge_degenerate():
    data = solver.solve(MAT,dict(PARAMS,ic2_na=20.,flux_phi0=.5))
    result = data["result"]
    assert data["hamiltonian"]["ej_eff_ghz"] == 0
    assert result["ambiguous"] and result["g_mhz"] == 0
    # Completing the oscillator square removes Aqr²/Arr from Aqq.
    rotor = (2*elementary_charge)**2/(2*84e-15*Planck*1e9)
    for i in (1,2):
        assert result["levels"][i]["ghz"] == pytest.approx(rotor,abs=2e-9,rel=0)
    assert any("简并" in w for w in data["warnings"])


def test_coordinate_reversal_and_junction_permutation_are_isospectral(example):
    swapped = dict(PARAMS,ic1_na=18.,ic2_na=20.)
    reverse = solver.solve([[84.,4.],[4.,104.]],swapped)
    assert reverse["hamiltonian"]["coupling_ghz"] == -example["hamiltonian"]["coupling_ghz"]
    assert reverse["curve"] == example["curve"]


@pytest.mark.parametrize("cap",[[], [1,2], [[1,1],[0,1]], [[1,1],[1,1]], [[1,-1.5],[-1.5,2]],
                                      [[1,0],[0,0]], [[math.inf,0],[0,1]], [[1,0],[0,True]],
                                      [[2,1.5],[1.5,2]], [[1,0],[0,.001]], [[1,0],[0,10001]]])
def test_matrix_shape_positive_definiteness_and_scope(cap):
    with pytest.raises(ValueError):
        solver.solve(cap,PARAMS)


@pytest.mark.parametrize("key,value", [("ic1_na",0), ("ic2_na",501), ("ic1_na", "20"), ("flux_phi0",.5001),
                                         ("inductance_nh",math.nan), ("inductance_nh",.01)])
def test_invalid_values(key,value):
    with pytest.raises(ValueError):
        solver.solve(MAT,dict(PARAMS,**{key:value}))


def test_reject_large_truncation_changes():
    with pytest.raises(ValueError, match="未收敛"):
        solver.solve([[130,-50],[-50,150]], PARAMS)
