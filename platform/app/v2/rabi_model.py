"""Conditional single-qubit predictions for SQ01-CASE-001 and its offline bundle.

Each function takes explicit inputs. Neither the SQUID spectrum nor the drive
strength is inferred from drawings, Rabi scans or analog readout amplitudes.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Set
from numbers import Real
from typing import Any


def _number(name: str, value: float, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, Real) or not low <= value <= high:
        raise ValueError(f"{name} 须为 [{low}, {high}] 范围内的有限数值")
    return float(value)


def simulate(
    drive_mhz: float,
    detuning_mhz: float,
    max_ns: float,
    times_ns: Iterable[float] | None = None,
) -> dict[str, Any]:
    """Evolve |0> under a constant rotating-frame Hamiltonian using QuTiP.

    Explicit times are pulse durations measured from zero. Their order and
    duplicates are retained so predictions align with rows from multiple blocks.
    """
    drive = _number("drive_mhz", drive_mhz, 1e-9, 1000)
    detuning = _number("detuning_mhz", detuning_mhz, -1000, 1000)
    duration = _number("max_ns", max_ns, 1e-9, 1e6)
    frequency = math.hypot(drive, detuning)
    period_ns = 1000 / frequency

    import numpy as np

    if times_ns is None:
        # Aim for 20 intervals per cycle without making huge plot responses.
        intervals = max(400, min(5000, math.ceil(20 * duration / period_ns)))
        times = np.linspace(0, duration, intervals + 1)
        max_gap = duration / intervals
    else:
        if isinstance(times_ns, (str, bytes, Mapping, Set)):
            raise ValueError("times_ns 须提供时长列表")
        try:
            durations = iter(times_ns)
        except TypeError as exc:
            raise ValueError("times_ns 须提供时长列表") from exc
        values = []
        for t in durations:
            if len(values) >= 100_000:
                raise ValueError("times_ns 最多允许 100000 个时长")
            values.append(_number("times_ns", t, 0, duration))
        if not values:
            raise ValueError("times_ns 不能为空")
        times = np.asarray(values)
        max_gap = float(np.diff(np.sort(times), prepend=0).max())

    import qutip

    # H/hbar in rad/ns. |0> has sigma_z = +1; detuning = carrier - f01.
    hamiltonian = (math.pi / 1000) * (
        drive * qutip.sigmax() + detuning * qutip.sigmaz()
    )
    ground, excited = qutip.basis(2, 0), qutip.basis(2, 1)
    energies, states = hamiltonian.eigenstates()
    # <1|exp(-i H t/hbar)|0> at each absolute duration, even if t[0] != 0.
    amplitude = sum(
        excited.overlap(state) * state.overlap(ground) * np.exp(-1j * energy * times)
        for energy, state in zip(energies, states)
    )
    p1 = np.clip(np.abs(amplitude) ** 2, 0.0, 1.0)
    return {
        "drive_mhz": drive,
        "detuning_mhz": detuning,
        "max_ns": duration,
        "generalized_mhz": frequency,
        "on_resonance_pi_ns": 500 / drive,
        "peak_p1": (drive / frequency) ** 2,
        "points": [
            {"duration_ns": float(t), "p1": float(p)} for t, p in zip(times, p1)
        ],
        "undersampled": max_gap > period_ns / 20 * (1 + 1e-12),
        "solver": "QuTiP",
        "solver_version": qutip.__version__,
        "solver_method": "constant Hamiltonian eigendecomposition",
        "assumptions": [
            "初态 |0⟩，两能级旋转波近似，理想矩形脉冲，忽略退相干、泄漏和读出误差。",
            "驱动强度为 Ω/2π，失谐为微波载频减 f01，单位均为 MHz。",
            "π 脉宽仅在共振时适用。P₁ 是条件预测，模拟读出幅度需经标定才能直接比较。",
        ],
    }


def transmon(
    ic1_na: float, ic2_na: float, capacitance_ff: float, flux_phi0: float
) -> dict[str, Any]:
    """Map junction critical currents and total island capacitance to a spectrum.

    The asymmetric SQUID uses the effective Josephson energy defined by
    https://scqubits.readthedocs.io/en/v4.3/guide/qubits/tunable_transmon.html
    """
    ic1 = _number("ic1_na", ic1_na, 0.01, 500)
    ic2 = _number("ic2_na", ic2_na, 0.01, 500)
    capacitance = _number("capacitance_ff", capacitance_ff, 1, 1000)
    flux = _number("flux_phi0", flux_phi0, -1, 1)

    import scqubits as scq
    from scipy.constants import e, h

    # EJ/h = Ic/(4 pi e), EC/h = e^2/(2 CΣ h), expressed in GHz.
    ej1 = ic1 * 1e-18 / (4 * math.pi * e)
    ej2 = ic2 * 1e-18 / (4 * math.pi * e)
    ec = e**2 / (2 * capacitance * 1e-15 * h) / 1e9
    qubit = scq.TunableTransmon(
        EJmax=ej1 + ej2, d=(ej2 - ej1) / (ej1 + ej2), EC=ec,
        flux=flux, ng=0.0, ncut=64,
    )
    e0, e1, e2 = map(float, qubit.eigenvals(evals_count=3))
    return {
        "ic1_na": ic1,
        "ic2_na": ic2,
        "capacitance_ff": capacitance,
        "flux_phi0": flux,
        "ej1_ghz": ej1,
        "ej2_ghz": ej2,
        "ej_eff_ghz": float(qubit.EJ),
        "ec_ghz": ec,
        "ej_over_ec": float(qubit.EJ / ec),
        "f01_ghz": e1 - e0,
        "f12_ghz": e2 - e1,
        "anharmonicity_mhz": (e2 - 2 * e1 + e0) * 1000,
        "ng": qubit.ng,
        "ncut": qubit.ncut,
        "solver": "scqubits",
        "solver_version": scq.__version__,
        "solver_method": "TunableTransmon",
        "assumptions": [
            "SQUID 环路电感忽略不计，CΣ 为总岛电容，偏置电荷 ng = 0。",
            "能量以 E/h 的 GHz 值表示。EJ/EC 较小时应重新评估电荷色散和两能级近似。",
            "能谱取决于输入参数，不能单凭 f01 得到有效驱动强度或门保真度。",
        ],
    }
