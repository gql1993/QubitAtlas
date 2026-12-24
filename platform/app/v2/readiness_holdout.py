"""Read-only T26 preflight. Approved criteria are never inferred from a holdout."""
from __future__ import annotations

from datetime import datetime, timezone
import math

from . import device_chain, device_compare as compare, device_solver, device_spectroscopy, models as m
from .measurement_import import _parse_timestamp


def utc(t):
    if t is None:
        return None
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def fit_data(session, store, raw, fit, flux):
    reasons = []
    key, value, unit, hz = compare._fit_values(fit, reasons)
    unc = fit.uncertainty.get(key) if isinstance(fit.uncertainty, dict) else None
    if (not compare._finite(unc) or unc <= 0 or not unit or
            not compare._finite(unc * (compare._HZ[unit] / 1e6))):
        reasons.append("缺正值的同单位 f01 拟合不确定度")
        uncertainty = None
    else:
        uncertainty = unc * (compare._HZ[unit] / 1e6)
    sample = session.get(m.Sample, raw["sample_id"])
    measurement = session.get(m.MeasurementRun, raw["id"])
    point = {k: raw[k] for k in ("sample_id", "temperature_k", "power_dbm", "reference_plane")}
    point["flux_phi0"] = flux
    if (not all(compare._finite(point[k]) for k in ("temperature_k", "power_dbm", "flux_phi0"))
            or not point["reference_plane"].strip() or point["temperature_k"] <= 0):
        reasons.append("缺有效工作点")
    out = {**point, "fit_unit":unit, "fit_value":value, "measured_flux_phi0":flux}
    issue = compare._read_source(store, measurement, sample, out)
    if issue:
        reasons.append(issue)
    if not out.get("sweep_points"):
        reasons.append("缺可核对扫频区间的原始频谱")
    # A changed filename, an edited registration date or a copied header does
    # not turn a second registration of the same sweep into independent data.
    path = device_chain._verified_file(store, raw["sha256"])
    spectrum_sha = None
    if path and out.get("sweep_points"):
        try:
            parsed = device_spectroscopy.parse_sweep(path.read_bytes(), raw["filename"])
            if (_parse_timestamp(parsed.metadata["measured_at"]) != utc(raw["measured_at"])
                    or parsed.metadata.get("sample_serial") != sample.serial_number):
                reasons.append("原件采集时间或样品编号与登记不符")
            data = sorted((p["frequency_ghz"], p["amplitude"]) for p in parsed.rows)
            spectrum_sha = device_solver.digest({"rows": data})
        except (ValueError, OSError, OverflowError, KeyError):
            reasons.append("须有带完整工况及采集时间的标准频谱 CSV")
    if utc(raw["measured_at"]) > datetime.now(timezone.utc):
        reasons.append("采集时间在未来")
    return {"measurement_id":raw["id"], "fit_id":fit.id, "raw_sha256":raw["sha256"],
            "point":point, "measured_at":utc(raw["measured_at"]), "sweep_sha256":spectrum_sha,
            "fit_mhz":hz / 1e6 if hz else None, "fit_uncertainty_mhz":uncertainty, "issues":reasons}


def freeze(record, reference, observed):
    cond = record.condition if isinstance(record.condition, dict) else {}
    issues = list(observed["issues"])
    for key, value in observed["point"].items():
        if (not isinstance(value, str) and not compare._finite(cond.get(key))) or cond.get(key) != value:
            issues.append(f"批准条件未冻结相同的 {key}")
    for key in ("f01_tolerance_mhz", "model_uncertainty_mhz", "coverage_factor"):
        value = cond.get(key)
        if not compare._finite(value) or value <= 0:
            issues.append(f"批准条件缺正值的 {key}")
    if cond.get("uncertainty_rule") != "linear_bound_v1":
        issues.append("缺预先批准的线性误差上界规则 linear_bound_v1")
    if cond.get("raw_sha256") != observed["raw_sha256"]:
        issues.append("未冻结标定原件摘要")
    if not record.approved_at or not (
            observed["measured_at"] <= utc(reference.created_at) <= utc(record.approved_at)
            <= datetime.now(timezone.utc)):
        issues.append("标定测次、拟合与批准时序不符")
    return {"record_id":record.id, "approved_by":record.approved_by, "approved_at":utc(record.approved_at),
            "source":observed, "parameter_id":record.parameter_id, "new_value":record.new_value,
            "unit":record.unit, "issues":issues}


def evaluate(session, store, record, frozen, candidate, run, inputs, problems):
    """Return an error bound for review, never an approval or parameter update."""
    source = frozen["source"]
    problems.extend(frozen["issues"])
    problems.extend(candidate["issues"])
    if source["sweep_sha256"] and source["sweep_sha256"] == candidate["sweep_sha256"]:
        problems.append("标定和留出频谱数据行重复")
    chosen = [v for v in inputs if v["parameter_id"] == record.parameter_id]
    if (len(chosen) != 1 or chosen[0]["key"] not in device_solver.REQUIRED
            or chosen[0]["value"] != record.new_value or chosen[0]["unit"] != record.unit
            or chosen[0].get("source_kind") != "measurement"
            or chosen[0].get("source_id") != source["measurement_id"]
            or chosen[0].get("sha256") != source["raw_sha256"]):
        problems.append("仿真输入未引用本次标定的参数、值、单位及测次原件")
    db_run = session.get(m.SimulationRun, run["id"]) if run else None
    if not (db_run and db_run.completed_at and record.approved_at and
            utc(record.approved_at) <= utc(db_run.completed_at) < candidate["measured_at"]):
        problems.append("须先批准标定并完成仿真，再采集留出测次")
    result = {**candidate, "run_id":run["id"] if run else None, "issues":problems, "evaluation":"blocked"}
    if problems:
        return result
    result["parameter_value_id"] = chosen[0]["id"]
    replay = compare.compare(session, store, device_chain.PROJECT, run["id"],
                             candidate["measurement_id"], candidate["fit_id"])
    result["comparison"] = replay
    if replay["status"] != "exploratory" or not replay["replay_verified"]:
        problems.extend(replay["reasons"] or ["未能复算冻结仿真"])
        return result
    policy = record.condition
    bound = (abs(replay["delta_mhz"]) + policy["coverage_factor"] *
             (source["fit_uncertainty_mhz"] + candidate["fit_uncertainty_mhz"] +
              policy["model_uncertainty_mhz"]))
    if not math.isfinite(bound):
        problems.append("误差上界非有限数")
        return result
    result.update(bound_mhz=bound, limit_mhz=policy["f01_tolerance_mhz"],
                  evaluation="within_bound" if bound <= policy["f01_tolerance_mhz"] else "outside_bound")
    return result
