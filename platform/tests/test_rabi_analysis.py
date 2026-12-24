"""Synthetic traces for the standalone count-based SQ-01 analysis."""

import json
import math

import numpy as np
import pytest

from app.v2.rabi_analysis import CHECK_HEADER, MAX_BYTES, SCAN_HEADER, analyze


def _scan(blocks=1, count_scale=1, times=None, other=0):
    if times is None:
        times = np.linspace(0, 320, 81)
    lines = [SCAN_HEADER]
    for block in range(blocks):
        for i, t in enumerate(times):
            p = 0.46 - 0.38 * math.exp(-t / 410) * math.cos(2 * math.pi * 0.02 * t + 0.03)
            n = 1000 + i
            n1 = round(n * p)
            counts = ",".join(str(count_scale * c) for c in (n - n1 - other, n1, other, n))
            lines.append(f"Q1,A,b{block},5.2e9,{t},{counts}")
    return "\r\n".join(lines).encode("utf-8-sig")


def _check():
    return (
        CHECK_HEADER + "\n"
        "Q1,B,c,I,0,100,0,0,100\n"
        "Q1,B,c,X,25,0,100,0,100\n"
        "Q1,B,c,XX,25,98,2,0,100\n"
        "Q1,B,d,XX,25,189,10,1,200\n"
        "Q1,B,d,I,0,191,9,0,200\n"
        "Q1,B,d,X,25,20,180,0,200\n"
    ).encode()


def test_nonuniform_unsorted_scan_and_original_counts():
    rng = np.random.default_rng(47)
    times = np.linspace(4, 320, 100) + rng.uniform(-1, 1, 100)
    rng.shuffle(times)
    result = analyze(_scan(blocks=2, times=times, other=1))
    assert result["drive_hz"] == 5.2e9
    assert result["validation"] is None
    assert result["pulse_ns"] is None
    fit = result["fit"]
    assert fit["frequency_mhz"] == pytest.approx(20, abs=0.01)
    assert fit["pi_ns"] == pytest.approx(25, abs=0.02)
    assert fit["decay_per_us"] == pytest.approx(1000 / 410, abs=0.02)
    assert fit["r2"] > 0.999
    assert 0 < fit["frequency_se_mhz"] < 0.1
    assert fit["pi_se_ns"] / fit["pi_ns"] == pytest.approx(
        fit["frequency_se_mhz"] / fit["frequency_mhz"]
    )
    assert fit["unique_times"] == len(times)
    assert len(result["fit_blocks"]) == 2
    assert len(result["points"]) == 2 * len(times)
    assert result["points"][0]["duration_ns"] == min(times)
    assert any("n_other" in msg for msg in result["warnings"])
    for p in result["points"]:
        assert p["observed"] == p["n1"] / p["shots"]
        assert p["other_fraction"] == 1 / p["shots"]
        assert p["residual"] == pytest.approx(p["observed"] - p["fitted"])
        t = (p["duration_ns"] - fit["origin_ns"]) / 1000
        a = 2 * math.pi * fit["frequency_mhz"] * t
        pred = fit["offset"] + math.exp(-t * fit["decay_per_us"]) * (
            fit["cosine"] * math.cos(a) + fit["sine"] * math.sin(a)
        )
        assert p["fitted"] == pytest.approx(pred)
    json.dumps(result, allow_nan=False)


def test_uncertainty_includes_shot_noise_floor():
    low = analyze(_scan())["fit"]
    high = analyze(_scan(count_scale=4))["fit"]
    assert high["frequency_se_mhz"] == pytest.approx(low["frequency_se_mhz"] / 2)


def test_nonuniform_grid_with_only_one_final_frequency_bin():
    times = np.r_[0.0, np.arange(65) * 4 + 0.25]
    fit = analyze(_scan(times=times))["fit"]
    assert fit["frequency_mhz"] == pytest.approx(20, abs=0.01)


def test_short_transient_is_not_a_rabi_oscillation():
    # A damped fit to just two anomalous samples can have R² > 0.99.
    counts = [95000, 20000] + [50000] * 18
    trace = SCAN_HEADER + "".join(
        f"\nQ1,A,b,5e9,{i},{100000-n},{n},0,100000" for i, n in enumerate(counts)
    )
    with pytest.raises(ValueError):
        analyze(trace.encode())


def test_reports_incomplete_block_while_retaining_aggregate():
    scan = _scan().replace(b"Q1,A,b0,", b"Q1,A,partial,", 1)
    result = analyze(scan)
    assert result["fit"]["frequency_mhz"] == pytest.approx(20, abs=0.01)
    assert result["fit_blocks"][0]["fit"] is None
    assert result["fit_blocks"][0]["error"]
    assert result["fit_blocks"][1]["error"] is None


def test_independent_check_does_not_affect_calibration():
    a = analyze(_scan(), pulse_ns=25)
    ab = analyze(_scan(), _check(), 25)
    assert a["fit"] == ab["fit"]
    assert a["points"] == ab["points"]
    b = ab["validation"]
    assert b["pulse_ns"] == 25
    assert b["run_id"] == "B"
    assert len(b["blocks"]) == 2
    first = b["blocks"][0]
    assert first["sequences"]["I"]["low"] == 0
    assert first["sequences"]["I"]["high"] == pytest.approx(0.0369934982)
    assert first["sequences"]["X"]["high"] == 1
    assert first["contrast"]["high"] == 1
    assert first["contrast"]["low"] == pytest.approx(1 - math.sqrt(2) * 0.0369934982)
    assert b["sequences"]["X"]["p1"] == 280 / 300
    assert b["sequences"]["XX"]["other_fraction"] == 1 / 300
    assert b["contrast"]["value"] == pytest.approx(271 / 300)
    assert b["return_error"]["value"] == pytest.approx(3 / 300)
    assert b["return_error"]["low"] < 0 < b["return_error"]["high"]
    assert any("n_other" in msg for msg in ab["warnings"])
    json.dumps(ab, allow_nan=False)


@pytest.mark.parametrize("old,new", [
    (b"Q1,B,c,I", b"Q2,B,c,I"),
    (b"Q1,B,c,I", b"Q1,B,c,X"),
    (b"Q1,B,c,I", b"Q1,B,c,Y"),
    (b"Q1,B,c,I,0,", b"Q1,B,c,I,25,"),
    (b"Q1,B,c,XX,25,", b"Q1,B,c,XX,50,"),
    (b"Q1,B,c,X,25,", b"Q1,B,c,X,24.98,"),
    (b"Q1,B,c,I,0,100,0,0,100\n", b""),
    (b"Q1,B,", b"Q1,A,"),
    (b"Q1,B,", b"Q2,B,"),
    (b"Q1,B,c,I", b"Q1,C,c,I"),
    (b"I,0,100,0,0,100", b"I,0,100,0,0,101"),
])
def test_invalid_independent_check(old, new):
    with pytest.raises(ValueError):
        analyze(_scan(), _check().replace(old, new), 25)


@pytest.mark.parametrize("pulse", [None, 0, -2, True, float("inf"), float("nan"), 1_000_001])
def test_frozen_pulse_required_for_check(pulse):
    with pytest.raises(ValueError):
        analyze(_scan(), _check(), pulse)


@pytest.mark.parametrize("bad", [
    b"", b"\xff\x00", b"x" * (MAX_BYTES + 1), SCAN_HEADER.encode(),
    _scan().replace(b"n1", b"n0"),
    _scan().replace(b"Q1", b"=HYPERLINK"),
    _scan().replace(b",b0,", b",<script>,"),
    _scan().replace(b"Q1", b"Q2", 1),
    _scan().replace(b",A,", b",B,", 1),
    _scan().replace(b"5.2e9", b"5e9", 1),
    _scan().replace(b"5.2e9", b"inf"),
    _scan().replace(b"5.2e9,0.0", b"5.2e9,nan"),
    _scan().replace(b"5.2e9,0.0", b"5.2e9,-1"),
    _scan().replace(b"5.2e9,0.0", b"5.2e9,1000001"),
    _scan().replace(b",0,1000", b",0,0"),
    _scan().replace(b",0,1000", b",0.0,1000"),
    _scan().replace(b",0,1000", b",-1,999"),
    _scan().replace(b",0,1000", b",0,1000,1"),
    _scan().replace(b"5.2e9,0.0", b"5.2e9,4.0"),
    _scan(times=range(11)), _scan(times=range(2049)),
    _scan(times=np.linspace(0, 34, 81)),
    (SCAN_HEADER + "".join(f"\nQ1,A,b,5e9,{i},50,50,0,100" for i in range(16))).encode(),
], ids=[
    "empty", "unicode", "size", "header-only", "duplicate-column", "formula", "markup",
    "mixed-sample", "mixed-run", "mixed-drive", "inf", "nan", "negative", "time-limit",
    "no-shots", "non-int", "negative-count", "extra", "duplicate-time", "few-points",
    "many-points", "short", "flat",
])
def test_rejects_bad_data_and_unidentifiable_scans(bad):
    with pytest.raises(ValueError):
        analyze(bad)
