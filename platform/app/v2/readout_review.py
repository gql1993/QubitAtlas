"""Conditional distributed-line, coupled-level and readout-loss study.

Frequencies are cycles per second throughout. The zero-temperature flat bath
couples to the resonator quadrature. The tool does not infer an electrical
length, modal coupling capacitor or loss from a static Maxwell matrix.
"""
from __future__ import annotations

import math
from importlib.metadata import version
from typing import Literal

import numpy as np
from pydantic import Field, StrictFloat, model_validator
from scipy.constants import c, e, h
from scipy.linalg import eigh_tridiagonal
from scipy.optimize import linear_sum_assignment

from . import design_analysis, device_solver
from .field_study import Data


VERSION = "sq01-readout-review-v1"


class Readout(Data):
    project_id: Literal["PRJ-SQ01"]
    source: Literal["trial", "review_baseline"] = "trial"
    review_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    resonator: Literal["quarter", "half"] = "quarter"
    length_mm: StrictFloat = Field(4.65, ge=.1, le=100)
    epsilon_eff: StrictFloat = Field(6.15, ge=1, le=30)
    impedance_ohm: StrictFloat = Field(50., ge=10, le=300)
    position: StrictFloat = Field(1., ge=0, le=1)
    coupling_ff: StrictFloat = Field(4.7, ge=0, le=100)
    q_internal: StrictFloat = Field(100000., ge=100, le=1e9)
    q_external: StrictFloat = Field(5000., ge=100, le=1e9)
    ic1_na: StrictFloat = Field(42.5091, ge=.01, le=500)
    ic2_na: StrictFloat = Field(13.0078, ge=.01, le=500)
    flux_phi0: StrictFloat = Field(.5, ge=-1, le=1)
    capacitance_ff: StrictFloat = Field(82.48, ge=1., le=1000.)

    @model_validator(mode="after")
    def inputs(self):
        if self.coupling_ff > .15*self.capacitance_ff:
            raise ValueError("耦合支路超过总岛电容的 15%，超出本弱负载模型试算范围")
        if (self.source == "review_baseline") != bool(self.review_sha256):
            raise ValueError("复核基线必须同时提供对应摘要")
        return self


def _ladder(line, count):
    """LC ladder with half-capacitance end cells and a short or open left end."""
    cseg = line["line_cap_ff"]*1e-15/count
    lseg = line["line_ind_nh"]*1e-9/count
    weights = np.ones(count+1)
    weights[[0, -1]] = .5
    first = 1 if line["resonator"] == "quarter" else 0
    mode = 1-first  # skip the DC translation of the floating open-open line
    weights = weights[first:]
    offdiag = -1/np.sqrt(weights[:-1]*weights[1:])
    value, vectors = eigh_tridiagonal(np.full(len(weights), 2.), offdiag, select="i", select_range=(mode, mode))
    voltage = vectors[:, 0]/np.sqrt(weights)
    voltage /= voltage[-1]
    return {"sections": count, "fr_ghz": math.sqrt(value[0]/(lseg*cseg))/(2*math.pi*1e9),
            "mode_cap_ff": float(np.dot(voltage**2, weights)*cseg*1e15)}


def line(spec):
    length = spec.length_mm*1e-3
    velocity = c/math.sqrt(spec.epsilon_eff)
    quarter = spec.resonator == "quarter"
    fr = velocity / ((4 if quarter else 2)*length)
    total_cap = length/(spec.impedance_ohm*velocity)
    total_ind = length*spec.impedance_ohm/velocity
    amplitude = math.sin(math.pi*spec.position/2) if quarter else math.cos(math.pi*spec.position)
    amplitude = abs(amplitude) if abs(amplitude) > 1e-14 else 0.
    if not .3e9 <= fr <= 30.e9:
        raise ValueError("谐振频率超出 0.3–30 GHz 试算范围，请检查电长度和介电常数")
    if spec.coupling_ff*amplitude**2 > .15*total_cap*1e15/2:
        raise ValueError("耦合支路对腔模负载过大，须使用分布耦合模型")
    q = 1/(1/spec.q_internal+1/spec.q_external)
    info = {"resonator": spec.resonator, "fr_ghz": fr/1e9, "velocity_m_s": velocity,
            "line_cap_ff": total_cap*1e15, "line_ind_nh": total_ind*1e9,
            "mode_cap_ff": total_cap*.5e15, "relative_voltage": amplitude,
            "vzpf_uv": math.sqrt(h*fr/total_cap)*1e6, "q_loaded": q,
            "linewidth_mhz": fr/q/1e6, "internal_mhz": fr/spec.q_internal/1e6,
            "external_mhz": fr/spec.q_external/1e6}
    info["ladder"] = [_ladder(info, n) for n in (32, 64, 128)]
    info["last_delta_mhz"] = abs(info["ladder"][-1]["fr_ghz"]-info["fr_ghz"])*1000
    return info


def _coupled(spec, tl, bare, nq, nr, ncut):
    """Diagonalise the non-RWA projected charge interaction. Assign distinct dressed states."""
    basis = np.arange(-ncut, ncut+1, dtype=float)
    levels, vec = eigh_tridiagonal(4*bare["ec_ghz"]*basis**2,
                                   np.full(2*ncut, -bare["ej_eff_ghz"]/2),
                                   select="i", select_range=(0, nq-1))
    levels -= levels[0]
    charge = (vec.T*basis) @ vec
    charge[np.abs(charge)<1e-12] = 0
    # The coupling branch is part of the stated total island capacitance.
    prefactor = (2*e/h)*spec.coupling_ff/spec.capacitance_ff * tl["relative_voltage"]*tl["vzpf_uv"]*1e-15
    g = abs(charge[0, 1])*prefactor
    a = np.diag(np.sqrt(np.arange(1, nr)), k=1)
    x = a+a.T
    bare_levels = np.add.outer(levels, tl["fr_ghz"]*np.arange(nr)).ravel()
    op = np.diag(bare_levels) + prefactor*np.kron(charge, x)
    energies, vectors = np.linalg.eigh(op)
    # Maximise the total overlap rather than assigning two labels to one state.
    bare_ids = [0, 1, nr, nr+1]
    _, ids = linear_sum_assignment(-vectors[bare_ids]**2)
    overlaps = vectors[bare_ids, ids]**2
    e00, e01, e10, e11 = energies[ids]
    mixing = float(np.sum(vectors[2*nr:, ids[3]]**2))
    decay = float(abs(vectors[:, ids[0]] @ np.kron(np.eye(nq), x) @ vectors[:, ids[2]])**2)
    return {
        "qubit_levels": nq, "cavity_levels": nr, "ncut": ncut, "g_mhz": float(g*1000),
        "n01": float(abs(charge[0, 1])), "min_overlap": float(overlaps.min()),
        "overlaps": dict(zip(("00", "01", "10", "11"), overlaps.tolist())),
        "higher_level_weight_11": mixing, "bath_weight_10": decay,
        "cavity_ground_ghz": float(e01-e00), "cavity_excited_ghz": float(e11-e10),
        "qubit_dressed_ghz": float(e10-e00), "chi_mhz": float((e11-e10-e01+e00)*500),
    }


def _poles(fq, fr, g, linewidth):
    poles, vectors = np.linalg.eig(np.array([[fq, g], [g, fr-.5j*linewidth]]))
    # At exact resonance there need not be a distinguished qubit-like polariton.
    modes = [{"frequency_mhz": float(pole.real), "linewidth_mhz": max(0., float(-2*pole.imag)),
              "qubit_weight": float(abs(vectors[0, i])**2)} for i, pole in enumerate(poles)]
    return sorted(modes, key=lambda row: row["frequency_mhz"])


def _lifetime(width_mhz):
    return 1/(2*math.pi*width_mhz) if width_mhz > 1e-14 else None


def _s21(tl, dressed):
    # A normalised symmetric hanger with no cable background, state-conditioned centres.
    offsets = np.linspace(-5, 5, 161)
    centers = {"bare": tl["fr_ghz"]}
    if dressed:
        centers.update(ground=dressed["cavity_ground_ghz"], excited=dressed["cavity_excited_ghz"])
    curves = {}
    for name, freq in centers.items():
        curves[name] = {"frequency_ghz": (freq + offsets*tl["linewidth_mhz"]*.001).tolist(),
                        "power": (np.abs(1-tl["external_mhz"]/tl["linewidth_mhz"]/(1+2j*offsets))**2).tolist()}
    return curves


def evaluate(spec: Readout):
    inputs = spec.model_dump(mode="json")
    tl = line(spec)
    q = {k: inputs[k] for k in device_solver.REQUIRED}
    bare = design_analysis.spectrum(q)
    if bare["ej_over_ec"] < 20 or not .1 < bare["f01_ghz"] < 50:
        raise ValueError("工作点超出读出模型范围，需 EJ,eff/EC ≥ 20 且 0.1 < f₀₁ < 50 GHz")
    design_analysis.check_solver(q, bare)
    low = _coupled(spec, tl, bare, 4, 4, 64)
    high = _coupled(spec, tl, bare, 6, 7, 96)
    delta = max(abs(low[k]-high[k])*mult for k, mult in (
        ("chi_mhz", 1), ("qubit_dressed_ghz", 1000), ("cavity_ground_ghz", 1000),
        ("cavity_excited_ghz", 1000), ("g_mhz", 1)))
    g = high["g_mhz"]
    fr = tl["fr_ghz"]*1000
    fq = bare["f01_ghz"]*1000
    if g > .1*min(fr, fq):
        raise ValueError("耦合超出试算范围，请减小耦合支路或改用完整电路模型")
    width = tl["linewidth_mhz"]
    poles = _poles(fq, fr, g, width)
    ref = device_solver.solve({**q, "fr_ghz": tl["fr_ghz"], "g_mhz": g})["readout"]
    safe = min(high["min_overlap"], low["min_overlap"]) >= .8 and delta < .1
    perturbative = ref["chi_mhz"] is not None and safe and (not g or abs(fq-fr)>10*width)
    warnings = [
        "电长度、阻抗、Q、耦合支路和位置为输入假设。静电互容不能直接作 g，支路已包含在输入总电容内。",
        "分布线忽略端部及负载修正。弱探测 S21 只作模型示意。耗散只计零温、平坦腔浴，未加入本征损耗和滤波器。",
        "高能级权重是本征态混合，不能作为门泄漏率。所有结果均未用实物或频谱标定。",
    ]
    if not safe:
        warnings.append("模式混合或截断差异过大，不给出可辨识的 χ、状态分辨峰和 Purcell 时间。请检查混合模。")
    elif not perturbative:
        warnings.append("超出远失谐近似的显示范围，隐藏三能级近似 χ 和近似 Purcell 时间。")
    if g == 0:
        warnings.append("此位置或支路的耦合为零，当前腔浴不给出有限寿命。")
    if spec.source == "review_baseline":
        warnings.append("场复核摘要由调用者声明，仅链接四项基线。需与对应报告一起复核。")
    purcell = {
        "dressed_us": _lifetime(width*high["bath_weight_10"]) if safe and g else None,
        "pole_us": _lifetime(max(poles, key=lambda v: v["qubit_weight"])["linewidth_mhz"]) if safe and g else None,
        "far_us": _lifetime(width*(g/(fq-fr))**2) if perturbative and g else None,
    }
    if not safe:  # Preserve assignment confidence, not a spurious state label.
        for run in (low, high):
            for key in ("cavity_ground_ghz", "cavity_excited_ghz", "qubit_dressed_ghz",
                        "higher_level_weight_11", "bath_weight_10", "chi_mhz"):
                run[key] = None
    result = {
        "schema": VERSION, "request": inputs, "line": tl, "qubit": bare, "dressed": high, "cutoff": low,
        "max_cutoff_delta_mhz": delta, "mixed_modes": poles, "purcell": purcell,
        "s21": _s21(tl, high if safe and perturbative else None),
        "detuning_mhz": fq-fr, "perturbation_valid": perturbative,
        "chi_approx_mhz": ref["chi_mhz"] if perturbative else None,
        "status": "identified" if safe else "mixed", "warnings": warnings,
        "packages": {k: version(k) for k in ("numpy", "scipy", "scqubits")},
    }
    return {**result, "sha256": device_solver.digest(result)}
