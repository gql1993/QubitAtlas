"""Check the offline model against independent analytical and matrix solutions."""

import json
import math
from itertools import repeat

import numpy as np
import pytest

from app.v2.rabi_model import simulate, transmon


def test_resonant_x_and_xx_on_default_grid():
    prediction = simulate(20, 0, 50)
    json.dumps(prediction, allow_nan=False)
    points = prediction["points"]
    assert prediction["solver"] == "QuTiP"
    assert prediction["on_resonance_pi_ns"] == 25
    assert prediction["undersampled"] is False
    assert points[0]["duration_ns"] == 0
    assert points[-1]["duration_ns"] == 50
    assert [points[i]["p1"] for i in [0, len(points) // 2, -1]] == pytest.approx(
        [0, 1, 0], abs=1e-12
    )


@pytest.mark.parametrize("detuning", [-12.0, 12.0])
def test_absolute_nonuniform_durations_preserve_order_and_replicates(detuning):
    times = np.array([10, 11.6, 32.7, 12.8, 10, 520])
    result = simulate(16, detuning, 520, times)
    assert result["generalized_mhz"] == pytest.approx(20)
    assert result["peak_p1"] == pytest.approx(0.64)
    assert [p["duration_ns"] for p in result["points"]] == times.tolist()
    expected = 0.64 * np.sin(np.pi * 20 * times / 1000) ** 2
    assert [p["p1"] for p in result["points"]] == pytest.approx(expected, abs=1e-12)


def test_default_grid_cost_is_bounded_and_coarse_sampling_flagged():
    prediction = simulate(1000, -1000, 1e6)
    assert prediction["undersampled"] is True
    assert len(prediction["points"]) == 5001
    assert all(0 <= p["p1"] <= 1 for p in prediction["points"])


@pytest.mark.parametrize(
    "parameters",
    [
        (0, 0, 500), (True, 0, 500), (math.inf, 0, 500),
        (1, math.nan, 500), (1, 1001, 500), (1, 0, -100),
        (1, 0, 50, []), (1, 0, 50, [51]), (1, 0, 50, [math.nan]),
        (1, 0, 50, "10"), (1, 0, 50, repeat(0)),
    ],
)
def test_invalid_inputs_and_unbounded_generators(parameters):
    with pytest.raises(ValueError):
        simulate(*parameters)


@pytest.mark.parametrize("i1,i2,c,flux", [(20, 18, 80, 0.1), (500, 500, 1000, 0)])
def test_squid_spectrum_against_larger_charge_basis(i1, i2, c, flux):
    result = transmon(i1, i2, c, flux)
    json.dumps(result, allow_nan=False)
    # Independent phasor sum (nA) and SI-to-GHz factors for EJ/h and EC/h.
    ej = 0.49668351077667555 * abs(i1 + i2 * np.exp(2j * np.pi * flux))
    ec = 19.37022932465912 / c
    assert result["ej_eff_ghz"] == pytest.approx(ej)
    assert result["ec_ghz"] == pytest.approx(ec)
    charge = np.arange(-80, 81)
    hopping = np.diag(np.full(charge.size - 1, -ej / 2), k=1)
    matrix = np.diag(4 * ec * charge**2) + hopping + hopping.T
    f01, f12 = np.diff(np.linalg.eigvalsh(matrix)[:3])
    assert result["f01_ghz"] == pytest.approx(f01, abs=1e-9)
    assert result["anharmonicity_mhz"] == pytest.approx((f12 - f01) * 1000, abs=1e-6)


def test_squid_half_flux_cancellation_and_invalid_inputs():
    result = transmon(20, 20, 80, -0.5)
    assert result["ej_eff_ghz"] == pytest.approx(0, abs=1e-12)
    assert result["f01_ghz"] == pytest.approx(4 * result["ec_ghz"])
    with pytest.raises(ValueError, match="capacitance_ff"):
        transmon(20, 20, 0, 0.1)
    with pytest.raises(ValueError, match="flux_phi0"):
        transmon(20, 20, 80, math.inf)
