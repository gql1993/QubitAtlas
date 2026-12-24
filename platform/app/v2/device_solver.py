"""SQ-01 two-junction spectrum and optional dispersive readout estimate.

Recalculate a workbench snapshot from platform/ with
    python -m app.v2.device_solver run.json
No database, drawing files or running service are required.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .rabi_model import transmon


MODEL = "sq01-transmon-readout-v1"
REQUIRED = ("ic1_na", "ic2_na", "capacitance_ff", "flux_phi0")
OPTIONAL = ("fr_ghz", "g_mhz")
UNITS = dict(zip(REQUIRED + OPTIONAL, ("nA", "nA", "fF", "Φ0", "GHz", "MHz")))
EXAMPLE = dict(zip(REQUIRED + OPTIONAL, (20.0, 18.0, 80.0, 0.1, 6.8, 75.0)))


def digest(material: dict) -> str:
    canonical = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def solve(inputs: dict) -> dict:
    if set(inputs) not in (set(REQUIRED), set(UNITS)):
        raise ValueError("能谱需提供两个结的临界电流、总电容及磁通。读出估算须同时提供谐振频率和耦合强度。")
    result = transmon(**{key: inputs[key] for key in REQUIRED})
    result["model_version"] = MODEL
    result["readout"] = None
    result["warnings"] = []
    if result["ej_over_ec"] < 20:
        result["warnings"].append("当前 EJ/EC 较小，需复核电荷色散和弱非谐近似。")
    if "fr_ghz" not in inputs:
        return result

    fr, g = inputs["fr_ghz"], inputs["g_mhz"]
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (fr, g))
            or not 0 < fr <= 10_000 or not 0 <= g <= 1_000_000):
        raise ValueError("请核对读出频率和耦合强度的数值与单位")
    # Blais et al., Rev. Mod. Phys. 93, 025005 (2021), Eqs. 42–43.
    # Here all frequencies are divided by 2π. Use the computed signed
    # anharmonicity in the leading weakly anharmonic three-level approximation.
    delta = (result["f01_ghz"] - fr) * 1000
    alpha = result["anharmonicity_mhz"]
    readout = result["readout"] = {
        "fr_ghz": fr, "g_mhz": g, "detuning_mhz": delta,
        "chi_mhz": None, "separation_mhz": None,
    }
    result["assumptions"].append(
        "弱驱动三能级近似。Δ = f₀₁ − fᵣ，α = f₁₂ − f₀₁，Δ、α、g/2π 与 χ/2π 均用 MHz。"
    )
    # Conservative display guards, not experimental acceptance limits.
    if g == 0:
        readout.update(chi_mhz=0.0, separation_mhz=0.0)
    elif (abs(delta) < 10 * g or abs(delta + alpha) < 10 * math.sqrt(2) * g
            or result["ej_over_ec"] < 20 or alpha >= 0):
        result["warnings"].append(
            "超出本页色散近似的显示范围，仅列失谐。需检查 0→1、1→2 跃迁与腔的距离，或改用耦合模型。"
        )
    else:
        chi = g**2 * alpha / (delta * (delta + alpha))
        readout.update(chi_mhz=chi, separation_mhz=2 * abs(chi))
    return result


def replay(record: dict) -> dict:
    snapshot = record["snapshot"]
    if snapshot.get("model_version") != MODEL or digest(snapshot) != record["input_sha256"]:
        raise ValueError("模型版本或输入摘要不符")
    inputs = {item["key"]: item["value"] for item in snapshot["parameters"]}
    if (len(inputs) != len(snapshot["parameters"]) or inputs != record["inputs"]
            or snapshot["inputs"] != inputs
            or any(UNITS.get(item["key"]) != item["unit"] for item in snapshot["parameters"])):
        raise ValueError("参数记录和求解器输入不一致")
    calculated = solve(inputs)
    expected = record["result"]
    for name in ("solver", "solver_version", "model_version"):
        if expected[name] != snapshot[name]:
            raise ValueError(f"快照和计算记录的版本不一致 {name}")
    for name in (*REQUIRED, "ej1_ghz", "ej2_ghz", "ej_eff_ghz", "ec_ghz", "ej_over_ec", "ng", "ncut",
                 "f01_ghz", "f12_ghz", "anharmonicity_mhz"):
        if not math.isclose(expected[name], calculated[name], rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError(f"复算不一致 {name}")
    if bool(expected["readout"]) != bool(calculated["readout"]):
        raise ValueError("读出估算缺失")
    for name, value in (calculated["readout"] or {}).items():
        saved = expected["readout"][name]
        if saved != value and (saved is None or value is None or not math.isclose(
            saved, value, rel_tol=1e-8, abs_tol=1e-8
        )):
            raise ValueError(f"复算不一致 {name}")
    return calculated


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(json.loads(args.run.read_bytes())), indent=2, ensure_ascii=False))
    print("OK: input digest and scalar results match.")
