"""Small, explicit quantum-model adapters.

Inputs are supplied equivalent-model parameters, not values inferred from CAD.
Every result is a prediction for the stated assumptions, never a measured result.
"""

from __future__ import annotations

import math
from typing import Any


_MISSING = object()


def _real(
    parameters: dict[str, Any],
    key: str,
    *,
    default: object = _MISSING,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    value = parameters.get(key, default)
    if value is _MISSING:
        raise ValueError(f"{key} is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{key} must be a finite number")
    if minimum is not None and number < minimum:
        raise ValueError(f"{key} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{key} must be <= {maximum}")
    return number


def _integer(
    parameters: dict[str, Any],
    key: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    value = parameters.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}")
    return value


def run_transmon(parameters: dict[str, Any]) -> dict[str, Any]:
    """Calculate a fixed-EJ transmon spectrum with scqubits.

    EJ_GHz and EC_GHz mean E_J / h and E_C / h, respectively. A tunable
    SQUID's effective EJ must be supplied by an independently reviewed model.
    """

    if not isinstance(parameters, dict):
        raise ValueError("parameters must be an object")
    ej = _real(parameters, "EJ_GHz", minimum=1e-9)
    ec = _real(parameters, "EC_GHz", minimum=1e-9)
    ng = _real(parameters, "ng", default=0.0)
    ncut = _integer(parameters, "ncut", default=30, minimum=5, maximum=100)
    levels = _integer(
        parameters, "levels", default=4, minimum=3, maximum=min(12, 2 * ncut + 1)
    )

    import scqubits as scq

    transmon = scq.Transmon(EJ=ej, EC=ec, ng=ng, ncut=ncut)
    eigenvalues = [float(value) for value in transmon.eigenvals(evals_count=levels)]
    energies = [value - eigenvalues[0] for value in eigenvalues]
    f01 = energies[1]
    f12 = energies[2] - energies[1]
    return {
        "kind": "transmon",
        "model": "fixed-EJ Transmon",
        "inputs": {
            "EJ_GHz": ej,
            "EC_GHz": ec,
            "ng": ng,
            "ncut": ncut,
            "levels": levels,
        },
        "units": {
            "EJ_GHz": "EJ/h in GHz",
            "EC_GHz": "EC/h in GHz",
            "energy_levels_GHz": "relative to ground state",
            "f01_GHz": "cycles per second in GHz",
            "f12_GHz": "cycles per second in GHz",
            "anharmonicity_MHz": "(f12 - f01) in MHz",
        },
        "energy_levels_GHz": energies,
        "f01_GHz": f01,
        "f12_GHz": f12,
        "anharmonicity_MHz": (f12 - f01) * 1000.0,
        "solver": "scqubits",
        "solver_version": scq.__version__,
        "assumptions": [
            "EJ and EC are supplied equivalent parameters; they are not inferred from a drawing.",
            "The charge cutoff has not been convergence-tested against a larger ncut.",
            "The result is a model prediction, not a measured SQ-01 value.",
        ],
    }


def run_rabi(parameters: dict[str, Any]) -> dict[str, Any]:
    """Evolve a driven two-level model in the rotating frame with QuTiP.

    Time is in ns. Frequencies are f = angular_frequency / (2*pi) in MHz.
    Optional T1_us and Tphi_us are input assumptions, never CAD predictions.
    """

    if not isinstance(parameters, dict):
        raise ValueError("parameters must be an object")
    drive = _real(parameters, "drive_MHz", minimum=1e-9, maximum=1000.0)
    detuning = _real(
        parameters, "detuning_MHz", default=0.0, minimum=-1000.0, maximum=1000.0
    )
    duration = _real(parameters, "duration_ns", minimum=1e-9, maximum=1_000_000.0)
    points = _integer(parameters, "points", default=201, minimum=20, maximum=2000)
    t1 = (
        _real(parameters, "T1_us", minimum=1e-9)
        if parameters.get("T1_us") is not None
        else None
    )
    tphi = (
        _real(parameters, "Tphi_us", minimum=1e-9)
        if parameters.get("Tphi_us") is not None
        else None
    )

    import numpy as np
    import qutip

    # MHz -> cycles/ns: 1 MHz = 0.001 cycles/ns.
    # H / hbar = pi * f * sigma, so resonant P(|1>) = sin²(pi * f * t).
    hamiltonian = math.pi * 0.001 * (
        drive * qutip.sigmax() + detuning * qutip.sigmaz()
    )
    ground = qutip.basis(2, 0)
    excited = qutip.basis(2, 1)
    projector = excited * excited.dag()
    collapse_ops = []
    if t1 is not None:
        collapse_ops.append(math.sqrt(1.0 / (t1 * 1000.0)) * ground * excited.dag())
    if tphi is not None:
        collapse_ops.append(
            math.sqrt(1.0 / (2.0 * tphi * 1000.0)) * qutip.sigmaz()
        )
    times = np.linspace(0.0, duration, points)
    result = qutip.mesolve(
        hamiltonian, ground, times, c_ops=collapse_ops, e_ops=[projector]
    )
    populations = [max(0.0, min(1.0, float(value))) for value in result.expect[0]]
    return {
        "kind": "rabi",
        "model": "driven two-level rotating-frame model",
        "inputs": {
            "drive_MHz": drive,
            "detuning_MHz": detuning,
            "duration_ns": duration,
            "points": points,
            "T1_us": t1,
            "Tphi_us": tphi,
        },
        "units": {
            "drive_MHz": "Omega/(2*pi) in MHz",
            "detuning_MHz": "Delta/(2*pi) in MHz",
            "time_ns": "ns",
            "p_excited": "probability",
        },
        "time_ns": [float(value) for value in times],
        "p_excited": populations,
        "solver": "QuTiP",
        "solver_version": qutip.__version__,
        "assumptions": [
            "The drive and detuning are supplied rotating-frame model parameters.",
            "T1 and pure-dephasing time are used only when explicitly supplied.",
            "No pulse distortion or calibration is inferred from a drawing.",
            "The result is a model prediction, not a measured SQ-01 trace.",
        ],
    }
