"""Electrostatics of zero-thickness coplanar terminals on a two-layer slab.

Discrete in the periodic x,y plane, analytic in z. The slab and vacuum are
terminated by grounded planes; z=0 is the metal/dielectric interface. Solving
for free charges enforces zero free charge in gaps, not zero potential there.
Lengths in µm, capacitances in fF, interface charges in fC for 1 V excitation.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.constants import epsilon_0
from scipy.fft import irfft2, rfft2

VERSION = "sq01-planar-laplace-v1"
TERMINALS = ("Q1", "R1", "XY")
EPS_FF_UM = epsilon_0 * 1e9
RESIDUAL = 1e-10


def symbol(n, pitch, medium):
    """Dirichlet-to-Neumann multiplier including cell area and the DC mode."""
    w = (2 / pitch) * np.sin(np.pi * np.arange(n) / n)
    k = np.hypot(w[:, None], w[None, :n//2+1])

    def admittance(height):
        return np.divide(k, np.tanh(k*height), out=np.full_like(k, 1./height), where=k != 0)

    kernel = EPS_FF_UM * pitch**2 * (
        medium["epsilon_r"] * admittance(medium["substrate_um"]) + admittance(medium["lid_um"])
    )
    return k, kernel


def _solve(rhs, operator, precondition):
    """Preconditioned CG on the metal-only submatrix of the slab Green operator."""
    q = np.zeros_like(rhs)
    r = rhs.copy()
    z = precondition(r)
    d = z.copy()
    rz = (r*z).sum()
    for it in range(1, 101):
        ad = operator(d)
        denom = (d*ad).sum()
        if not denom > 0:
            raise ValueError("静电算子失去正定性，请核对几何与介质")
        alpha = rz / denom
        q += alpha * d
        r -= alpha * ad
        if np.max(np.abs(r)) <= RESIDUAL:
            return q, it
        z = precondition(r)
        new = (r*z).sum()
        d = z + (new / rz)*d
        rz = new
    raise ValueError("未达到导体电势残差要求，请调整网格或几何范围")


def _upper_field(potential, k, pitch, lid, z):
    """|E| above the sheet, from analytic z and finite-volume lateral gradients."""
    # Stable sinh(k*(lid-z))/sinh(k*lid) and -d/dz; explicit constant mode.
    den = -np.expm1(-2*k*lid)
    a, b = np.exp(-k*z), np.exp(-k*(2*lid-z))
    tf = np.divide(a-b, den, out=np.full_like(k, 1-z/lid), where=k != 0)
    normal = np.divide(k*(a+b), den, out=np.full_like(k, 1/lid), where=k != 0)
    freq = rfft2(potential)
    plane = irfft2(freq*tf, s=potential.shape)
    squared = irfft2(freq*normal, s=potential.shape)**2
    for ax in (0, 1):
        # Half the energy of each incident edge is allocated to each node.
        edge = ((np.roll(plane, -1, axis=ax) - plane) / pitch)**2
        squared += .5*(edge + np.roll(edge, 1, axis=ax))
    return np.sqrt(squared)*1000.


def _average(a, size):
    factor = len(a)//size
    return a.reshape(size, factor, size, factor).mean(axis=(1, 3))


def _display_mask(mask, size):
    # Show a thin trace even when its occupancy of a display tile is below 50%.
    occupancy = np.stack([_average(mask == i, size) for i in range(1, 5)])
    return np.where(occupancy.max(axis=0) > 0, occupancy.argmax(axis=0)+1, 0).tolist()


def solve(mask, side_um, medium, *, display=False):
    """Excite each terminal once; extract the grounded Maxwell matrix by summing charge."""
    n = len(mask)
    if (n < 4 or mask.shape != (n, n) or not np.isin(mask, range(5)).all()
            or not 0 < side_um < math.inf or not all(0 < medium[key] < math.inf
                for key in ("epsilon_r", "substrate_um", "lid_um"))):
        raise ValueError("请核对网格、介电常数和上下边界距离")
    pitch = side_um/n
    metal = np.flatnonzero(mask)
    labels = mask.ravel()[metal].astype(int)
    counts = np.bincount(labels, minlength=5)
    if min(counts[1:4]) == 0:
        raise ValueError("有导体未被网格采到，请加密网格或缩小计算域")
    k, kernel = symbol(n, pitch, medium)
    green = 1/kernel
    grid = np.zeros((n,n), float)

    def transform(values, multiplier):
        grid.flat[metal] = values
        return irfft2(rfft2(grid)*multiplier, s=grid.shape)

    def restrict(values, multiplier):
        return transform(values, multiplier).ravel()[metal]

    matrix = np.zeros((3,3))
    cases, diagnostics = [], []
    size = math.gcd(n, 128)
    z = min(pitch, medium["lid_um"]/2)
    for col, name in enumerate(TERMINALS):
        unit = (labels == col+1).astype(float)
        charges, it = _solve(unit, lambda q: restrict(q, green), lambda v: restrict(v, kernel))
        voltage = transform(charges, green)
        residual = float(np.max(np.abs(voltage.ravel()[metal] - unit)))
        if not residual <= RESIDUAL*2:
            raise ValueError("导体电势约束未满足，请核对网格")
        charge_sums = np.bincount(labels, weights=charges, minlength=5)
        matrix[:, col] = charge_sums[1:4]
        # The total electrode charge must be balanced by the two grounded plates.
        screens = -float(voltage.sum())*kernel[0,0]
        balance = float(abs(screens + charge_sums.sum()))
        diagnostics.append({"terminal": name, "iterations": it, "residual_v": residual,
                            "screen_charge_fc": float(screens), "planar_ground_fc": float(charge_sums[4]),
                            "charge_imbalance_fc": balance})
        if display:
            strength = _upper_field(voltage, k, pitch, medium["lid_um"], z)
            cases.append({
                "terminal": name,
                "potential_v": np.round(_average(voltage, size), 7).tolist(),
                "field_kv_m": np.round(_average(strength, size), 6).tolist(),
            })
    reciprocity = float(np.abs(matrix - matrix.T).max())
    sym = (matrix + matrix.T)/2
    scale = float(sym.diagonal().max())
    if (not np.isfinite(sym).all() or reciprocity > scale*1e-7
            or min(np.linalg.eigvalsh(sym)) <= 0 or min(sym.sum(axis=1)) < -scale*1e-8
            or max(sym[0,1], sym[0,2], sym[1,2]) > scale*1e-8
            or max(row["charge_imbalance_fc"] for row in diagnostics) > scale*1e-7):
        raise ValueError("静电矩阵未通过互易性、正定性、符号或电荷守恒检查")
    return {
        "matrix_ff": sym.tolist(), "raw_matrix_ff": matrix.tolist(),
        "grid": n, "pitch_um": pitch, "reciprocity_ff": reciprocity,
        "max_residual": max(d["residual_v"] for d in diagnostics), "excitations": diagnostics,
        "areas_um2": {key: float(counts[i+1]*pitch**2) for i, key in enumerate((*TERMINALS, "ground"))},
        "field": {"size": size, "mask": _display_mask(mask, size), "z_um": z,
                  "excitations": cases} if display else None,
    }
