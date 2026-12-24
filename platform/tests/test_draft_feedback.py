"""CAD feedback uses local generated GDS fixtures and no project database."""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest

from app.v2 import device_solver, draft_feedback as feedback
from scripts import sq01_geometry as geo


def _gds(tmp: Path, gap, **overrides):
    path = tmp / "feedback.gds"
    geo.export_gds(geo.geometry({"r1_q1_gap_um": gap, **overrides}), path)
    return path.read_bytes()


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pair")
    return _gds(folder, 130), _gds(folder, 160)


def _check_digest(report):
    material = json.loads(json.dumps(report, allow_nan=False))
    assert material.pop("sha256") == device_solver.digest(material)


def test_two_actual_layouts_and_coarse_check(pair):
    report = feedback.compare_layout(*pair, 130, 160)
    _check_digest(report)
    assert report["solver"]["terminal_order"] == ["Q1", "R1", "XY"]
    assert report["status"] == "mesh_sensitive"
    assert report["grid"] == 512
    assert report["evidence_kind"] == "concept"
    assert any("互电容" in w for w in report["warnings"])
    assert any("1000 fF" in w for w in report["warnings"])
    for side, stream, gap in zip(("before", "after"), pair, (130, 160)):
        row = report[side]
        assert row["gap_um"] == gap
        assert row["gds_sha256"] == hashlib.sha256(stream).hexdigest()
        assert row["mesh"]["coarse_grid"] == 256
        for result in (row, row["mesh"]["coarse"]):
            assert "field" not in result
            matrix = np.array(result["matrix_ff"])
            assert matrix.shape == (3, 3)
            assert np.allclose(matrix, matrix.T) and np.linalg.eigvalsh(matrix).min() > 0
            assert result["mutual_ff"] == pytest.approx(-matrix[0, 1])
            assert result["capacitance_ff"] == pytest.approx(matrix[0, 0])
            assert result["convergence"]["passed"]
            assert result["max_residual_v"] < 2e-10
    assert report["delta"]["gap_um"] == 30
    assert report["delta"]["mutual_ff"] == pytest.approx(-5.3024, abs=.001)
    assert report["delta"]["f01_mhz"] == pytest.approx(.90978, abs=.001)
    assert report["coarse_delta"]["f01_mhz"] == pytest.approx(1.15036, abs=.001)


def test_subpixel_motion_is_unresolved(tmp_path, pair):
    # Real 1 µm change, but the closest sampled metal edge stays on the same cell.
    data = feedback.compare_layout(pair[0], _gds(tmp_path, 131), 130, 131,
                                   grid=256, medium={"epsilon_r": 10.},
                                   circuit={"junction_ff": 3., "termination": "floating_both"})
    assert data["status"] == "unresolved"
    assert data["before"]["gds_sha256"] != data["after"]["gds_sha256"]
    assert data["before"]["mask_sha256"] == data["after"]["mask_sha256"]
    assert data["coarse_delta"] is None
    assert data["delta"]["gap_um"] == 1 and data["delta"]["mutual_ff"] == pytest.approx(0)
    assert any("零差值" in warning for warning in data["warnings"])
    assert data["medium"]["epsilon_r"] == 10.
    assert data["circuit"]["junction_ff"] == 3.
    matrix = np.array(data["before"]["matrix_ff"])
    geometric = matrix[0, 0] - matrix[0, 1:] @ np.linalg.solve(matrix[1:, 1:], matrix[1:, 0])
    assert data["before"]["capacitance_ff"] == pytest.approx(geometric + 3.)


def test_no_calculation_on_relabelled_or_inconsistent_geometry(pair, tmp_path, monkeypatch):
    def unexpected(*args):
        pytest.fail("Neither field model should run until both inputs are verified")

    monkeypatch.setattr(feedback, "_study", unexpected)
    for stream in (pair[0], b"bad", _gds(tmp_path, 160, xy_q1_gap_um=150), _gds(tmp_path, 160, z_width_um=80)):
        with pytest.raises(ValueError):
            feedback.compare_layout(pair[0], stream, 130, 160)
    for a, b in ((130., 160), (130, True), (130, 130), (49, 160), (130, 251)):
        with pytest.raises(ValueError):
            feedback.compare_layout(*pair, a, b)
    for settings in ({"grid": 513}, {"circuit": {"junction_ff": -5}}, {"medium": {"lid_um": float("nan")}}):
        with pytest.raises(ValueError):
            feedback.compare_layout(*pair, 130, 160, **settings)


def test_resonant_pulse_width_and_area_are_preserved():
    report = feedback.compare_pulse(20, 40)
    _check_digest(report)
    assert report["solver"]["name"] == "qutip.sesolve"
    area = 0.4100901753809476
    assert report["solver"]["normalized_area"] == pytest.approx(area)
    for key, width in (("before", 20.), ("after", 40.)):
        row = report[key]
        expected = math.sin(math.pi * 30 * width * area / 1000)**2
        assert row["area_ns"] == pytest.approx(width * area)
        assert row["p1"] == pytest.approx(expected, abs=1e-10)
        assert row["trace"][0] == [0., 0.]
        assert row["trace"][-1] == [width, row["p1"]]
        assert len(row["trace"]) == 101
        assert all(0 <= value <= 1 for _, value in row["trace"])
        assert row["max_step_delta"] < 1e-9 and row["max_analytic_error"] < 1e-9
    assert report["delta"]["pulse_ns"] == 20.
    assert report["delta"]["p1"] == pytest.approx(.51178056768582)


def test_detuned_pulse_checked_by_independent_bloch_propagation():
    from scipy.integrate import solve_ivp

    report = feedback.compare_pulse(1, 42, 30., -10.)
    for key in ("before", "after"):
        row = report[key]
        width = row["pulse_ns"]
        t, p = np.asarray(row["trace"]).T

        def rhs(time, state):
            g = (math.exp(-18 * (time / width - .5)**2) - math.exp(-4.5)) / (1 - math.exp(-4.5))
            return np.cross([30 * g, 0., -10.], state) * (2 * math.pi / 1000)

        ref = solve_ivp(rhs, (0, width), [0., 0., 1.], t_eval=t, rtol=1e-11, atol=1e-12)
        assert ref.success and row["max_analytic_error"] is None
        assert np.max(abs(p - (1 - ref.y[2]) * .5)) < 1e-8
        assert row["max_step_delta"] <= report["solver"]["check_tolerance"]
    _check_digest(report)


@pytest.mark.parametrize("args", [(False, 20), (1, "2"), (1, .2), (1, 43), (1, float("nan")),
                                  (10, 11, 0), (10, 11, 1001), (10, 11, 30, float("inf"))])
def test_pulse_rejects_invalid_inputs(args):
    with pytest.raises(ValueError):
        feedback.compare_pulse(*args)
