"""Run review and readout on isolated fixtures, no hardware or engineering originals."""
from copy import deepcopy
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from scipy.constants import c

from app.v2 import device_solver, field_accuracy as accuracy, field_study, readout_review as rr
from app.v2.api import create_v2_app

PROJECT = {"project_id":"PRJ-SQ01"}


def document():
    layers = {"q1": [1, 0], "r1": [2, 0], "xy": [3, 0], "ground": None}
    shape = {"side_um": 400., "origin_um": [0., 0.], "layers": layers, "polygons_um": {
        "q1": [[[40, 110], [150, 110], [150, 230], [40, 230]]],
        "r1": [[[200, 150], [300, 150], [330, 290], [230, 290]]],
        "xy": [[[215, 100], [330, 100], [330, 50], [215, 50]]],
    }}
    settings = {**PROJECT, **field_study.defaults(), "grid":256,
                "geometry":{"source":"gds", "file_id":"synthetic", "sha256":"0"*64, "layers":layers}}
    return shape, settings


def test_isolate_period_and_mask(monkeypatch):
    shape, settings = document()
    monkeypatch.setattr(accuracy.field_geometry, "resolve", lambda *args: shape)
    review = accuracy.Review(field=settings, budget={"frequency_mhz": 1.e-6})
    result = accuracy.run(None, None, review)
    assert result.pop("sha256") == device_solver.digest(result)
    base = result["baseline"]
    rows = {row["test"]:row for row in result["tests"]}
    for case, scale in [("period_125", 1.25), ("period_150", 1.5)]:
        row = rows[case]
        assert row["pitch_um"] == pytest.approx(base["pitch_um"])
        assert row["grid"] == base["grid"]*scale
        assert row["side_um"] == pytest.approx(base["side_um"]*scale)
    assert rows["mesh"]["grid"] == 128
    assert rows["edge_xy"]["origin_shift_cells"] == [.5, .5]
    assert rows["dual"]["max_matrix_delta_ff"] < 1.e-6
    assert result["plate"]["passed"] and result["status"] == "exploratory"
    assert any("frequency_mhz" in item["flags"] for item in result["reasons"])


def test_failed_sampling_never_passes(monkeypatch):
    shape, settings = document()
    sample = accuracy.field_geometry.rasterize

    def affected(g, n):
        if n == 128 or g["origin_um"][0]:
            raise ValueError("missing metal")
        return sample(g, n)

    monkeypatch.setattr(accuracy.field_geometry, "rasterize", affected)
    out = accuracy.evaluate(shape, settings, accuracy.Budget().model_dump())
    for row in out["tests"]:
        if row["test"] in ("mesh", "edge_x", "edge_xy"):
            assert row["status"] == "unavailable" and row["reason"] == "missing metal"
    assert out["status"] == "exploratory"


@pytest.mark.parametrize("kind", ["quarter", "half"])
def test_lc_ladder_convergence(kind):
    spec = rr.Readout(**PROJECT, resonator=kind)
    line = rr.line(spec)
    expected = c/math.sqrt(spec.epsilon_eff)/(spec.length_mm*1e-3)/(4 if kind=="quarter" else 2)
    assert line["fr_ghz"] == pytest.approx(expected*1e-9)
    previous = 1e9
    for step in line["ladder"]:
        err = abs(step["fr_ghz"]-line["fr_ghz"])
        assert err < previous*.26
        previous = err
        assert step["mode_cap_ff"] == pytest.approx(line["mode_cap_ff"], rel=1e-9)
    assert line["linewidth_mhz"] == pytest.approx(line["internal_mhz"] + line["external_mhz"])


def test_far_detuned_coupled_and_loss_checks():
    spec = rr.Readout(**PROJECT)
    result = rr.evaluate(spec)
    assert result.pop("sha256") == device_solver.digest(result)
    assert result["status"] == "identified" and result["perturbation_valid"]
    assert result["dressed"]["chi_mhz"] < 0 and result["chi_approx_mhz"] < 0
    assert result["max_cutoff_delta_mhz"] < .1
    assert 0 < result["dressed"]["higher_level_weight_11"] < .05
    assert result["purcell"]["far_us"] == pytest.approx(result["purcell"]["pole_us"], rel=.02)
    g = result["dressed"]["g_mhz"]
    expected = 1/(2*np.pi*result["line"]["linewidth_mhz"]*(g/result["detuning_mhz"])**2)
    assert result["purcell"]["far_us"] == pytest.approx(expected)
    bare = result["s21"]["bare"]
    assert bare["power"][80] == pytest.approx((1-result["line"]["q_loaded"]/spec.q_external)**2)
    assert bare["power"][88] == pytest.approx((1+bare["power"][80])/2)
    assert len(result["s21"]) == 3


def test_resonance_poles_and_disallow_branch_assignment():
    base = rr.Readout(**PROJECT)
    fq = rr.evaluate(base)["qubit"]["f01_ghz"]
    length = c/(4*math.sqrt(base.epsilon_eff)*fq*1e6)
    result = rr.evaluate(rr.Readout(**PROJECT, length_mm=length))
    assert result["status"] == "mixed"
    assert not result["perturbation_valid"] and result["chi_approx_mhz"] is None
    assert result["dressed"]["chi_mhz"] is None
    assert all(t is None for t in result["purcell"].values())
    a,b = result["mixed_modes"]
    g, width = result["dressed"]["g_mhz"], result["line"]["linewidth_mhz"]
    assert b["frequency_mhz"]-a["frequency_mhz"] == pytest.approx(2*math.sqrt(g*g-(width/4)**2))
    assert a["linewidth_mhz"]+b["linewidth_mhz"] == pytest.approx(width)
    assert list(result["s21"]) == ["bare"]


@pytest.mark.parametrize("changes", [dict(coupling_ff=0), dict(position=0), dict(position=.5, resonator="half")])
def test_decoupled_limit(changes):
    result = rr.evaluate(rr.Readout(**PROJECT, **changes))
    assert result["dressed"]["g_mhz"] == pytest.approx(0.)
    assert result["dressed"]["chi_mhz"] == pytest.approx(0., abs=1e-8)
    assert all(t is None for t in result["purcell"].values())


@pytest.mark.parametrize("changes", [dict(coupling_ff=50), dict(capacitance_ff=0), dict(q_internal=True),
                                      dict(length_mm="3"), dict(position=1.1), dict(source="review_baseline"),
                                      dict(field="foreign"), dict(q_external=float("inf"))])
def test_strict_inputs(changes):
    with pytest.raises(ValidationError):
        rr.Readout(**PROJECT, **changes)


def test_auth_validation_api(monkeypatch, tmp_path):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", '{"check":{"principal_id":"USR-TEST","roles":["reviewer"]}}')
    app = create_v2_app(f"sqlite:///{(tmp_path/'db').as_posix()}", data_dir=tmp_path)
    with TestClient(app) as client:
        assert client.get("/v1/device/readout").status_code == 401
        assert client.post("/v1/device/field-review", json={}).status_code == 401
        client.headers.update({"Authorization":"Bearer check"})
        d = client.get("/v1/device/readout").json()
        response = client.post("/v1/device/readout",json=d["readout"])
        assert response.status_code == 200 and response.headers.get("cache-control") == "no-store"
        data = response.json()
        assert data.pop("sha256") == device_solver.digest(data)
        assert data["status"] == "identified"
        bad = deepcopy(d["readout"])
        bad.update(ic1_na=20., ic2_na=20., flux_phi0=.5)
        assert client.post("/v1/device/readout",json=bad).status_code == 422
        assert client.post("/v1/device/field-review",json={"field":{**PROJECT, **field_study.defaults()}}).status_code == 422
    app.state.engine.dispose()
