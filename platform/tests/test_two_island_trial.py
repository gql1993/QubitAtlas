"""Numerical controls with no SQ-01 data or project scope."""
import numpy as np
import pytest

from scripts.two_island_trial import checksum, evaluate, fixtures, validate


def test_swapping_rows_columns_and_labels():
    original=evaluate(fixtures()["coupled"])
    permuted=evaluate(fixtures()["permuted"])
    for doc in (original,permuted):
        assert doc.pop("sha256")==checksum(doc)
        assert doc["max_direct_delta_mhz"]<.001
        assert doc["max_cutoff_delta_mhz"]<.05
        assert doc["status"]=="numerical_trial"
    a,b=original["projected"],permuted["projected"]
    np.testing.assert_allclose(a["transitions_ghz"],b["transitions_ghz"],rtol=1.e-10)
    np.testing.assert_allclose(a["dressed_f01_ghz"],b["dressed_f01_ghz"][::-1],rtol=1.e-10)
    assert a["exchange_mhz"]==pytest.approx(b["exchange_mhz"])
    assert a["static_zz_mhz"]==pytest.approx(b["static_zz_mhz"])
    assert a["exchange_mhz"]>0 and abs(a["static_zz_mhz"])>1


def test_uncoupled_and_resonant_assignment():
    free=evaluate(fixtures()["uncoupled"])["projected"]
    assert free["exchange_mhz"]==pytest.approx(0.,abs=1.e-9)
    assert free["static_zz_mhz"]==pytest.approx(0.,abs=1.e-9)
    np.testing.assert_allclose(free["isolated_f01_ghz"],free["dressed_f01_ghz"])
    resonance=evaluate(fixtures()["resonance"])
    assert resonance["status"]=="review"
    coupled=resonance["projected"]
    assert coupled["static_zz_mhz"] is None and coupled["dressed_f01_ghz"] is None
    f1,f2=coupled["transitions_ghz"][:2]
    assert (f2-f1)*1000==pytest.approx(2*coupled["exchange_mhz"],rel=.005)


@pytest.mark.parametrize("matrix", [
    [[80,-1],[-3,80]],[[80,-80],[-80,80]],[[80,1],[1,80]],
    [[-3,-1],[-1,85]],[[40,-60],[-60,140]],[[80,0],[0,float("nan")]],
    [[True,0],[0,84]], [[80,0,0],[0,80,0]],
])
def test_invalid_matrix(matrix):
    with pytest.raises(ValueError):
        validate({**fixtures()["coupled"],"maxwell_ff":matrix})


@pytest.mark.parametrize("order",[["A","A"],["Q","B"],["A"]])
def test_invalid_label(order):
    with pytest.raises(ValueError):
        validate({**fixtures()["coupled"],"terminal_order":order})
