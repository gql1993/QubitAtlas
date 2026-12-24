"""Read engineering evidence from live revisions and freeze the inputs of a device run."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from . import device_layout, device_parameters, device_solver as solver, device_trace, models as m
from .drawing_sheets import drawing_sheets
from .device_concept import concept
from .measurement_import import demo_measurement
from .preview import pdf_page_count

PROJECT = "PRJ-SQ01"
OBJECTS = ("OBJ-CHIP", "OBJ-Q1", "OBJ-SQUID", "OBJ-JJA", "OBJ-JJB", "OBJ-R1")
KIND = "device_chain"


def _names(entries):
    return [str(v.get("name", "")) if isinstance(v, dict) else str(v) for v in entries or []]


def _objects(session):
    objects = {o.id: {
        "id": o.id, "name": o.name, "revision_id": o.current_revision_id, "parent_id": o.parent_id,
        "contracts": [], "requirements": [],
    } for o in session.scalars(select(m.Object).where(
        m.Object.project_id == PROJECT, m.Object.id.in_(OBJECTS), m.Object.lifecycle_status != "deprecated"
    ))}
    for contract, rev in session.execute(
        select(m.ModelContract, m.ModelContractRevision)
        .join(m.ModelContractRevision, m.ModelContract.current_revision_id == m.ModelContractRevision.id)
        .where(
            m.ModelContract.owner_object_id.in_(objects), m.ModelContract.status == "active",
            m.ModelContractRevision.contract_id == m.ModelContract.id,
            m.ModelContractRevision.status == "current",
        ).order_by(m.ModelContract.id)
    ):
        objects[contract.owner_object_id]["contracts"].append({
            "id": contract.id, "name": contract.name, "revision_id": rev.id,
            "inputs": _names(rev.inputs), "outputs": _names(rev.outputs),
            "calibration_status": rev.calibration_status,
        })

    allocations = {}
    for a in session.scalars(select(m.RequirementAllocation).where(
        m.RequirementAllocation.object_id.in_(objects), m.RequirementAllocation.status == "active"
    )):
        allocations.setdefault(a.requirement_revision_id, set()).add(a.object_id)
    seen = set()
    for req, rev in session.execute(
        select(m.Requirement, m.RequirementRevision)
        .join(m.RequirementRevision, m.RequirementRevision.requirement_id == m.Requirement.id)
        .where(m.Requirement.project_id == PROJECT, m.Requirement.status != "retired",
               m.RequirementRevision.status.in_(("current", "candidate")))
        .order_by(m.Requirement.id, m.RequirementRevision.revision_no.desc())
    ):
        if req.id in seen or (req.current_revision_id and req.current_revision_id != rev.id):
            continue
        seen.add(req.id)
        for owner in {req.owner_object_id} | allocations.get(rev.id, set()):
            if owner in objects:
                objects[owner]["requirements"].append({
                    "id": req.id, "title": req.title, "revision_id": rev.id, "status": rev.status,
                    "min": rev.target_min, "max": rev.target_max, "value": rev.target_value,
                    "unit": rev.unit, "condition": rev.condition, "source": req.source_ref,
                    "acceptance": rev.acceptance_rule,
                })
    return [objects[i] for i in OBJECTS if i in objects]


def _verified_file(store, sha):
    try:
        path = store.path_for(sha)
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as src:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    digest.update(chunk)
            if digest.hexdigest() == sha:
                return path
    except (OSError, ValueError):
        pass
    return None


def _sources(session, store):
    drawings, measurements = [], []
    for d, r in session.execute(
        select(m.Drawing, m.DrawingRevision).join(m.DrawingRevision, m.Drawing.id == m.DrawingRevision.drawing_id)
        .where(m.Drawing.project_id == PROJECT, m.Drawing.status != "withdrawn",
               m.DrawingRevision.status.in_(("candidate", "verified")))
        .order_by(m.Drawing.number)
    ):
        if r.id not in (d.current_revision_id, d.candidate_revision_id):
            continue
        path = _verified_file(store, r.artifact_sha)
        if path:
            drawings.append({
                "number": d.number, "title": d.title, "drawing_id": d.id, "revision_id": r.id,
                "filename": r.filename, "sha256": r.artifact_sha, "status": r.status,
                "page_count": pdf_page_count(path) if r.filename.lower().endswith(".pdf") else None,
            })
    for run, sample in session.execute(
        select(m.MeasurementRun, m.Sample).join(m.Sample, m.Sample.id == m.MeasurementRun.sample_id)
        .where(m.Sample.project_id == PROJECT, m.MeasurementRun.object_id.in_(OBJECTS),
               m.MeasurementRun.status != "rejected").order_by(m.MeasurementRun.measured_at.desc())
    ):
        if (sample.status == "active" and sample.object_id == "OBJ-CHIP"
                and (path := _verified_file(store, run.raw_artifact_sha)) and not demo_measurement(run, path)):
            measurements.append({
                "id": run.id, "object_id": run.object_id, "kind": run.kind, "filename": run.filename,
                "status": run.status, "sample_serial": sample.serial_number, "sha256": run.raw_artifact_sha,
                "sample_id": sample.id, "measured_at": run.measured_at, "temperature_k": run.temperature_k,
                "power_dbm": run.power_dbm, "reference_plane": run.reference_plane,
                "simulation_run_id": run.simulation_run_id, "drawing_revision_id": run.drawing_revision_id,
                "fits": [], "conditions": [],
            })
    by_id = {row["id"]: row for row in measurements}
    if by_id:
        for fit in session.scalars(select(m.FitResult).where(
                m.FitResult.measurement_id.in_(by_id)).order_by(m.FitResult.created_at.desc(), m.FitResult.id)):
            by_id[fit.measurement_id]["fits"].append({
                "id": fit.id, "model_kind": fit.model_kind, "status": fit.status,
                "artifact_sha": fit.artifact_sha, "parent_fit_id": fit.parent_fit_id,
            })
        for cond in session.scalars(select(m.MeasurementCondition).where(
                m.MeasurementCondition.measurement_id.in_(by_id)).order_by(m.MeasurementCondition.id)):
            by_id[cond.measurement_id]["conditions"].append({
                "name": cond.name, "value": cond.value, "unit": cond.unit, "source": cond.source,
            })
    return drawings, measurements


def context(session, store, project_id):
    if project_id != PROJECT:
        raise ValueError("当前器件模型仅适用于 PRJ-SQ01")
    sheets = drawing_sheets(session, store, project_id)
    return {
        "project_id": project_id, "objects": _objects(session),
        "sheets": sheets["sheets"], "book": sheets["book"], "warnings": sheets["warnings"],
        "companions": sheets["companions"],
        "parameters": device_parameters.list_parameters(session, store, project_id),
        "bindings": device_layout.bindings(session, store, project_id),
    }


def _values(ctx):
    return {v["id"]: v for p in ctx["parameters"] for v in p["values"]}


def _selected(ctx, keys):
    if set(keys) not in (set(solver.REQUIRED), set(solver.UNITS)):
        raise ValueError("请选齐两结临界电流、总电容和磁通。读出频率与耦合强度须成对选择。")
    values = _values(ctx)
    selected = []
    for key, unit in solver.UNITS.items():
        if key not in keys:
            continue
        item = values.get(keys[key])
        if not item or item["key"] != key or item["unit"] != unit:
            raise ValueError(f"{key} 参数记录不存在、单位或所属器件不符")
        if (item["stale"] or item["status"] not in ("candidate", "confirmed")
                or item["dictionary_status"] in ("conflict", "retired")):
            raise ValueError(f"{item['label']} 不可使用，请核对来源、修订与审批状态")
        selected.append(item)
    samples = {v["sample_id"] for v in selected if v["source_kind"] == "measurement"}
    if len(samples) > 1:
        raise ValueError("所选测次来自不同样品，不能合并为同一器件的输入")
    return selected


def _freeze(ctx, selected, result, inputs):
    relevant = set(OBJECTS)
    pages = {1, 2, 10}
    if "fr_ghz" in inputs:
        pages.update((3, 11))
    elif any(p["source_kind"] == "field" for p in selected):
        pages.add(3)
    else:
        relevant.remove("OBJ-R1")
    for p in selected:
        if p["source_kind"] == "drawing" and ctx["book"] and p["source_id"] == ctx["book"]["revision_id"]:
            pages.add(p["page"])
    # Reference sheets describe the model. Only the explicitly selected values
    # are numerical inputs. Never interpret a drawing's axis or a target as one.
    return jsonable_encoder({
        "project_id": ctx["project_id"], "model_version": solver.MODEL,
        "solver": result["solver"], "solver_version": result["solver_version"],
        "objects": [
            {k: o[k] for k in ("id", "revision_id", "name", "contracts", "requirements")}
            for o in ctx["objects"] if o["id"] in relevant
        ],
        "inputs": inputs, "parameters": selected,
        "layouts": sorted(
            [b for b in ctx["bindings"] if not b["stale"] and b["object_id"] in relevant],
            key=lambda item: item["object_id"],
        ),
        "book": ctx["book"],
        "sheets": [s for s in ctx["sheets"] if s["page"] in pages],
    })


def _outdated(ctx, snap, sha):
    if not snap or solver.digest(snap) != sha:
        return ["运行快照缺失或摘要不符"]
    reasons = []
    objects = {o["id"]: o for o in ctx["objects"]}
    for old in snap["objects"]:
        current = objects.get(old["id"])
        if not current or current["revision_id"] != old["revision_id"]:
            reasons.append(f"{old['name']} 对象修订变更")
            continue
        if current["contracts"] != old["contracts"]:
            reasons.append(f"{old['name']} 模型契约变更")
        if current["requirements"] != old.get("requirements", []):
            reasons.append(f"{old['name']} 设计要求或适用条件变更")
    current_values = _values(ctx)
    for old in snap["parameters"]:
        v = current_values.get(old["id"])
        if not v or v["stale"] or v != old:
            reasons.append(f"{old['label']} 的来源或状态已变化")
    active = {b["edge_id"]: b for b in ctx["bindings"] if not b["stale"]}
    for old in snap["layouts"]:
        b = active.get(old["edge_id"])
        if not b or any(b[key] != old[key] for key in ("sha256", "revision_id", "status", "cell", "layer", "datatype")):
            reasons.append(f"{old['object_id']} 的版图关联已变化")
    previously_unbound = {o["id"] for o in snap["objects"]} - {b["object_id"] for b in snap["layouts"]}
    for b in active.values():
        if b["object_id"] in previously_unbound:
            reasons.append(f"{b['object_id']} 新增版图关联")
    if snap["book"] != ctx["book"]:
        reasons.append("测量原理图修订或状态已变化")
    elif snap["book"]:
        pages = {s["page"]: jsonable_encoder(s) for s in ctx["sheets"]}
        for sheet in snap["sheets"]:
            if pages.get(sheet["page"]) != sheet:
                reasons.append(f"原理图第 {sheet['page']} 页的 CAD 原件或图页关联已变化")
    if snap["model_version"] != solver.MODEL:
        reasons.append("计算模型版本已变化")
    return reasons


def history(session, ctx, run_id=None):
    statement = (
        select(m.SimulationRun, m.RunInputSnapshot)
        .outerjoin(m.RunInputSnapshot, m.RunInputSnapshot.run_id == m.SimulationRun.id)
        .where(m.SimulationRun.project_id == ctx["project_id"], m.SimulationRun.kind == KIND)
        .order_by(m.SimulationRun.created_at.desc())
    )
    if run_id:
        statement = statement.where(m.SimulationRun.id == run_id)
    records = []
    for run, snapshot in session.execute(statement):
        material = snapshot.items[0] if snapshot and snapshot.items else None
        reasons = _outdated(ctx, material, run.input_sha256)
        intact = bool(material and snapshot.sha256 == run.input_sha256
                      and solver.digest(material) == run.input_sha256)
        if not intact and not reasons:
            reasons.append("快照登记摘要与运行记录不一致")
        if run.status != "completed" or run.object_id != "OBJ-Q1":
            reasons.append("仿真未完成或归属对象不符")
        item = {
            "id": run.id, "created_at": run.created_at, "input_sha256": run.input_sha256,
            "object_ids": [o["id"] for o in material["objects"]] if intact else ["OBJ-Q1"],
            "value_ids": [p["id"] for p in material["parameters"]] if intact else [],
            "model_version": material["model_version"] if intact else None,
            "owner_id": run.object_id, "status": run.status,
            "inputs": run.parameters, "result": run.result, "calibration_status": run.calibration_status,
            "stale": bool(reasons), "stale_reasons": reasons,
        }
        if run_id:
            item["snapshot"] = material
        records.append(item)
    return records


def overview(session, store, project_id):
    ctx = context(session, store, project_id)
    ctx["concept"] = concept(store, ctx)
    ctx["layouts"] = device_layout.list_layouts(session, store, project_id, ctx["warnings"])
    ctx["drawings"], ctx["measurements"] = _sources(session, store)
    ctx["runs"] = history(session, ctx)
    ctx["trace"] = {o["id"]: device_trace.summarize(ctx, o["id"]) for o in ctx["objects"]}
    return ctx


def _link_inputs(session, run, snap, actor_id):
    # The same references are discoverable from both provenance and change impact.
    sources = set()
    for o in snap["objects"]:
        sources.add(("object", o["id"], o["revision_id"], None, "geometry"))
        for c in o["contracts"]:
            sources.add(("model_contract", c["id"], c["revision_id"], None, "EJ_eff,f01"))
        for req in o["requirements"]:
            sources.add(("requirement", req["id"], req["revision_id"], None, "*"))
    for b in snap["layouts"]:
        sources.add(("design_delivery", b["delivery_id"], b["revision_id"], b["sha256"], "geometry"))
    if snap["book"]:
        b = snap["book"]
        sources.add(("drawing", b["drawing_id"], b["revision_id"], b["sha256"], "*"))
    for sheet in snap["sheets"]:
        for d in sheet["related"]:
            sources.add(("drawing", d["drawing_id"], d["revision_id"], d["sha256"], "*"))
    for v in snap["parameters"]:
        sources.add(("parameter", v["parameter_id"], v["id"], None, "*,f01"))
        sources.add(("parameter_value", v["id"], None, v["sha256"], "*,f01"))
        if v["source_kind"] == "drawing":
            rev = session.get(m.DrawingRevision, v["source_id"])
            sources.add(("drawing", rev.drawing_id, rev.id, v["sha256"], "*"))
        if v["source_kind"] == "measurement":
            sources.add(("measurement_run", v["source_id"], None, v["sha256"], "*,f01"))
    for kind, entity, rev, sha, scope in sources:
        session.add(m.ProvenanceEdge(
            id="PROV-" + uuid4().hex, input_type=kind, input_id=entity, input_revision=rev,
            output_type="simulation_run", output_id=run.id, artifact_sha=sha,
            relation="evidence_for" if kind in {"drawing", "design_delivery", "requirement"} else "produced_from",
        ))
        session.add(m.DependencyEdge(
            id="DEP-" + uuid4().hex, project_id=PROJECT,
            source_type=kind, source_id=entity, source_revision=rev,
            target_type="simulation_run", target_id=run.id,
            edge_type="simulation_dependency", field_scope=scope, created_by=actor_id,
        ))


def _persist(session, snap, result, fingerprint, actor_id):
    contract_rev = next((c["revision_id"] for obj in snap["objects"] if obj["id"] == "OBJ-Q1"
                         for c in obj["contracts"] if c["id"] == "MC-Q1-F01"), None)
    run = m.SimulationRun(
        id="SIM-" + uuid4().hex[:16], project_id=PROJECT, object_id="OBJ-Q1",
        kind=KIND, parameters=snap["inputs"], contract_revision_id=contract_rev,
        units={key: solver.UNITS[key] for key in snap["inputs"]},
        solver=result["solver"], solver_version=result["solver_version"], input_sha256=fingerprint,
        result=result, status="completed", calibration_status="uncalibrated",
        completed_at=datetime.now(timezone.utc),
    )
    session.add(run)
    session.flush()
    session.add(m.RunInputSnapshot(
        id="SNAP-" + uuid4().hex, run_id=run.id, items=[snap], sha256=fingerprint,
    ))
    outputs = [
        ("f01_GHz", result["f01_ghz"], "GHz"),
        ("f12_GHz", result["f12_ghz"], "GHz"),
        ("anharmonicity_MHz", result["anharmonicity_mhz"], "MHz"),
        ("EJ_eff_GHz", result["ej_eff_ghz"], "GHz"),
        ("EC_GHz", result["ec_ghz"], "GHz"),
    ]
    if result["readout"] and result["readout"]["chi_mhz"] is not None:
        outputs.append(("chi_MHz", result["readout"]["chi_mhz"], "MHz"))
    for key, value, unit in outputs:
        session.add(m.RunOutput(
            id="OUT-" + uuid4().hex, run_id=run.id, output_type="scalar", name=key,
            value=value, unit=unit,
        ))
    _link_inputs(session, run, snap, actor_id)
    session.flush()
    return run.id


def simulate(session, store, project_id, mode, value_ids, actor_id):
    if project_id != PROJECT:
        raise ValueError("仅支持 SQ-01")
    if mode == "demo":
        if value_ids:
            raise ValueError("示例试算不能混入工程参数")
        inputs = solver.EXAMPLE
        result = solver.solve(inputs)
        return {
            "id": None, "mode": mode, "inputs": inputs, "result": result,
            "input_sha256": solver.digest({"model": solver.MODEL, "example": inputs}),
            "warnings": ["示例参数仅用于演示计算，未使用实测值或真实版图，不写入工程库。", *result["warnings"]],
        }
    ctx = context(session, store, project_id)
    selected = _selected(ctx, value_ids)
    inputs = {v["key"]: v["value"] for v in selected}
    result = solver.solve(inputs)
    snap = _freeze(ctx, selected, result, inputs)
    warnings = result["warnings"]
    warnings.append("仅为所选参数下的预测，尚未经测次标定。版图位置用于追溯，几何尺寸不能直接给出电学参数。")
    for obj in snap["objects"]:
        for req in obj["requirements"]:
            if req["id"] != "REQ-SQ01-F01" or not isinstance(req["condition"], dict):
                continue
            flux = req["condition"].get("flux_phi0")
            if flux is not None and flux != inputs["flux_phi0"]:
                warnings.append(f"当前输入磁通 {inputs['flux_phi0']} Φ₀ 与频率指标指定的 {flux} Φ₀ 不同，请核对工作点。")
            if "temperature_k" in req["condition"]:
                warnings.append(f"频率指标指定温度为 {req['condition']['temperature_k']} K。本模型未验证温度条件。")
    if any(v["source_kind"] == "assumption" for v in selected):
        warnings.append("输入中含手工假设，请核对独立依据。")
    for v in selected:
        if v["source_kind"] == "field":
            warnings.append("总岛电容来自准静电场提取，依赖叠层与端接假设，尚未按实测标定。")
            warnings.extend(v["field_blockers"])
    if any(v["status"] == "candidate" or v["dictionary_status"] != "confirmed" for v in selected):
        warnings.append("参数值或字典定义仍待复核。")
    if not snap["layouts"]:
        warnings.append("尚无有效的版图区域关联。")
    elif any(b["status"] == "candidate" for b in snap["layouts"]):
        warnings.append("包含尚未核验的版图交付。")
    if not snap["book"]:
        warnings.append("未匹配到原理图原件，请检查图纸修订。")
    if ((snap["book"] and snap["book"]["status"] == "candidate")
            or any(v["source_kind"] == "drawing" and v["source_status"] == "candidate" for v in selected)):
        warnings.append("引用了待核验图纸，请按原件与页码核对。")
    fingerprint = solver.digest(snap)
    run_id = _persist(session, snap, result, fingerprint, actor_id) if mode == "save" else None
    return {
        "id": run_id, "mode": mode, "input_sha256": fingerprint, "inputs": inputs,
        "result": result, "warnings": warnings, "snapshot": snap,
    }
