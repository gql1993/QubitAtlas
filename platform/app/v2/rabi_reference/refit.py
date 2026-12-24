"""Independent refit of Sah et al. (2024), Fig. 4e. No SQ-01 data included."""
import hashlib
import json
from pathlib import Path
import zipfile

import numpy as np
from scipy.optimize import curve_fit
from scipy.signal import lombscargle

HERE = Path(__file__).resolve().parent
SOURCE = "Half_wavelength_resonant_subharmonic_spectroscopy_data.json"
SHA = "2aecfd0d05ef03e9c71413a9a61ed2c9afdab2a94c469d1ed64e3ad4db726293"


def response(t, b, a, c, f, g):
    # t in us, f in MHz (cycles/us), g in 1/us.
    phase = 2 * np.pi * f * t
    return b + np.exp(-g * t) * (a * np.cos(phase) + c * np.sin(phase))


def fit_trace(t, signal):
    """Unweighted fit on the actual sample times, including nonuniform grids."""
    offset, scale = signal.mean(), signal.std()
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("No variation in signal")
    y = (signal - offset) / scale
    trial = np.linspace(0.5, 100, 2000)
    f0 = trial[np.argmax(lombscargle(t, y, 2 * np.pi * trial))]
    phase = 2 * np.pi * f0 * t
    design = np.column_stack([np.ones_like(t), np.cos(phase), np.sin(phase)])
    b, a, c = np.linalg.lstsq(design, y, rcond=None)[0]
    p, _ = curve_fit(
        response, t, y, p0=[b, a, c, f0, 0.05],
        bounds=([-np.inf] * 3 + [max(0.01, f0 - 1), 0], [np.inf] * 3 + [f0 + 1, 5]),
        max_nfev=5000,
    )
    r2 = 1 - np.mean((y - response(t, *p))**2)
    p[:3] *= scale
    p[0] += offset
    return p, r2


def dispersion(drive, rate, center):
    return np.hypot(rate, drive - center)


def reproduce(archive=None):
    if archive:
        with zipfile.ZipFile(archive) as z:
            raw = z.read("Zenodo_submission/data/" + SOURCE)
    else:
        raw = (HERE / SOURCE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("Source SHA-256 mismatch. See DOI 10.5281/zenodo.11234843")
    data = json.loads(raw)["Resonant"]["rabi_oscillation"]
    t = np.asarray(data["qubit_pulse_length"]) * 1e6
    drive = np.asarray(data["qubit_probe_frequency"]) / 1e6
    traces = np.asarray(data["readout_signal"])
    if traces.shape != (11, 201) or traces.shape != (drive.size, t.size):
        raise ValueError("Unexpected shape")
    if not np.all(np.diff(t) > 0) or not np.isfinite(traces).all():
        raise ValueError("Invalid time axis or data")
    pars, r2 = zip(*(fit_trace(t, trace) for trace in traces))
    pars = np.asarray(pars)
    freq = pars[:, 3]
    k = int(np.argmin(freq))
    (rate, center), covariance = curve_fit(
        dispersion, drive, freq, p0=[freq[k], drive[k]],
        bounds=([0, drive.min()], [np.inf, drive.max()]),
    )
    residual = freq - dispersion(drive, rate, center)
    rate_se = float(np.sqrt(covariance[0, 0]))
    result = {
        "rate_se_MHz": rate_se, "ideal_half_period_se_ns": 500 * rate_se / float(rate)**2,
        "source": "Sah et al., Q3, Fig. 4e | EXTERNAL DATA | DOI 10.5281/zenodo.11234843",
        "source_sha256": SHA, "field": "Resonant.rabi_oscillation",
        "points": int(traces.size), "global_rate_MHz": float(rate),
        "drive_center_MHz": float(center), "ideal_half_period_ns": float(500 / rate),
        "frequency_residual_rms_MHz": float(np.sqrt(np.mean(residual**2))),
        "min_observed_slice_drive_MHz": float(drive[k]),
        "min_observed_slice_rate_MHz": float(freq[k]),
        "slice_r2_min": float(min(r2)), "slice_r2_max": float(max(r2)),
        "quoted_rate_MHz": 17.57, "relative_difference_pct": float(100 * (rate / 17.57 - 1)),
    }
    curves = []
    for d, y, p, score, error in zip(drive, traces, pars, r2, residual):
        fit = response(t, *p)
        b, a, c, f, g = p.tolist()
        curves.append({
            "drive_mhz": float(d), "frequency_mhz": f, "r2": float(score),
            "offset": b, "cos_amp": a, "sin_amp": c, "decay_per_us": g,
            "frequency_residual_mhz": float(error),
            "points": [
                {"duration_ns": float(x), "observed": float(o),
                 "fitted": float(v), "residual": float(o - v)}
                for x, o, v in zip(t * 1000, y, fit)
            ],
        })
    return {"summary": result, "traces": curves}
