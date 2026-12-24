"""Conditional checks for A01 GDS geometry and Rabi XY pulse modifications.

The parameter generator is used only for verification. Both masks come from
the supplied streams. This report is a concept study, never a release record.
"""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
import math

from . import device_solver, field_geometry, field_solver, field_study
from .field_accuracy import Budget


def _shape(data, gap):
    from klayout import db
    from scripts import sq01_geometry as geo

    if not isinstance(data, bytes) or len(data) > 256 * 1024 or not data.startswith(b"\x00\x06\x00\x02"):
        raise ValueError("需要不超过 256 KiB 的 A01 GDSII 图纸")
    model = geo.geometry({"r1_q1_gap_um": gap})
    layout = db.Layout()
    layout.read_bytes(data)
    if (len(layout.top_cells()) != 1 or layout.top_cell().name != geo.TOP
            or not math.isclose(layout.dbu, .001, rel_tol=0, abs_tol=1e-12)):
        raise ValueError("A01 顶层单元或数据库单位错误")
    # Reject extra layers and array expansion before any recursive region operations.
    groups = model["groups"]
    if ({(i.layer, i.datatype) for i in layout.layer_infos()} !=
            {(g["layer"], g["datatype"]) for g in groups} | {(998, 0), (999, 0)}):
        raise ValueError("A01 图层集发生变化")
    edges = [(cell.name, ref.cell.name, ref.size()) for cell in layout.each_cell() for ref in cell.each_inst()]
    expected_edges = [(g["parent"], g["cell"], 1) for g in groups]
    if layout.cells() != len(groups) + 1 or sorted(edges) != sorted(expected_edges):
        raise ValueError("A01 单元层级或实例数量异常")
    top = layout.top_cell()
    for g in groups:
        lid = layout.find_layer(g["layer"], g["datatype"])
        actual = db.Region(top.begin_shapes_rec(lid)).merged()
        expected = db.Region()
        for poly in g["polygons"]:
            expected += geo._region(poly)
        if actual.is_empty() or not (actual ^ expected.merged()).is_empty():
            raise ValueError("A01 回读轮廓与指定的间隙及固定几何不一致，图层 " + g["cad_layer"])
    # Extract polygons and measure actual segment gaps in the registered die frame.
    return field_geometry._extract(layout, None, {
        "source": "a01", "topcell": top.name, "layers": dict(field_geometry.A01_LAYERS),
        "gds_sha256": sha256(data).hexdigest(), "warnings": [],
        "parameters_um": model["parameters_um"], "origin_um": [0., 0.], "side_um": 12500.,
    })


def _level(shape, settings, n, warnings):
    result = field_study._level(shape, settings, n, display=False)
    energy = result["energy"]
    warnings.extend(energy["warnings"])
    if energy["reason"]:
        warnings.append(energy["reason"])
    spectrum = energy["spectrum"] or {}
    return {
        "grid": n, "pitch_um": result["pitch_um"], "mask_sha256": result["mask_sha256"],
        "matrix_ff": result["matrix_ff"], "reciprocity_ff": result["reciprocity_ff"],
        "max_residual_v": result["max_residual"], "convergence": energy["convergence"],
        "mutual_ff": energy["mutual_ff"]["q1_r1"], "capacitance_ff": energy["capacitance_ff"],
        "f01_ghz": spectrum.get("f01_ghz"), "anharmonicity_mhz": spectrum.get("anharmonicity_mhz"),
    }


def _delta(before, after, gap):
    def diff(key, factor=1.):
        if before[key] is None or after[key] is None:
            return None
        return (after[key] - before[key]) * factor

    return {"gap_um": gap, "mutual_ff": diff("mutual_ff"), "capacitance_ff": diff("capacitance_ff"),
            "f01_mhz": diff("f01_ghz", 1000), "anharmonicity_mhz": diff("anharmonicity_mhz")}


def _study(shape, settings, warnings):
    grid = settings["grid"]
    fine = _level(shape, settings, grid, warnings)
    mesh = {"coarse_grid": grid // 2, "coarse": None, "delta_c_percent": None,
            "delta_mutual_percent": None, "delta_f_mhz": None}
    try:
        coarse = _level(shape, settings, grid // 2, warnings)
    except ValueError as exc:
        warnings.append(f"粗网格无法复核，不能判断收敛。{exc}")
    else:
        d = _delta(coarse, fine, 0)
        mesh.update(coarse=coarse,
                    delta_c_percent=100 * abs(d["capacitance_ff"]) / fine["capacitance_ff"],
                    delta_mutual_percent=(100 * abs(d["mutual_ff"]) / fine["mutual_ff"]
                                          if fine["mutual_ff"] > 1e-9 else None),
                    delta_f_mhz=abs(d["f01_mhz"]) if d["f01_mhz"] is not None else None)
    return {**fine, "gds_sha256": shape["gds_sha256"], "gap_um": shape["gaps_um"]["r1_q1"],
            "areas_um2": shape["area_um2"], "mesh": mesh}


def _review(before, after, delta, coarse_delta, budget, warnings):
    """Screen the paired effect separately from absolute two-grid agreement.

    A small shift of the same metal edge can be lost to centre sampling even
    when both absolute predictions appear stable. These are numerical checks,
    not a confidence interval, a manufacturing tolerance or an acceptance test.
    """
    sides = (before, after)
    if before["mask_sha256"] == after["mask_sha256"]:
        warnings.append("细网格中两版金属采样完全相同，零差值不代表几何没有影响。")
        return "unresolved"
    if coarse_delta is None:
        return "unresolved"
    if before["mesh"]["coarse"]["mask_sha256"] == after["mesh"]["coarse"]["mask_sha256"]:
        warnings.append("粗网格未分辨此次改动，无法交叉复核差值。")
        return "unresolved"
    if any(d[k] is None for d in (delta, coarse_delta) for k in d):
        warnings.append("至少一组能谱未通过截断核对，频率变化不可判定。")
        return "unresolved"
    flags = []
    for name, key, metric in (("总电容", "delta_c_percent", "total_percent"),
                              ("互电容", "delta_mutual_percent", "mutual_percent"),
                              ("工作频率", "delta_f_mhz", "frequency_mhz")):
        if any(s["mesh"][key] is None or s["mesh"][key] > budget[metric] for s in sides):
            flags.append(name)
    if flags:
        warnings.append("、".join(flags) + "的粗细网格偏差超出暂定数值复核范围。")
    # Compare the change itself at both resolutions. Do not claim the sign
    # when the mesh shift rivals the effect, or the energy cutoff can mask it.
    sensitive = bool(flags)
    for key, label in (("mutual_ff", "互电容"), ("capacitance_ff", "总电容"),
                       ("f01_mhz", "工作频率"), ("anharmonicity_mhz", "非谐性")):
        fine, coarse = delta[key], coarse_delta[key]
        floor = 2e-3 if key.endswith("_mhz") else 1e-8
        if fine * coarse <= 0 or abs(fine) <= max(floor, abs(fine - coarse)):
            warnings.append(label + "变化未能稳定分辨，不能据此判断增减。")
            sensitive = True
    if min(76., before["gap_um"], after["gap_um"]) < 3 * before["pitch_um"]:
        warnings.append("最窄引线或间隙不足三个细网格间距，需进一步加密。")
        sensitive = True
    return "mesh_sensitive" if sensitive else "consistent_trend"


def compare_layout(before_gds: bytes, after_gds: bytes, before_gap_um: int, after_gap_um: int,
                   grid: int = 512, *, medium=None, circuit=None) -> dict:
    """Run a paired study on two A01 layouts differing only in the R1–Q1 gap."""
    if not all(type(gap) is int and 50 <= gap <= 250 for gap in (before_gap_um, after_gap_um)):
        raise ValueError("A01 间隙须为 50 至 250 µm 整数")
    if before_gap_um == after_gap_um:
        raise ValueError("两版间隙相同，无需比较")
    settings = field_study.FieldRequest(project_id="PRJ-SQ01", geometry={"source": "a01"}, grid=grid,
                                        medium={} if medium is None else medium,
                                        circuit={} if circuit is None else circuit).model_dump(mode="json")
    warnings = ["A01 为概念补绘。介质、端接和结参数均为假设，计算结果不代表实测或工艺验收。",
                "只求解 Q1、R1、XY 和接地引出。贯通线、Z 线、SQUID 及结定位符未作为几何导体计入。"]
    with field_study._CAPACITY:
        try:
            original = _shape(before_gds, before_gap_um)
            modified = _shape(after_gds, after_gap_um)
        except (RuntimeError, OSError, OverflowError) as exc:
            raise ValueError("无法读取 A01 版图或提取导体轮廓") from exc
        before = _study(original, settings, warnings)
        after = _study(modified, settings, warnings)
    gap = after["gap_um"] - before["gap_um"]
    delta = _delta(before, after, gap)
    a, b = before["mesh"]["coarse"], after["mesh"]["coarse"]
    coarse_delta = _delta(a, b, gap) if a and b else None
    budget = Budget().model_dump()
    status = _review(before, after, delta, coarse_delta, budget, warnings)
    summary = {
        "unresolved": "两档网格未能共同分辨改动，请加密网格并检查模型。",
        "mesh_sensitive": "结果对离散网格敏感，仅列出两版数值，不据此判定增减或达标。",
        "consistent_trend": "改动趋势在两档网格下一致，仍需核对真实版图、工艺参数及更细网格。",
    }[status]
    report = {
        "kind": "layout", "source": "a01", "evidence_kind": "concept", "status": status,
        "summary": summary, "warnings": list(dict.fromkeys(warnings)),
        "grid": grid, "medium": settings["medium"], "circuit": settings["circuit"],
        "solver": {"version": field_solver.VERSION, "terminal_order": list(field_solver.TERMINALS),
                   "topcell": original["topcell"], "layers": original["layers"], "dbu_um": original["dbu_um"],
                   "origin_um": original["origin_um"], "side_um": original["side_um"],
                   "boundary": "金属零厚，底部和真空顶盖接地，横向周期延拓。各端口依次施加 1 V。",
                   "energy": "scqubits.TunableTransmon / ng=0", "epsilon_0_ff_um": field_solver.EPS_FF_UM,
                   "packages": {k: version(k) for k in ("numpy", "scipy", "scqubits", "klayout", "gdstk")}},
        "budget": budget, "before": before, "after": after, "delta": delta, "coarse_delta": coarse_delta,
    }
    return {**report, "sha256": device_solver.digest(report)}


_PULSE_EDGE = math.exp(-4.5)
_PULSE_TOL = 1e-7


def _area(u):
    """Integral from 0 to u of the truncated, pedestal-subtracted unit pulse."""
    value = math.sqrt(math.pi / 72) * (math.erf(math.sqrt(18) * (u-.5)) + math.erf(math.sqrt(4.5)))
    return (value - u * _PULSE_EDGE) / (1 - _PULSE_EDGE)


def _pulse(width, drive, detuning):
    import numpy as np
    import qutip
    from qutip.solver.integrator.integrator import IntegratorException

    def envelope(t):
        return (math.exp(-18 * (t/width - .5)**2) - _PULSE_EDGE) / (1 - _PULSE_EDGE)

    # In the frame of the carrier, sigma_z |0> = +|0>, with frequencies
    # in MHz and time in ns. The drawing's fast sinusoid is illustrative.
    scale = math.pi / 1000
    hamiltonian = [scale * detuning * qutip.sigmaz(), [scale * drive * qutip.sigmax(), envelope]]
    initial = qutip.basis(2, 0)
    projectors = [qutip.basis(2, 1).proj(), qutip.qeye(2)]
    times = np.linspace(0., width, 101)

    def evolve(steps):
        try:
            result = qutip.sesolve(hamiltonian, initial, times, e_ops=projectors,
                                   options={"method": "vern9", "normalize_output": False,
                                            "atol": 1e-11, "rtol": 1e-10, "max_step": width / steps})
        except (IntegratorException, RuntimeError, ArithmeticError) as exc:
            raise ValueError("脉冲演化积分失败，请检查驱动强度和失谐") from exc
        p, norm = result.expect
        err = float(np.max(np.abs(norm - 1)))
        if not (err <= _PULSE_TOL and p.min() >= -_PULSE_TOL and p.max() <= 1 + _PULSE_TOL):
            raise ValueError("脉冲态归一化或概率范围校验未通过")
        return p, err

    base, norm1 = evolve(100)
    refined, norm2 = evolve(200)
    step_error = float(np.max(np.abs(refined - base)))
    if step_error > _PULSE_TOL:
        raise ValueError("减半步长后概率变化过大，暂不输出脉冲预测")
    analytic_error = None
    if detuning == 0:
        # On resonance all Hamiltonians commute; compare at every time,
        # including the pulse endpoints, using the exact integrated envelope.
        expected = [math.sin(scale * drive * width * _area(t / width))**2 for t in times]
        analytic_error = float(np.max(np.abs(refined - expected)))
        if analytic_error > _PULSE_TOL:
            raise ValueError("共振脉冲面积与时域演化不一致")
    p1 = np.clip(refined, 0., 1.)
    return {
        "pulse_ns": width, "p1": float(p1[-1]), "area_ns": _area(1.) * width,
        "trace": np.column_stack((times, p1)).tolist(),
        "max_norm_error": max(norm1, norm2), "max_step_delta": step_error,
        "max_analytic_error": analytic_error,
    }


def compare_pulse(before_ns: float, after_ns: float, drive_mhz: float = 30.,
                  detuning_mhz: float = 0.) -> dict:
    """Predict ideal final populations for two Rabi XY envelope durations."""
    from .rabi_model import _number

    start = _number("原脉宽 ns", before_ns, 1, 42)
    end = _number("新脉宽 ns", after_ns, 1, 42)
    drive = _number("峰值驱动 MHz", drive_mhz, 1e-9, 1000.)
    detuning = _number("失谐 MHz", detuning_mhz, -1000., 1000.)
    before, after = _pulse(start, drive, detuning), _pulse(end, drive, detuning)
    report = {
        "kind": "pulse", "evidence_kind": "calculation", "status": "predicted",
        "summary": "在相同峰值驱动和失谐假设下，比较两种脉宽结束时的理想激发态概率。",
        "warnings": [
            "驱动强度和失谐为假设值，未从图中载波、幅度或实测标定推断。",
            "只使用归一化高斯包络，忽略图示载波。旋波近似下从基态开始，未计弛豫、退相干、泄漏或读出误差。",
            "曲线横轴为单次脉冲内的演化时间。末态概率不等于门保真度，不能据此标定实际 π 脉冲。",
        ],
        "drive_mhz": drive, "detuning_mhz": detuning, "before": before, "after": after,
        "delta": {"pulse_ns": end-start, "p1": after["p1"]-before["p1"]},
        "solver": {
            "name": "qutip.sesolve", "version": version("qutip"), "method": "vern9",
            "hamiltonian_rad_ns": "pi/1000 * (drive_mhz * g(t/T) * sigma_x + detuning_mhz * sigma_z)",
            "detuning": "carrier - f01 (MHz)", "peak": "drive_mhz = Omega_peak / (2*pi) (MHz)",
            "envelope": "(exp(-18*(u-0.5)^2)-exp(-4.5))/(1-exp(-4.5)), u=t/T, 0<=u<=1",
            "normalized_area": _area(1.), "max_step_divisors": [100, 200],
            "atol": 1e-11, "rtol": 1e-10, "check_tolerance": _PULSE_TOL,
            "analytic_check": "resonant pulse area" if not detuning else None,
        },
    }
    return {**report, "sha256": device_solver.digest(report)}
