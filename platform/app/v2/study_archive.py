"""SQ-01 extraction / design reports. Only a fresh server result can be archived.

A study is a SimulationRun, not a published drawing or a measurement. The
artifact is immutable, even when the design revision or adopted value changes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import select, update

from . import design_study, device_layout, device_solver, field_study, field_solver, models as m
from .device_concept import read_download

PROJECT = "PRJ-SQ01"
FIELD, DESIGN = "sq01_field_v1", "sq01_design_v1"
KIND = {"field": FIELD, "design": DESIGN}
CAP = "capacitance_ff"


def _bytes(doc):
    return json.dumps(doc, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _objects(session):
    ids = ("OBJ-CHIP", "OBJ-Q1", "OBJ-R1", "OBJ-SQUID", "OBJ-JJA", "OBJ-JJB")
    result = dict(session.execute(select(m.Object.id, m.Object.current_revision_id).where(
        m.Object.id.in_(ids), m.Object.project_id == PROJECT, m.Object.lifecycle_status != "deprecated"
    )).all())
    if not all(result.get(i) for i in ids):
        raise ValueError("芯片、Q1、R1、SQUID 或结元件缺少可用修订")
    return result


def _link(session, actor, source, target, scope, revision=None, artifact=None, edge_id=None):
    session.add(m.ProvenanceEdge(
        id="PROV-"+uuid4().hex, input_type=source[0], input_id=source[1], input_revision=revision,
        output_type=target[0], output_id=target[1], artifact_sha=artifact, relation="derived_from",
    ))
    session.add(m.DependencyEdge(
        id=edge_id or "DEP-"+uuid4().hex, project_id=PROJECT,
        source_type=source[0], source_id=source[1], source_revision=revision,
        target_type=target[0], target_id=target[1], field_scope=scope, created_by=actor,
        edge_type="simulation_dependency",
    ))


def _run(session, identifier, kind=None):
    run = session.get(m.SimulationRun, identifier)
    if (not run or run.project_id != PROJECT or run.kind not in KIND.values()
            or kind and run.kind != kind or run.object_id != "OBJ-Q1" or run.status != "completed"):
        raise ValueError("找不到本项目的已完成研究")
    return run


def _snapshot(session, run):
    snap = session.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == run.id))
    if (not snap or len(snap.items) != 1 or snap.sha256 != run.input_sha256
            or device_solver.digest(snap.items[0]) != snap.sha256):
        raise ValueError("研究快照摘要不一致")
    return snap.items[0]


def _artifact(session, store, run, snap):
    key = snap["artifact_sha256"]
    output = session.scalar(select(m.RunOutput).where(m.RunOutput.run_id == run.id,
                             m.RunOutput.name == "report", m.RunOutput.artifact_sha == key))
    if not output or not session.get(m.Artifact, key):
        raise ValueError("研究原件登记缺失")
    try:
        raw = store.path_for(key).read_bytes()
    except OSError as exc:
        raise ValueError("研究原件不可读") from exc
    if sha256(raw).hexdigest() != key:
        raise ValueError("研究原件摘要已变化")
    return raw


def read(session, store, identifier):
    """Historical reads never require the original geometry to still be current."""
    run = _run(session, identifier)
    snap = _snapshot(session, run)
    raw = _artifact(session, store, run, snap)
    report = json.loads(raw)
    expected = report.pop("sha256")
    if expected != snap["report_sha256"] or device_solver.digest(report) != expected:
        raise ValueError("研究报告与运行摘要不符")
    return raw


def _check_geometry(session, store, snap):
    g = snap["geometry"]
    if snap["solver_version"] != field_solver.VERSION:
        raise ValueError("静电求解器已换版")
    if g["source"] == "a01":
        for key, field in (("manifest", "manifest_sha256"), ("gds", "reference_gds_sha256")):
            try:
                current = sha256(read_download(store, key)[2]).hexdigest()
            except (OSError, ValueError) as exc:
                raise ValueError("补绘底稿缺失或已变化") from exc
            if current != g[field]:
                raise ValueError("补绘底稿已换版")
        return
    match = session.execute(device_layout._sources(PROJECT).where(
        m.DeliveryFile.id == g["file_id"], m.DesignDeliveryRevision.id == g["revision_id"],
        m.DesignDelivery.id == g["delivery_id"], m.DesignDelivery.status.notin_(("rejected", "superseded")),
        m.Object.lifecycle_status != "deprecated",
    )).first()
    if (not match or match[0].artifact_sha != g["gds_sha256"] or match[1].status != g["status"]
            or match[1].topcell != g["topcell"]):
        raise ValueError("GDS 交付修订、核验状态或顶层已变化，请重新求解")
    device_layout._read(store, match[0])


def current(session, store, run):
    snap = _snapshot(session, run)
    _artifact(session, store, run, snap)
    if snap["objects"] != _objects(session):
        raise ValueError("芯片、Q1、R1、SQUID 或结元件当前修订已变化")
    if run.kind == FIELD:
        _check_geometry(session, store, snap)
    else:
        if snap.get("field_id"):
            current(session, store, _run(session, snap["field_id"], FIELD))
        if snap.get("records"):
            from .device_parameters import list_parameters
            now = {v["id"]: v for p in list_parameters(session, store, PROJECT) for v in p["values"]}
            if any(now.get(v["id"]) != v for v in snap["records"]):
                raise ValueError("设计输入参数的修订或状态已变化")
        req = snap.get("requirement")
        if req:
            latest = session.get(m.Requirement, req["id"])
            if not latest or latest.current_revision_id != req["revision_id"]:
                raise ValueError("设计指标修订已变化，请重新核对结论")
    return snap


def _limits(doc):
    mesh, energy, geometry = doc["mesh"], doc["energy"], doc["geometry"]
    reasons = []
    if geometry["source"] != "gds":
        reasons.append("A01 只用于条件试算")
    elif geometry["status"] != "verified":
        reasons.append("交付 GDS 尚未核验")
    if not energy["can_transfer"]:
        reasons.append("能谱未收敛或 CΣ 超出 1–1000 fF 设计域")
    if mesh["delta_c_percent"] is None or mesh["delta_mutual_percent"] is None:
        reasons.append("缺少完整的粗细网格复核")
    elif mesh["delta_c_percent"] > 3 or mesh["delta_mutual_percent"] > 5:
        reasons.append("网格差超过当前复核阈值（CΣ 3% 或 Q1–R1 5%）")
    return reasons


def _linked_field(session, store, report):
    ref = report.get("field_reference_sha256")
    if not ref:
        return None
    for run in session.scalars(select(m.SimulationRun).where(
            m.SimulationRun.project_id == PROJECT, m.SimulationRun.kind == FIELD)):
        if run.status == "completed" and (run.result or {}).get("report_sha256") == ref:
            try:
                snap = current(session, store, run)
            except ValueError:
                continue  # An older revision may have the same numerical report.
            if (not snap["can_transfer"] or snap["inputs"] != report["inputs"]
                    or snap["report_sha256"] != ref):
                raise ValueError("场报告输入或摘要与设计基线不一致")
            return run.id
    raise ValueError("请先归档对应的场求解，再保存关联设计")


def archive(session, store, request, expected, actor_id, job_id=None):
    """Recompute the server-side request. Never store client-supplied result fields."""
    is_field = isinstance(request, field_study.FieldRequest)
    kind = FIELD if is_field else DESIGN
    objects = _objects(session)
    report = (field_study if is_field else design_study).run(session, store, request)
    if report["sha256"] != expected:
        raise ValueError("重算摘要与页面报告不同，资料或设置可能已变化。请刷新后重算")
    field_id = None if is_field else _linked_field(session, store, report)
    artifact = _bytes(report)
    key = sha256(artifact).hexdigest()
    material = {"request": request.model_dump(mode="json"), "objects": objects,
                "report_sha256": expected, "artifact_sha256": key, "field_id": field_id}
    if is_field:
        g, energy, mesh = report["geometry"], report["energy"], report["mesh"]
        geom = {k: v for k, v in g.items() if k not in ("polygons_um", "warnings")}
        material.update(geometry=geom, solver_version=report["solver"]["version"],
                        packages=report["solver"]["packages"], inputs=energy["inputs"],
                        can_transfer=energy["can_transfer"], blockers=_limits(report),
                        matrix_ff=report["matrix_ff"], spectrum=energy["spectrum"],
                        mesh={k: mesh[k] for k in ("grid","delta_c_percent","delta_mutual_percent",
                                                   "delta_f_mhz","mask_sha256","max_residual")})
    else:
        material.update(solver_version=report["schema"], inputs=report["inputs"],
                        records=report["parameters"], requirement=report["requirement"],
                        spectrum=report["baseline"], inverse_status=(report.get("inverse") or {}).get("status"))
    fingerprint = device_solver.digest(material)
    run_id = ("FLD-" if is_field else "DSN-") + fingerprint
    existing = session.get(m.SimulationRun, run_id)
    if existing:
        read(session, store, run_id)
        return run_id, False
    upload = store.save_bytes(artifact, f"{run_id}.json", "application/json")
    if sha256(store.path_for(key).read_bytes()).hexdigest() != key:
        raise ValueError("原件库已有同名损坏文件，请先恢复原件")
    if session.get(m.Artifact, key) is None:
        session.add(m.Artifact(sha256=key, byte_size=upload.byte_size, media_type=upload.media_type))
        session.flush()
    run = m.SimulationRun(
        id=run_id, project_id=PROJECT, object_id="OBJ-Q1", kind=kind, job_id=job_id,
        parameters=material["inputs"], units={k: device_solver.UNITS[k] for k in material["inputs"]},
        solver="SQ01 planar Laplace" if is_field else "SQ01 parameter design",
        solver_version=material["solver_version"], input_sha256=fingerprint, status="completed",
        result={"report_sha256": expected, "artifact_sha256": key,
                "capacitance_ff": material["inputs"][CAP], **(material["spectrum"] or {})},
        calibration_status="uncalibrated", completed_at=datetime.now(timezone.utc),
    )
    session.add(run)
    session.flush()
    session.add(m.RunInputSnapshot(id="SNAP-"+uuid4().hex, run_id=run.id, items=[material], sha256=fingerprint))
    session.add(m.RunOutput(id="OUT-"+uuid4().hex, run_id=run.id, output_type="artifact",
                            name="report", artifact_sha=key))
    session.add(m.ArtifactLink(id="ART-"+uuid4().hex, owner_type="simulation_run", owner_id=run.id,
                               artifact_sha=key, role="study_report", filename=upload.filename, created_by=actor_id))
    output = ("simulation_run", run_id)
    for obj, rev in objects.items():
        _link(session, actor_id, ("object", obj), output, "geometry", rev)
    if is_field and g["source"] == "gds":
        _link(session, actor_id, ("design_delivery", g["delivery_id"]), output,
              "geometry,*", g["revision_id"], g["gds_sha256"])
    if field_id:
        _link(session, actor_id, ("simulation_run", field_id), output, "*,f01")
    for v in material.get("records", []):
        _link(session, actor_id, ("parameter_value", v["id"]), output, "*,f01")
    if material.get("requirement"):
        req = material["requirement"]
        _link(session, actor_id, ("requirement", req["id"]), output, "*", req["revision_id"])
    session.flush()
    return run.id, True

def _owner(session, run_id):
    return session.scalar(select(m.ArtifactLink.created_by).where(
        m.ArtifactLink.owner_type == "simulation_run", m.ArtifactLink.owner_id == run_id,
        m.ArtifactLink.role == "study_report"))


def _cap_edge(run_id):
    return "CAP-" + run_id


def source(session, store, run_id):
    run = _run(session, run_id, FIELD)
    snap = current(session, store, run)
    g = snap["geometry"]
    if not snap["can_transfer"]:
        raise ValueError("该场报告超出参数设计域或能谱未通过复核")
    link = session.get(m.DependencyEdge, _cap_edge(run_id))
    if link and link.status == "retired":
        raise ValueError("该场提取已撤销或被新配置取代")
    return {
        "source_label": f"{g.get('filename','A01 补绘')} · {snap['mesh']['grid']}² · {snap['report_sha256'][:12]}",
        "source_status": g["status"], "sha256": snap["artifact_sha256"],
        "report_sha256": snap["report_sha256"], "gds_sha256": g["gds_sha256"],
        "field_conditions": {"medium": snap["request"]["medium"], "grid": snap["request"]["grid"],
                             "layers": g["layers"], "termination": snap["request"]["circuit"]["termination"],
                             "junction_ff": snap["request"]["circuit"]["junction_ff"]},
        "field_capacitance_ff": snap["inputs"][CAP], "field_blockers": snap["blockers"],
        "layout_revision_id": g.get("revision_id"), "file_id": g.get("file_id"),
    }


def adopt(session, store, run_id, expected, actor_id):
    from .device_parameters import add_value
    data = source(session, store, run_id)
    if data["report_sha256"] != expected:
        raise ValueError("选中的场报告摘要不匹配")
    if session.get(m.DependencyEdge, _cap_edge(run_id)):
        raise ValueError("已登记该报告的总电容，不可重复采纳")
    item = add_value(session, store, PROJECT, CAP, data["field_capacitance_ff"], "fF", "field",
                     "静电提取 · " + data["source_label"], actor_id, source_id=run_id)
    _link(session, actor_id, ("simulation_run", run_id), ("parameter_value", item["id"]),
          "*,capacitance_ff", artifact=data["sha256"], edge_id=_cap_edge(run_id))
    session.flush()
    return item


def _adoptions(session):
    return session.execute(select(m.DependencyEdge, m.ParameterValue).join(
        m.ParameterValue, m.DependencyEdge.target_id == m.ParameterValue.id).where(
            m.DependencyEdge.project_id == PROJECT, m.DependencyEdge.source_type == "simulation_run",
            m.DependencyEdge.target_type == "parameter_value", m.DependencyEdge.id.like("CAP-FLD-%")
        )).all()


def review(session, store, value, status, reviewer, note, replaces=None):
    """Retire only an explicitly named confirmed predecessor, never on a trial run."""
    run_id = value.condition["source_id"]
    link = session.get(m.DependencyEdge, _cap_edge(run_id))
    if not link or link.status != "active" or link.target_id != value.id:
        raise ValueError("场提取关联不存在或已被替换")
    if status == "confirmed":
        info = source(session, store, run_id)
        if info["field_blockers"]:
            raise ValueError("、".join(info["field_blockers"]) + "，不可确认")
        if reviewer in (value.condition["created_by"], _owner(session, run_id), "USR-SYSTEM"):
            raise ValueError("场报告提交人和采纳人不能复核自己的提取，请使用独立审核账号")
        active = [(e,v) for e,v in _adoptions(session) if e.status == "active" and v.status == "confirmed"]
        if [v.id for e,v in active] != ([replaces] if replaces else []):
            raise ValueError("当前采用的 CΣ 已变化，请核对将被替换的参数编号")
        # Unique decision per previous value also serialises concurrent first approvals.
        previous = session.scalar(select(m.ReviewRecord.id).where(
            m.ReviewRecord.entity_type == "parameter_value", m.ReviewRecord.id.like("FWDR-%")
        ).order_by(m.ReviewRecord.created_at.desc(), m.ReviewRecord.id.desc()))
        decision_id = "FAPP-" + (replaces or previous or "SQ01-INITIAL")
        if active:
            if session.execute(update(m.DependencyEdge).where(
                    m.DependencyEdge.id == active[0][0].id, m.DependencyEdge.status == "active"
            ).values(status="retired")).rowcount != 1:
                raise ValueError("采纳状态已变化")
    else:
        decision_id = "FREJ-" + value.id
    session.add(m.ReviewRecord(
        id=decision_id, entity_type="parameter_value", entity_id=value.id,
        decision="approve" if status == "confirmed" else "reject", reviewer=reviewer,
        note=note, checks={"field_id": run_id, "report_sha256": value.condition["report_sha256"],
                           "replaces": replaces},
    ))


def withdraw(session, run_id, expected, reviewer, note):
    run = _run(session, run_id, FIELD)
    if _snapshot(session, run)["report_sha256"] != expected:
        raise ValueError("所选场报告摘要已变化")
    link = session.get(m.DependencyEdge, _cap_edge(run.id))
    value = session.get(m.ParameterValue, link.target_id) if link else None
    if (not value or value.status != "confirmed" or link.status != "active"
            or value.condition.get("source_id") != run.id):
        raise ValueError("不存在有效的已确认采纳")
    if reviewer in (_owner(session, run.id), value.condition["created_by"], "USR-SYSTEM"):
        raise ValueError("撤销采纳需要独立复核账号")
    if session.execute(update(m.DependencyEdge).where(
            m.DependencyEdge.id == link.id, m.DependencyEdge.status == "active"
    ).values(status="retired")).rowcount != 1:
        raise ValueError("采纳状态已变化")
    session.add(m.ReviewRecord(id="FWDR-"+value.id, entity_type="parameter_value",
        entity_id=value.id, reviewer=reviewer, note=note, decision="return",
        checks={"field_id":run.id, "report_sha256":expected}))
    return value.id


def history(session, store):
    adoptions = {edge.source_id: (edge, value) for edge, value in _adoptions(session)}
    result = []
    for run in session.scalars(select(m.SimulationRun).where(
            m.SimulationRun.project_id == PROJECT, m.SimulationRun.kind.in_((FIELD, DESIGN))
    ).order_by(m.SimulationRun.created_at.desc(), m.SimulationRun.id)):
        item = {"id": run.id, "created_at": run.created_at, "created_by": _owner(session, run.id),
                "kind": "field" if run.kind == FIELD else "design", "stale_reasons": []}
        try:
            snap = _snapshot(session, run)
            item.update(snap)
            current(session, store, run)
        except ValueError as exc:
            item["stale_reasons"].append(str(exc))
        if run.id in adoptions:
            edge, value = adoptions[run.id]
            withdrawn = session.get(m.ReviewRecord,"FWDR-"+value.id) if edge.status=="retired" else None
            item["adoption"] = {"id": value.id, "status": value.status, "active": edge.status == "active",
                                "withdrawal": {"by":withdrawn.reviewer,"note":withdrawn.note} if withdrawn else None,
                                "created_by": value.condition["created_by"], "note": value.condition["review_note"],
                                "reviewed_by": value.condition["reviewed_by"]}
        result.append(item)
    return result


def diff(session, store, old_id, new_id):
    """Report the earliest affected step, separating terminal reduction from the field solve."""
    a, b = [json.loads(read(session, store, _run(session, key, FIELD).id)) for key in (old_id, new_id)]
    steps = ("静电场与矩阵", "等效电容", "能谱")
    changes = []
    for section in ("geometry", "medium", "circuit"):
        before, after = a["request"][section], b["request"][section]
        for key in sorted(before.keys() | after.keys()):
            if before.get(key) != after.get(key):
                start = 0 if section != "circuit" else (1 if key in ("termination", "junction_ff") else 2)
                changes.append({"key": key, "old": before.get(key), "new": after.get(key), "start": start})
    for key, left, right in (("grid", a["request"]["grid"], b["request"]["grid"]),
                             ("gds_sha256", a["geometry"]["gds_sha256"], b["geometry"]["gds_sha256"]),
                             ("solver", a["solver"]["version"], b["solver"]["version"])):
        if left != right:
            changes.append({"key": key, "old": left, "new": right, "start": 0})
    first = min((c["start"] for c in changes), default=3)
    def measure(r):
        e = r["energy"]
        return {"CΣ (fF)": e["capacitance_ff"], "Q1–R1 (fF)": e["mutual_ff"]["q1_r1"],
                "f01 (GHz)": (e["spectrum"] or {}).get("f01_ghz"),
                "α (MHz)": (e["spectrum"] or {}).get("anharmonicity_mhz")}
    return {"changes": changes, "recompute": steps[first:], "reuse": steps[:first],
            "before": measure(a), "after": measure(b)}
