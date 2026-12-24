"""Full charge-charge coupling of a split transmon and one linear mode at ng=0.

Coordinates for the supplied capacitance matrix are [qubit, resonator].
Energies are divided by h and expressed in GHz.  The oscillator is phase
rotated so its *charge* quadrature is proportional to a + a†.  This permits a
real symmetric matrix and retains the counter-rotating terms.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.constants import e, h, hbar
from scipy.linalg import eigh, eigh_tridiagonal

from .design_analysis import NCUT

VERSION = "qa-squid-resonator/1"
_BASE = dict(charge_cutoff=NCUT, transmon_levels=10, fock_levels=8)
_EXPANDED = dict(charge_cutoff=NCUT + 16, transmon_levels=12, fock_levels=10)
_LEVELS = 8
_TOLERANCE_MHZ = .05


def _finite(value):
    return type(value) in (int, float) and -1e10 <= value <= 1e10


def _check(cap_ff, params):
    try:
        (c, k), (k2, d) = cap_ff
        if not all(_finite(v) for v in (c, k, k2, d)):
            raise ValueError
        a, b, flux, l = (params[key] for key in ("ic1_na", "ic2_na", "flux_phi0", "inductance_nh"))
        if not all(_finite(v) for v in (a, b, flux, l)):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("请提供有限数值的二阶有效电容矩阵、临界电流、磁通及谐振电感。") from exc
    if not math.isclose(k, k2, rel_tol=1e-12, abs_tol=1e-12) or c <= 0 or d <= 0 or k*k >= c*d:
        raise ValueError("有效电容矩阵应为对称正定矩阵，无法建立稳定的两模哈密顿量。")
    if not (1 <= c <= 1e4 and 1 <= d <= 1e4 and .1 <= l <= 200):
        raise ValueError("联合模型要求有效对角电容为 1 至 10000 fF，读出电感为 0.1 至 200 nH。")
    if not (.01 <= a <= 500 and .01 <= b <= 500 and -.5 <= flux <= .5):
        raise ValueError("联合模型的临界电流限 0.01 至 500 nA，磁通偏置限 ±0.5 Φ₀。")
    if abs(k) / math.sqrt(c*d) > .5:
        raise ValueError("电容耦合过强，超出当前两模截断适用范围，请复核电容及边界条件。")
    return c, k, d, a, b, float(flux), l


def _bare(ec, ej, cutoff, count):
    """Diagonalize Hq in reflection-even and -odd combinations of |±n⟩.

    n has no same-parity matrix elements, and maps |n,+⟩ to n|n,−⟩.
    This resolves the exact ±n degeneracy at symmetric half flux.
    """
    charge = np.arange(cutoff+1, dtype=float)
    diag = 4*ec*charge**2
    off = np.full(cutoff, -.5*ej)
    off[0] *= math.sqrt(2.)
    sectors = [eigh_tridiagonal(diag[p:], off[p:], select="i", select_range=(0, count-1),
                                check_finite=False) for p in (0, 1)]
    # Eigenvector signs are not part of LAPACK's contract. Use the first
    # largest-magnitude coefficient in increasing |n| order and make it positive.
    for _, vectors in sectors:
        magnitudes = np.abs(vectors)
        pivot = np.argmax(magnitudes >= magnitudes.max(axis=0)-1e-12, axis=0)
        vectors *= np.sign(vectors[pivot, np.arange(count)])
    (even, u), (odd, v) = sectors
    n = (u[1:].T * charge[1:]) @ v
    return (even-even[0], odd-even[0]), n


def _lower(energies, charge, fr, coupling, photons, parity):
    """Lower triangle for one parity. Adjacent Fock blocks alone couple."""
    count = len(energies[0])
    diagonal = np.concatenate([energies[(m+parity) % 2] + m*fr for m in range(photons)])
    mat = np.diag(diagonal)
    for m in range(1, photons):
        start = m*count
        charge_block = charge if (m+parity) % 2 == 0 else charge.T
        mat[start:start+count, start-count:start] = (coupling * math.sqrt(m)) * charge_block
    return mat


def _block(mat, coupling, parity):
    if coupling == 0:
        order = np.argsort(mat.diagonal(), kind="stable")
        return mat.diagonal()[order], np.eye(len(mat))[:,order] if parity else None
    if parity == 0:
        return eigh(mat, eigvals_only=True, check_finite=False, subset_by_index=(0,_LEVELS-1)), None
    return eigh(mat, check_finite=False)


def _matrix(blocks, basis):
    """Serialize exactly the parity blocks used for the working-point solve."""
    count = basis["transmon_levels"]//2
    labels, upper = [], []
    for parity, lower in enumerate(blocks):
        offset = len(labels)
        for m in range(basis["fock_levels"]):
            for i in range(count):
                labels.append(f"|{2*i + (m+parity)%2},{m}⟩")
        for row, col in zip(*np.nonzero(lower.T)):
            value = round(float(lower[col,row]), 11)
            if value:
                upper.append([offset+int(row), offset+int(col), value])
    return dict(dimension=len(labels), unit="GHz", index_base=0, basis=labels, upper=upper,
                bare_indices=dict(ground=labels.index("|0,0⟩"), qubit=labels.index("|1,0⟩"),
                                  resonator=labels.index("|0,1⟩")),
                reference="裸态 |0,0⟩ 的对角元取零。对角化后减去最低本征值，得到相对联合基态的频率。",
                order="|i,m⟩ 中 i 为裸量子比特能级，m 为光子数。总偶宇称在前，块内按 m、i 排序。",
                phase="电荷反射基按 |n| 递增，各本征向量的最大绝对系数取正，并列时取首项。",
                storage="实对称上三角 [行,列,值]，下三角镜像补齐。数值保留至 10⁻¹¹ GHz。")


def _spectrum(ec, ej, fr, coupling, basis, *, include_matrix=False):
    count = basis["transmon_levels"]//2
    energies, charge = _bare(ec, ej, basis["charge_cutoff"], count)
    blocks = [_lower(energies, charge, fr, coupling, basis["fock_levels"], p) for p in (0,1)]
    matrix = _matrix(blocks, basis) if include_matrix else None
    even, _ = _block(blocks[0], coupling, 0)
    odd, vectors = _block(blocks[1], coupling, 1)
    # In the odd sector the two bare target states are |q₁,0⟩ and |q₀,1⟩.
    q, r = vectors[0]**2, vectors[count]**2
    pair = sorted(np.argsort(-(q+r), kind="stable")[:2])
    odd = odd - even[0]
    even = even - even[0]
    if odd[0] < -1e-9:
        raise ValueError("联合基态奇偶校验未通过，请复核模型参数。")
    # Degenerate levels are ordered even first, independent of roundoff noise.
    levels = [(round(float(energy), 10), p, i) for p, seq in enumerate((even, odd))
              for i, energy in enumerate(seq[:_LEVELS])]
    levels = sorted(levels)[:_LEVELS]
    lower, upper = (float(odd[i]) for i in pair)
    values = np.array([lower, upper, *(entry[0] for entry in levels)])
    if not np.isfinite(values).all():
        raise ValueError("联合能谱非有限，请核对单位、元件参数和矩阵。")
    return dict(energies=values, levels=levels, q=q, r=r, pair=pair, matrix=matrix, bare=float(energies[1][0]),
                n01=abs(float(charge[0,0])))


def _point(x, data, fr, coupling, zero_ej):
    i, j = data["pair"]
    q, r = data["q"], data["r"]
    lo, hi = (float(v) for v in data["energies"][:2])
    # The two branches do not necessarily coincide with E1 and E2.
    clear = max(min(q[i], r[j]), min(r[i], q[j])) >= .8
    return dict(x=x, y=round(lo, 10), upper=round(hi, 10), bare_q=round(data["bare"], 10),
                levels_ghz=[entry[0] for entry in data["levels"]],
                bare_r=round(fr, 10), g_mhz=round(1000*abs(coupling)*data["n01"], 7),
                split_mhz=round((hi-lo)*1000, 7), ambiguous=bool(not clear or hi-lo < 1e-8 or zero_ej),
                lower_q_weight=round(float(q[i]), 10), lower_r_weight=round(float(r[i]), 10),
                upper_q_weight=round(float(q[j]), 10), upper_r_weight=round(float(r[j]), 10))


def _levels(data):
    return [dict(index=index, ghz=energy, parity="odd" if p else "even",
                 qubit_weight=round(float(data["q"][i]), 10) if p else 0.,
                 resonator_weight=round(float(data["r"][i]), 10) if p else 0.)
            for index, (energy,p,i) in enumerate(data["levels"])]


def solve(cap_ff, params):
    """Return a portable two-mode eigensystem summary and a flux scan, no database writes."""
    c, k, d, a, b, flux, inductance = _check(cap_ff, params)
    det = c*d - k*k
    # In SI units the diagonal of C^{-1} sets the two local charging terms.
    aqq, aqr, arr = (v*1.e15/det for v in (d, -k, c))
    ec = .5*e**2 * aqq / (h*1e9)
    inductance_h = inductance*1e-9
    fr = math.sqrt(arr/inductance_h) / (2*math.pi*1e9)
    impedance = math.sqrt(inductance_h*arr)
    qzpf = math.sqrt(hbar/(2*impedance))
    coupling = (2*e)*aqr*qzpf / (h*1e9)
    # Symmetry around zero permits both signs to share the same eigenproblem.
    samples = sorted({i/200 for i in range(-100,101)} | {flux})
    points, cache = [], {}
    errors = []
    for x in samples:
        absolute = abs(x)
        if absolute not in cache:
            phi = math.pi*absolute
            ej = math.hypot((a+b)*math.cos(phi), (a-b)*math.sin(phi))*1.e-18/(4*math.pi*e)
            if absolute == .5:
                ej = abs(a-b)*1.e-18/(4*math.pi*e)
            data = _spectrum(ec, ej, fr, coupling, _BASE, include_matrix=absolute == abs(flux))
            refined = _spectrum(ec, ej, fr, coupling, _EXPANDED)
            delta = float(np.max(np.abs(refined["energies"]-data["energies"])))*1000
            if delta > _TOLERANCE_MHZ:
                raise ValueError(f"磁通 {x:.6g} Φ₀ 处加大基底后联合能谱变化 {delta:.4g} MHz，"
                                 f"超过 {_TOLERANCE_MHZ:g} MHz，暂不输出未收敛的模型。")
            cache[absolute] = ej, data, delta
        ej, data, delta = cache[absolute]
        errors.append(delta)
        point = _point(x, data, fr, coupling, ej == 0.)
        points.append(point)
        if x == flux:
            active = point
    ej, work, _ = cache[abs(flux)]
    result = dict(flux_phi0=flux, bare_q_ghz=active["bare_q"], bare_r_ghz=active["bare_r"],
                  lower_ghz=active["y"], upper_ghz=active["upper"], levels=_levels(work),
                  **{k:v for k,v in active.items() if k not in {"x","y","upper","bare_q","bare_r"}})
    ham = dict(version=VERSION, **_BASE, matrix=work["matrix"], ng=0., rotating_wave=False, ec_ghz=ec, ej_eff_ghz=ej,
               fr_ghz=fr, impedance_ohm=impedance, q_zpf_c=qzpf, coupling_ghz=coupling,
               n01=round(work["n01"], 11), inverse_cap_per_ff=[[d/det,-k/det],[-k/det,c/det]],
               equations=["H/h = 4(EC/h)n² − (EJ/h) cos φ + fᵣ a†a + gₙ n(a + a†)",
                          "A = C⁻¹，EC = e² Aqq/2，EJ = ℏ |Ic1 + Ic2 exp(2πi Φ/Φ₀)|/(2e)",
                          "fᵣ = √(Arr/Lr)/(2π)，Qzpf = √(ℏ/(2√(Lr Arr)))",
                          "gₙ = 2e Aqr Qzpf/h，g₀₁ = |gₙ ⟨0|n|1⟩|"],
               basis="n = −N…N，偶、奇电荷反射态各留一半。谐振腔取电荷正交分量 a + a†，按总宇称分块。",
               assignment="选取与 |1,0⟩、|0,1⟩ 子空间总投影最大的两个奇宇称态，按相对基态的频率升序排列。")
    warnings = ["单激发分支按裸态投影筛选，未必是最低两级。g₀₁ 是裸态耦合矩阵元，频差通常不等于 2g₀₁。"]
    if coupling == 0:
        warnings.append("有效互电容为零，两模解耦，裸频相交处没有耦合劈裂。")
    if any(p["ambiguous"] for p in points):
        warnings.append("存在裸态权重低于 80% 或简并的点。此时分支按频率排序，不宜固定指认为量子比特或谐振腔。")
    if a == b:
        warnings.append("对称双结在半磁通处 EJ 为零，电荷态简并，裸跃迁取奇宇称支。")
    if cache[.5][0]/ec < 20:
        warnings.append("扫描区含 EJ/EC < 20 的点。此处固定偏置电荷为零，电荷色散可能显著。")
    metrics = [dict(label=label, value=result[key], unit=unit) for key, label, unit in (
        ("lower_ghz","下支跃迁","GHz"), ("upper_ghz","上支跃迁","GHz"),
        ("g_mhz","裸态耦合 g₀₁","MHz"), ("split_mhz","工作点频差","MHz"))]
    convergence = dict(base=dict(_BASE), expanded=dict(_EXPANDED), max_delta_mhz=round(max(errors), 7),
                       tolerance_mhz=_TOLERANCE_MHZ, passed=True, points=len(points),
                       worst_flux_phi0=points[errors.index(max(errors))]["x"],
                       checked="逐点比较最低 8 级相对基态频率及两个投影分支，差值仅反映截断敏感性。")
    curve = dict(x_label="外磁通", x_unit="Φ₀", y_label="联合跃迁频率", y_unit="GHz", points=points)
    return dict(hamiltonian=ham, result=result, convergence=convergence, curve=curve, metrics=metrics, warnings=warnings)
