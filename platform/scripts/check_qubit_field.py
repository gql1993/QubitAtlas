"""Replay a QubitAtlas field JSON with Python 3.11+, NumPy and SciPy.

From a directory of exports run
    python check_qubit_field.py A01-768.json
    python check_qubit_field.py --all
This independent implementation uses gap potentials instead of conductor
charges. It starts from exported polygons, without using a database, GDS
parser, app solver or scqubits. The model and discretization are the same.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.constants import e, h
from scipy.fft import irfft2, rfft2


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_signed(path):
    doc = json.loads(path.read_bytes())
    expected = doc.pop("sha256")
    data = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    require(sha(data.encode()) == expected, "Report SHA-256 mismatch")
    doc["sha256"] = expected
    return doc


def read(path):
    doc = read_signed(path)
    require(doc["solver"]["version"] == "sq01-planar-laplace-v1", "Unsupported solver version")
    require(doc["solver"]["terminal_order"] == ["Q1", "R1", "XY"], "Unexpected port order")
    return doc


def sample(geometry, n):
    # Classify cell centres by ray crossings. Rows increase with physical y.
    labels = np.zeros((n, n), dtype=np.uint8)
    coords = np.arange(n) + .5
    for key, rings in geometry["polygons_um"].items():
        code = ["", "q1", "r1", "xy", "ground"].index(key)
        require(len(rings) == 1 and 3 <= len(rings[0]) <= 40000, "Unsupported contour")
        points = (np.asarray(rings[0]) - geometry["origin_um"]) * (n / geometry["side_um"])
        x, y = points.T
        x2, y2 = np.roll(points, -1, axis=0).T
        for i, row in enumerate(coords):
            edges = np.flatnonzero((y > row) ^ (y2 > row))
            if not len(edges):
                continue
            fraction = (row-y[edges])/(y2[edges]-y[edges])
            hits = x[edges] + (x2[edges]-x[edges])*fraction
            inside = np.searchsorted(np.sort(hits), coords, side="right") % 2 == 1
            require(not labels[i, inside].any(), "Overlapping electrodes")
            labels[i, inside] = code
    return labels


def solve(labels, side, medium, eps):
    """Minimize field energy on the unpatterned interface, with fixed metal voltages."""
    n = len(labels)
    pitch = side/n
    kx = 2*np.pi*np.fft.rfftfreq(n)
    ky = 2*np.pi*np.fft.fftfreq(n)
    k = np.sqrt(np.maximum(0., 4 - 2*np.cos(kx) - 2*np.cos(ky[:, None])))/pitch
    k[0, 0] = 1e-18  # limiting value of k*coth(kH) = 1/H
    y = eps*pitch**2*k*(1/np.tanh(k*medium["lid_um"])
                       + medium["epsilon_r"]/np.tanh(k*medium["substrate_um"]))
    metal = labels != 0

    def on_gaps(x, factor):
        out = irfft2(rfft2(x)*factor)
        out[metal] = 0.
        return out

    inv = 1/y
    matrix = np.zeros((3, 3))
    voltages = []
    for col in range(3):
        u = (labels == col + 1).astype(float)
        residual = -on_gaps(u, y)
        direction = on_gaps(residual, inv)
        norm = np.sum(direction*residual)
        for _ in range(150):
            action = on_gaps(direction, y)
            step = norm/np.sum(action*direction)
            u += step*direction
            residual -= step*action
            if np.abs(residual).max() < y.max()*1.e-12:
                break
            z = on_gaps(residual, inv)
            value = np.sum(residual*z)
            direction = z + (value/norm)*direction
            norm = value
        else:
            raise ValueError("Gap charge did not converge")
        charge = irfft2(rfft2(u)*y)
        matrix[:, col] = [charge[labels == i].sum() for i in [1, 2, 3]]
        if n % 128 == 0:
            voltages.append(u.reshape(128, n//128, 128, n//128).mean(axis=(1, 3)))
    return matrix, voltages


def spectrum(matrix, circuit):
    # Drive Q1 with unit charge on the submatrix of non-grounded nodes.
    size = {"grounded": 1, "floating_r1": 2, "floating_both": 3}[circuit["termination"]]
    cap = 1/np.linalg.inv(matrix[:size, :size])[0, 0] + circuit["junction_ff"]
    phase = 2j*np.pi*circuit["flux_phi0"]
    current = circuit["ic1_na"] + circuit["ic2_na"]*np.exp(phase)
    hopping = -current*1e-18/(8*np.pi*e)
    ec = e**2/(2*h*cap*1e-6)
    diagonal = 4*ec*np.arange(-96, 97)**2
    upper = np.diag(np.full(192, hopping), k=1)
    a, b, c = np.linalg.eigvalsh(np.diag(diagonal) + upper + upper.conj().T)[:3]
    return cap, b-a, c-b, (c-2*b+a)*1000


def verify(path, design_path=None):
    doc = read(path)
    settings, geometry, mesh = doc["request"], doc["geometry"], doc["mesh"]
    n = settings["grid"]
    eps = doc["solver"]["epsilon_0_ff_um"]
    require(n in (256, 384, 512, 768) and mesh["grid"] == n, "Invalid grid")
    require(abs(eps / 0.00885418782 - 1) < 1.e-7, "Unexpected permittivity")
    circuit = settings["circuit"]
    peak = 0.
    for prefix, size in (("", n), ("coarse_", n//2)):
        if prefix and mesh["coarse_matrix_ff"] is None:
            continue
        labels = sample(geometry, size)
        require(sha(labels.tobytes()) == mesh[prefix+"mask_sha256"], "Raster SHA-256 mismatch")
        matrix, potentials = solve(labels, geometry["side_um"], settings["medium"], eps)
        reference = mesh["coarse_matrix_ff"] if prefix else doc["matrix_ff"]
        error = np.max(np.abs(matrix-reference))
        peak = max(error, peak)
        np.testing.assert_allclose(matrix, reference, rtol=1e-8, atol=1e-6)
        cap, f01, f12, alpha = spectrum(matrix, circuit)
        if prefix:
            np.testing.assert_allclose(cap, mesh["coarse_capacitance_ff"], rtol=1e-8)
            if mesh["coarse_f01_ghz"] is not None:
                np.testing.assert_allclose(f01, mesh["coarse_f01_ghz"], rtol=1e-8, atol=1e-8)
            continue
        for i, potential in enumerate(potentials):
            saved = doc["field"]["excitations"][i]["potential_v"]
            np.testing.assert_allclose(potential, saved, rtol=0, atol=6e-8)
        energy = doc["energy"]
        np.testing.assert_allclose(cap, energy["capacitance_ff"], rtol=1e-8)
        require(all(energy["inputs"][k] == circuit[k] for k in ("ic1_na", "ic2_na", "flux_phi0"))
                and energy["inputs"]["capacitance_ff"] == energy["capacitance_ff"], "Circuit mismatch")
        spec = energy["spectrum"]
        if spec:
            np.testing.assert_allclose([f01, f12, f01+f12, alpha/1000],
                                       [spec["f01_ghz"], spec["f12_ghz"], spec["e02_ghz"],
                                        spec["anharmonicity_mhz"]/1000], rtol=1e-8, atol=1e-8)
        info = f"C={cap:.6f} fF, " + (f"f01={f01:.9f} GHz, alpha={alpha:.6f} MHz" if spec else "spectrum blocked")
    coarse = "fine only" if mesh["coarse_matrix_ff"] is None else "both grids"
    if design_path:
        design = read_signed(design_path)
        require(energy["can_transfer"] and design["mode"] == "manual"
                and design.get("field_reference_sha256") == doc["sha256"]
                and design["inputs"] == energy["inputs"], "Design reference or operating point mismatch")
        for k in ("f01_ghz", "f12_ghz", "anharmonicity_mhz"):
            np.testing.assert_allclose(design["baseline"][k], spec[k], rtol=1e-8, atol=1e-7)
        info += ", design link verified"
    return f"{path.name} PASS ({coarse}), {info}, max |dCij|={peak:.3g} fF"


def refine(path):
    """Out-of-sample grid study. Keep geometry and circuit fixed, with no further tuning."""
    from scipy.ndimage import label
    doc = read(path)
    geometry, request = doc["geometry"], doc["request"]
    yield "grid,pitch_um,Csum_fF,Cm_q1_r1_fF,f01_GHz,alpha_MHz,mask_sha256"
    for n in (384, 512, 768, 1024, 1280, 1536):
        labels = sample(geometry, n)
        for code in range(1, 5 if "ground" in geometry["polygons_um"] else 4):
            require(label(labels == code)[1] == 1, "Disconnected net on this grid")
        for a, b in ((labels[:-1], labels[1:]), (labels[:, :-1], labels[:, 1:])):
            require(not ((a != b) & (a > 0) & (b > 0)).any(), "Unresolved gap on this grid")
        side = geometry["side_um"]
        matrix, _ = solve(labels, side, request["medium"], doc["solver"]["epsilon_0_ff_um"])
        cap, f01, _, alpha = spectrum(matrix, request["circuit"])
        yield f"{n},{side/n},{cap},{-matrix[0, 1]},{f01},{alpha},{sha(labels.tobytes())}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="*")
    parser.add_argument("--all", action="store_true", help="Read all JSON files in the working directory")
    parser.add_argument("--design", type=Path, help="Check one linked, unmodified design baseline too")
    parser.add_argument("--refine", action="store_true", help="Extra resolution study up to 1536, CSV output")
    args = parser.parse_args()
    paths = sorted(Path.cwd().glob("*.json")) if args.all else args.reports
    if not paths:
        parser.error("Specify one or more JSON reports, or --all")
    if args.design and len(paths) != 1:
        parser.error("--design requires exactly one field report")
    if args.refine:
        if args.design or args.all or len(paths) != 1:
            parser.error("--refine requires one field report and no other option")
        verify(paths[0])
        for row in refine(paths[0]):
            print(row, flush=True)
        raise SystemExit(0)
    for path in paths:
        print(verify(path, args.design), flush=True)
