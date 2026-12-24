"""Read-only SQ-01 comparison of a frozen Q1 prediction and an independent, reviewed fit."""

from __future__ import annotations

import csv
import math

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from . import device_chain as chain, device_solver as solver, models as m
from .device_spectroscopy import COLUMNS, MAX_BYTES
from .measurement_import import demo_label


# Absolute floating-point tolerance in the recorded flux ratio, not a device tolerance.
FLUX_EPS = 1e-9
_HZ = {"Hz": 1, "MHz": 10**6, "GHz": 10**9}


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _fit_values(fit, reasons):
    if fit.status != "verified":
        reasons.append("须先核验所选拟合结果")
    values = fit.parameters if isinstance(fit.parameters, dict) else {}
    units = fit.units if isinstance(fit.units, dict) else {}
    keys = [key for key in ("f01", "f01_ghz") if key in values]
    if len(keys) != 1:
        reasons.append("拟合须明确且只提供一个 f01 或 f01_ghz")
        return None, None, None, None
    key = keys[0]
    value, unit = values[key], units.get(key)
    if not _finite(value) or value <= 0 or not _finite(value * 1e9):
        reasons.append("拟合 f01 必须为正的有限数值")
        value = None
    if not isinstance(unit, str) or unit not in _HZ or (key == "f01_ghz" and unit != "GHz"):
        reasons.append("拟合 f01 需明确 Hz、MHz 或 GHz 单位，f01_ghz 仅接受 GHz")
        unit = None
    return key, value, unit, value * _HZ[unit] if value and unit else None


def _sweep_span(lines, out):
    """Only the standard two-column format makes an unambiguous frequency claim."""
    rows = csv.reader((line for line in lines if line.strip() and not line.lstrip().startswith("#")), strict=True)
    try:
        if next(rows, None) != COLUMNS:
            return None
    except csv.Error:
        return None  # Opaque instrument format.
    lo, hi, count = math.inf, -math.inf, 0
    try:
        for f, amplitude in rows:
            freq = float(f)
            if not (math.isfinite(freq) and freq > 0 and math.isfinite(float(amplitude))):
                raise ValueError
            lo, hi, count = min(lo, freq), max(hi, freq), count + 1
    except (ValueError, csv.Error):
        return "频谱原件的频率或幅值列无效"
    if not count:
        return "频谱原件缺少数据"
    out.update(sweep_min_ghz=lo, sweep_max_ghz=hi, sweep_points=count)
    if out["fit_unit"] and out["fit_value"]:
        ghz = out["fit_value"] * _HZ[out["fit_unit"]] / 1e9
        if ghz < math.nextafter(lo, -math.inf) or ghz > math.nextafter(hi, math.inf):
            return "拟合 f01 位于原件扫频范围之外，请核对数值和单位"
    return None


def _read_source(store, measurement, sample, out=None):
    """Honor declared raw conditions even if a linked measurement was edited afterwards."""
    path = chain._verified_file(store, measurement.raw_artifact_sha)
    if not path:
        return "测次原件缺失或 SHA-256 不符"
    if demo_label((measurement.notes or "") + " " + measurement.filename):
        return "合成测次不能参与实测对照"
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        return "测次原件不可读"
    if not data:
        return "测次原件为空"
    # The intake route limits its format to MAX_BYTES. For larger legacy instrument
    # files inspect only the header and never treat a partial scan as complete.
    standard_size = len(data) <= MAX_BYTES
    lines = (data if standard_size else data[:65536]).decode("utf-8-sig", errors="ignore").splitlines()
    expected = {"object_id": measurement.object_id, "kind": measurement.kind,
                "sample_serial": sample.serial_number, "serial_number": sample.serial_number}
    for line in lines:
        if not line.lstrip().startswith("#"):
            continue
        key, _, value = line.lstrip()[1:].partition("=")
        key, value = key.strip().lower(), value.strip()
        if ((key == "synthetic" and value.lower() not in ("false", "0", "no"))
                or (key == "notes" and demo_label(value))):
            return "原件标记为合成测次"
        if key in expected and value != expected[key]:
            return "测次原件中的对象、类型或样品编号与登记不符"
        if out is None:
            continue
        if key == "reference_plane" and value != out[key]:
            return "原件中的参考面与登记工况不符"
        if key in ("flux_phi0", "temperature_k", "power_dbm"):
            current = out["measured_flux_phi0" if key == "flux_phi0" else key]
            try:
                actual = float(value)
            except ValueError:
                return f"原件中的 {key} 工况无效"
            eps = FLUX_EPS if key == "flux_phi0" else 1e-12
            if current is None or not math.isclose(actual, current, rel_tol=0, abs_tol=eps):
                return f"原件中的 {key} 与登记工况不符"
    if out is not None and standard_size:
        return _sweep_span(lines, out)
    return None


def _check_snapshot(session, store, run, sample, measurement, fit, out):
    reasons = out["reasons"]
    if run.kind != chain.KIND or run.object_id != "OBJ-Q1" or run.status != "completed":
        reasons.append("应选择已完成的 Q1 器件能谱仿真")
        return
    snapshots = session.scalars(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == run.id)).all()
    if (len(snapshots) != 1 or snapshots[0].sha256 != run.input_sha256
            or not isinstance(snapshots[0].items, list) or len(snapshots[0].items) != 1):
        reasons.append("仿真输入快照缺失、存在多份或摘要不符")
        return
    snap = snapshots[0].items[0]
    if not isinstance(snap, dict) or snap.get("project_id") != chain.PROJECT or solver.digest(snap) != run.input_sha256:
        reasons.append("仿真输入快照项目或摘要不符")
        return
    out["model_version"] = snap["model_version"]
    if (run.solver != snap["solver"] or run.solver_version != snap["solver_version"]
            or run.units != {k: solver.UNITS[k] for k in snap["inputs"]}):
        reasons.append("求解器版本或输入单位与快照不一致")
    if "OBJ-Q1" not in {obj["id"] for obj in snap["objects"]}:
        reasons.append("仿真快照中缺少 Q1 器件")
    ctx = chain.context(session, store, chain.PROJECT)
    reasons.extend(chain._outdated(ctx, snap, run.input_sha256))
    out["simulation_flux_phi0"] = snap["inputs"]["flux_phi0"]
    params = snap["parameters"]
    sources = [p for p in params if p["source_kind"] == "measurement"]
    if sources:
        same = all(p["sample_id"] == sample.id for p in sources)
        out["sample_link"] = "same_sample" if same else "mismatch"
        if not same:
            reasons.append("仿真输入测次与对照测次属于不同样品")
        elif any(p["source_id"] == measurement.id for p in sources):
            reasons.append("对照测次已经用于仿真输入，需独立测次")
        else:
            for p in sources:
                source = session.get(m.MeasurementRun, p["source_id"])
                if not source or _read_source(store, source, sample):
                    reasons.append("仿真引用的测次原件失效、含合成标记或样品不符")
                    break
    else:
        out["warnings"].append("仿真未绑定实测样品，仅可对照条件预测。")
    hashes = {sha for sha in (measurement.raw_artifact_sha, fit.artifact_sha) if sha}
    if any(p.get("sha256") in hashes for p in params):
        reasons.append("对照原件与仿真输入原件重复，需独立测次")
    if any(p["status"] != "confirmed" or p["dictionary_status"] != "confirmed" for p in params):
        out["warnings"].append("仿真参数或字典仍待复核。")
    if any(p["source_kind"] == "assumption" for p in params):
        out["warnings"].append("仿真使用了手填设计假设。")
    flux = out["measured_flux_phi0"]
    if flux is not None and not math.isclose(flux, out["simulation_flux_phi0"], rel_tol=0, abs_tol=FLUX_EPS):
        reasons.append("磁通工作点不同，须在同一磁通下重新仿真")
    if reasons:
        return
    result = solver.replay({"snapshot": snap, "input_sha256": run.input_sha256,
                            "inputs": run.parameters, "result": run.result})
    if result["solver_version"] != run.solver_version or result["solver"] != run.solver:
        reasons.append("当前求解器版本与记录不一致")
        return
    predicted = run.result["f01_ghz"]
    outputs = session.scalars(select(m.RunOutput).where(
        m.RunOutput.run_id == run.id, m.RunOutput.name == "f01_GHz")).all()
    if (len(outputs) != 1 or outputs[0].unit != "GHz" or outputs[0].value != predicted
            or not _finite(predicted) or predicted <= 0):
        reasons.append("仿真 f01 标量输出缺失或与仿真结果不一致")
        return
    out["replay_verified"] = True
    return predicted


def compare(session, store, project_id, run_id, measurement_id, fit_id):
    """No writes or calibration decisions. Missing or unrelated identifiers do not disclose other records."""
    run = session.get(m.SimulationRun, run_id)
    measurement = session.get(m.MeasurementRun, measurement_id)
    fit = session.get(m.FitResult, fit_id)
    sample = session.get(m.Sample, measurement.sample_id) if measurement else None
    if (project_id != chain.PROJECT or not run or run.project_id != project_id or not sample
            or sample.project_id != project_id or not fit or fit.measurement_id != measurement_id):
        raise ValueError("请指定同项目的仿真、测次及其拟合记录")
    reasons = []
    if measurement.object_id != "OBJ-Q1" or measurement.kind != "spectroscopy":
        reasons.append("仅支持 SQ-01 的 Q1 光谱测次")
    if measurement.status == "rejected" or sample.status != "active" or sample.object_id != "OBJ-CHIP":
        reasons.append("测次已拒绝或样品不是有效的 SQ-01 芯片")
    if measurement.simulation_run_id != run.id:
        reasons.append("测次必须明确关联所选仿真")
    if fit.artifact_sha and not chain._verified_file(store, fit.artifact_sha):
        reasons.append("拟合附件缺失或 SHA-256 不符")
    key, value, unit, hz = _fit_values(fit, reasons)
    conditions = session.scalars(select(m.MeasurementCondition).where(
        m.MeasurementCondition.measurement_id == measurement.id, m.MeasurementCondition.name == "flux_phi0"
    )).all()
    flux = None
    if (len(conditions) != 1 or conditions[0].unit not in ("Phi0", "phi0", "Φ0", "Φ₀")
            or not _finite(conditions[0].value)):
        reasons.append("需要唯一、有效且单位为 Φ₀ 的结构化 flux_phi0 工况")
    else:
        flux = conditions[0].value
    temp, power = measurement.temperature_k, measurement.power_dbm
    if not _finite(temp) or temp <= 0 or not _finite(power) or not measurement.reference_plane.strip():
        reasons.append("请核对测次温度、功率和参考面")
    out = {
        "project_id": project_id, "object_id": "OBJ-Q1", "run_id": run_id, "measurement_id": measurement_id,
        "fit_id": fit_id, "status": "blocked", "reasons": reasons, "sample_id": sample.id,
        "sample_serial": sample.serial_number, "sample_link": "prediction_only",
        "input_sha256": run.input_sha256, "raw_sha256": measurement.raw_artifact_sha,
        "fit_artifact_sha256": fit.artifact_sha, "fit_status": fit.status, "fit_model": fit.model_kind,
        "fit_parameter": key, "fit_value": value, "fit_unit": unit, "model_version": None,
        "measurement_status": measurement.status, "measured_at": measurement.measured_at,
        "temperature_k": temp if _finite(temp) else None, "power_dbm": power if _finite(power) else None,
        "reference_plane": measurement.reference_plane, "measured_flux_phi0": flux,
        "simulation_flux_phi0": None, "flux_tolerance_phi0": FLUX_EPS,
        "sweep_min_ghz": None, "sweep_max_ghz": None, "sweep_points": None,
        "predicted_ghz": None, "measured_ghz": None, "delta_mhz": None, "delta_hz": None,
        "replay_verified": False, "warnings": [
            "残差按实测拟合值减仿真预测值计算，仅供探索。温度、功率和参考面未进入求解，不能用于标定或验收。"
        ],
    }
    source_problem = _read_source(store, measurement, sample, out)
    if source_problem:
        reasons.append(source_problem)
    try:
        predicted = _check_snapshot(session, store, run, sample, measurement, fit, out)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RuntimeError, ArithmeticError, ImportError):
        reasons.append("仿真快照或结果无法复算，请核对记录和求解器版本")
    else:
        if not reasons:
            delta = hz - predicted * 1e9
            out.update(status="exploratory", predicted_ghz=predicted, measured_ghz=hz / 1e9,
                       delta_hz=delta, delta_mhz=delta / 1e6)
    return jsonable_encoder(out)
