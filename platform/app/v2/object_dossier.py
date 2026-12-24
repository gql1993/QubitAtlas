"""Object-owned, read-only metadata for the engineering dossier.

No replay, simulation, CAD decoding, or inference of conformance from workflow
states. File presence here never substitutes for digest or release verification.
"""

from __future__ import annotations

from collections import defaultdict
from math import isfinite

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, load_only

from . import models as m
from .auth import ALL_ROLES, Actor, get_actor
from .measurement_import import demo_label, demo_measurement
from .seed import DEFAULT_FIXTURE, DUMMY_SHA, load_fixture


router = APIRouter(prefix="/v1/objects", tags=["Objects"])
_fixture = load_fixture() if DEFAULT_FIXTURE.is_file() else {}
_DEMO_RUNS = {(x["id"], x["input_sha256"]) for x in _fixture.get("simulation_runs", [])}
_DEMO_DELIVERIES = {(x["id"], x["current_revision_id"]) for x in _fixture.get("design_deliveries", [])}
_DEMO_SAMPLES = {(x["id"], x["serial_number"]) for x in _fixture.get("samples", [])}
_DEMO_REQUIREMENTS = {(x["id"], x["current_revision_id"]) for x in _fixture.get("requirements", [])}
_DEMO_CHANGES = {x["change"]["id"] for x in _fixture.get("cases", [])}
# Same pinned original as rabi_reference/refit.py. Avoid importing numerical
# packages or running a fit from this metadata-only endpoint.
_PUBLIC_Q3 = "2aecfd0d05ef03e9c71413a9a61ed2c9afdab2a94c469d1ed64e3ad4db726293"
_LABEL = {
    "placeholder": "演示占位", "demo": "演示资料", "missing": "缺原件或登记不符",
    "unknown": "来源待核", "uploaded": "已登记原件，未核摘要",
    "generated": "CAD 辅助绘制",
    "assumption": "设计假设", "calculation": "计算记录", "project": "项目记录",
    "public": "公开 Q3 参考数据",
}


def _row(key, title, detail, status, evidence_kind="project", **extra):
    return dict(id=key, title=title, detail=f"{_LABEL[evidence_kind]} · {detail}",
                status=status or "unknown", evidence_kind=evidence_kind, **extra)


def _meta(data):
    return data if isinstance(data, dict) else {}


def _number(value):
    return value if value is not None and isfinite(value) else None


def _file(store, sha, size, label, *, measurement=None, remaining=None):
    if sha == DUMMY_SHA:
        return "placeholder"
    try:
        path = store.path_for(sha)
        if not size or not path.is_file() or path.stat().st_size != size:
            return "missing"
    except (OSError, ValueError):
        return "missing"
    if sha == _PUBLIC_Q3:
        return "public"
    if demo_label(label) or "SQ01-A01-CONCEPT" in label:
        return "demo"
    if measurement and measurement.filename.lower().endswith(".csv"):
        # Legacy uploads can mark synthetic data only inside the CSV. Limit
        # both per-file work and aggregate I/O. Unknown stays unclassified.
        if size > 65536 or size > remaining[0]:
            return "unknown"
        remaining[0] -= size
        if demo_measurement(measurement, path):
            return "demo"
    return "uploaded"


def _drawing_origin(store, rev, size):
    evidence = _file(store, rev.artifact_sha, size, rev.filename + " " + (rev.notes or ""))
    return "generated" if evidence == "uploaded" and rev.source_revision in {"QA-CAD-DRAFT/1", "QA-CAD-EDIT/1"} else evidence


def _drawings(session, store, obj):
    d, r, a = m.Drawing, m.DrawingRevision, m.Artifact
    rows = {}
    for doc, rev, size in session.execute(
        select(d, r, a.byte_size)
        .outerjoin(r, and_(r.drawing_id == d.id,
                           or_(r.id == d.current_revision_id, r.id == d.candidate_revision_id)))
        .outerjoin(a, a.sha256 == r.artifact_sha)
        .where(d.project_id == obj.project_id, d.object_id == obj.id)
        .order_by(d.number, r.revision_no.desc())
    ):
        item = rows.setdefault(doc.id, _row(
            doc.id, f"{doc.number} · {doc.title}", "未找到对应修订", doc.status, "missing",
            number=doc.number, kind=doc.kind, current_revision_id=None,
            candidate_revision_id=None, revisions=[]))
        if not rev:
            continue
        evidence = _drawing_origin(store, rev, size)
        current = rev.id == doc.current_revision_id
        item["current_revision_id" if current else "candidate_revision_id"] = rev.id
        item["revisions"].append(dict(id=rev.id, current=current, revision_no=rev.revision_no,
                                       status=rev.status, filename=rev.filename,
                                       sha256=rev.artifact_sha, evidence_kind=evidence))
        if current or not item["current_revision_id"]:
            item.update(evidence_kind=evidence, revision_id=rev.id,
                        detail=f"{_LABEL[evidence]} · {'当前' if current else '候选'}版 {rev.source_revision} · {rev.filename}")
    for item in rows.values():
        if item["candidate_revision_id"] and item["current_revision_id"]:
            item["detail"] += " · 另有候选修订"
    return list(rows.values())


def _deliveries(session, store, obj):
    d, r, f, a, e = (m.DesignDelivery, m.DesignDeliveryRevision, m.DeliveryFile,
                      m.Artifact, m.DependencyEdge)
    # A device may be explicitly located inside the assembly's GDS. That
    # binding does not transfer ownership of the assembly or its other files.
    links = session.scalars(select(e).where(
        e.project_id == obj.project_id, e.target_type == "object", e.target_id == obj.id,
        e.source_type == "design_delivery", e.field_scope == "layout_region",
        e.edge_type == "simulation_dependency", e.status == "active").order_by(e.id)).all()
    refs = {(x.source_id, x.source_revision) for x in links}
    owned, geometry, bound = {}, [], {}
    rows = session.execute(
        select(d, r, f, a.byte_size)
        .join(m.Object, m.Object.id == d.object_id)
        .outerjoin(r, and_(r.delivery_id == d.id,
                           or_(r.id == d.current_revision_id, r.id == d.candidate_revision_id,
                               r.id.in_([rev for _, rev in refs]))))
        .outerjoin(f, f.delivery_revision_id == r.id)
        .outerjoin(a, a.sha256 == f.artifact_sha)
        .options(load_only(r.id, r.external_revision, r.topcell, r.units, r.status))
        .where(d.project_id == obj.project_id, m.Object.project_id == obj.project_id,
               or_(d.object_id == obj.id, d.id.in_([key for key, _ in refs])))
        .order_by(d.id, r.revision_no.desc(), f.id)
    )
    for doc, rev, file, size in rows:
        if rev and file:
            evidence = _file(store, file.artifact_sha, size if size == file.byte_size else None, file.filename)
            if rev.topcell == "SQ01_DRAFT_A01_NOT_MASK" and evidence == "uploaded":
                evidence = "demo"
            if (doc.id, rev.id) in refs and file.role == "gds":
                bound[(doc.id, rev.id, file.id)] = doc, rev, file, evidence
        if doc.object_id != obj.id:
            continue
        item = owned.setdefault(doc.id, _row(
            doc.id, doc.name, "未找到对应修订", doc.status, "missing",
            current_revision_id=None, candidate_revision_id=None, files=[]))
        if not rev or rev.id not in (doc.current_revision_id, doc.candidate_revision_id):
            continue
        current = rev.id == doc.current_revision_id
        item["current_revision_id" if current else "candidate_revision_id"] = rev.id
        if current or not item["current_revision_id"]:
            item.update(revision_id=rev.id, topcell=rev.topcell, units=rev.units,
                        external_revision=rev.external_revision)
        if not file:
            continue
        item["files"].append(dict(id=file.id, filename=file.filename, role=file.role,
                                  sha256=file.artifact_sha, revision_id=rev.id, evidence_kind=evidence))
        # The same delivery can contain a wiring diagram, timing DXF and a
        # chip layout. Keep unclassified CAD in the file list only.
        if file.role == "gds":
            geometry.append(_row(file.id, file.filename,
                                 f"{doc.name} · {rev.external_revision} · {file.role.upper()} · 仅文件登记",
                                 rev.status, evidence, delivery_id=doc.id, revision_id=rev.id,
                                 file_id=file.id, topcell=rev.topcell, role=file.role))
    for key, item in owned.items():
        rid = item.get("revision_id")
        if not rid:
            continue
        files = [f for f in item["files"] if f["revision_id"] == rid]
        kinds = {f["evidence_kind"] for f in files}
        evidence = "placeholder" if (key, rid) in _DEMO_DELIVERIES else next(
            (k for k in ("missing", "placeholder", "demo", "uploaded") if k in kinds), "missing")
        role = "当前" if item["current_revision_id"] else "候选"
        item.update(evidence_kind=evidence,
                    detail=f"{_LABEL[evidence]} · {role}版 {item['external_revision']} · {len(files)} 个文件")
    for link in links:
        data = _meta(link.condition)
        file_id = data.get("file_id")
        ref = bound.get((link.source_id, link.source_revision, file_id)) if isinstance(file_id, str) else None
        if not ref:
            # Unresolvable or cross-project pointers cannot supply geometry.
            geometry.append(_row(link.id, "版图定位待核", "交付修订或文件无法定位",
                                 "stale", "missing", stale=True))
            continue
        doc, rev, file, evidence = ref
        stale = (not obj.current_revision_id or link.target_revision != obj.current_revision_id
                 or obj.lifecycle_status == "deprecated" or file.artifact_sha != data.get("sha256")
                 or evidence != "uploaded" or (rev.topcell and rev.topcell != data.get("topcell"))
                 or (rev.id, rev.status) not in {(doc.current_revision_id, "verified"),
                                                  (doc.candidate_revision_id, "candidate")})
        cell, layer, dtype = data.get("cell"), data.get("layer"), data.get("datatype")
        if not isinstance(cell, str) or type(layer) is not int or type(dtype) is not int:
            stale, cell, layer, dtype = True, "未识别", None, None
        detail = "定位已过期或待核" if stale else "定位登记，未复核几何"
        geometry.append(_row(link.id, f"{cell} · {layer}/{dtype}", f"{file.filename} · {detail}",
                             "stale" if stale else rev.status, evidence, delivery_id=doc.id,
                             revision_id=rev.id, file_id=file.id, cell=cell,
                             layer=layer, datatype=dtype, stale=bool(stale), sha256=file.artifact_sha))
    return list(owned.values()), geometry

def _parameter_sources(session, store, obj, data, records):
    # Check only explicitly referenced metadata. Full archive and PDF checks
    # live in the device workbench. A matching pointer still requires review.
    refs = {}
    for item in data["measurements"]:
        refs["measurement", item["id"]] = (
            item["raw_artifact_sha"], item["evidence_kind"], item["status"] == "rejected")
    for item in data["geometry"]:
        if "stale" in item:
            refs["layout", item["id"]] = (item.get("sha256"), item["evidence_kind"], item["stale"])
    sources = defaultdict(set)
    for row, _ in records:
        info = _meta(row.condition)
        if isinstance(info.get("source_id"), str):
            sources[str(info.get("source_kind"))].add(info["source_id"])
    if sources["drawing"]:
        d, r, a = m.Drawing, m.DrawingRevision, m.Artifact
        for rev, drawing, size in session.execute(
            select(r, d, a.byte_size).join(d, d.id == r.drawing_id)
            .outerjoin(a, a.sha256 == r.artifact_sha)
            .where(d.project_id == obj.project_id, r.id.in_(sources["drawing"]))
        ):
            inactive = (drawing.status == "withdrawn" or rev.status not in ("candidate", "verified")
                        or rev.id not in (drawing.current_revision_id, drawing.candidate_revision_id))
            evidence = _drawing_origin(store, rev, size)
            refs["drawing", rev.id] = (rev.artifact_sha, evidence, inactive)
    if sources["field"]:
        e, r, o, a = m.DependencyEdge, m.SimulationRun, m.RunOutput, m.Artifact
        for link, digest, size, status in session.execute(
            select(e, o.artifact_sha, a.byte_size, r.status)
            .join(r, r.id == e.source_id).join(o, o.run_id == r.id)
            .outerjoin(a, a.sha256 == o.artifact_sha)
            .where(r.project_id == obj.project_id, r.object_id == obj.id,
                   r.id.in_(sources["field"]), e.project_id == obj.project_id,
                   e.source_type == "simulation_run", e.target_type == "parameter_value",
                   o.name == "report", o.output_type == "artifact")
        ):
            if digest:
                evidence = _file(store, digest, size, "")
                refs["field", link.source_id, link.target_id] = (
                    digest, "calculation" if evidence == "uploaded" else evidence,
                    link.status != "active" or status != "completed")
    return refs


def _parameters(session, store, obj, data):
    v, d, r = m.ParameterValue, m.ParameterDictionary, m.ObjectRevision
    result = []
    records = session.execute(
        select(v, d).join(d, d.id == v.parameter_id)
        .outerjoin(r, r.id == v.revision_id)
        .where(d.project_id == obj.project_id, v.entity_type == "object", v.entity_id == obj.id,
               or_(v.revision_id.is_(None), r.object_id == obj.id))
        .order_by(v.created_at.desc(), v.id)
    ).all()
    refs = _parameter_sources(session, store, obj, data, records)
    for row, dictionary in records:
        info = _meta(row.condition)
        source = info.get("source_kind") if isinstance(info.get("source_kind"), str) else None
        sid = info.get("source_id") if isinstance(info.get("source_id"), str) else None
        evidence, state = "project", "review"
        if source == "assumption":
            evidence, state, sid = "assumption", "assumption", None
        elif source in ("measurement", "layout", "field", "drawing"):
            key = (source, sid, row.id) if source == "field" else (source, sid)
            if key not in refs:
                evidence, state, sid = "missing", "missing", None
            else:
                digest, evidence, inactive = refs[key]
                if evidence == "missing":
                    state = "missing"
                elif inactive or digest != info.get("sha256") or evidence in ("placeholder", "demo", "public"):
                    state = "stale"
        if demo_label(row.source_ref or ""):
            evidence = "demo"
        value = _number(row.canonical_value)
        unit = row.canonical_unit if value is not None else row.original_unit
        display = str(value) if value is not None else row.original_value or "未填数值"
        changed = bool(row.revision_id and row.revision_id != obj.current_revision_id)
        source_label = {"measurement": "测次引用", "drawing": "图纸引用",
                        "layout": "版图引用", "field": "场提取",
                        "assumption": "手填"}.get(source, "参数记录")
        extra = " · 对象已换版" if changed else ""
        stale = changed or state in ("stale", "missing")
        if dictionary.adjudication_status in ("conflict", "retired"):
            extra += " · 参数字典冲突或停用"
            stale = True
        if state != "assumption":
            extra += {"stale": " · 来源已变更或不适用", "missing": " · 来源缺失或不匹配",
                      "review": " · 出处待复核"}[state]
        result.append(_row(
            row.id, f"{dictionary.canonical_name} · {dictionary.symbol}",
            f"{display} {unit or ''} · {source_label}{extra}", row.status, evidence,
            parameter_id=dictionary.id, revision_id=row.revision_id, revision_changed=changed,
            source_id=sid, source_state=state, stale=stale,
            device_key=info.get("device_key"), source_kind=source, source_ref=row.source_ref,
            value=value, unit=unit, original_value=row.original_value, original_unit=row.original_unit,
            dictionary_status=dictionary.adjudication_status))
    return result


def _simulations(session, obj):
    r, o, snap = m.SimulationRun, m.RunOutput, m.RunInputSnapshot
    own = (r.project_id == obj.project_id, r.object_id == obj.id)
    outputs = defaultdict(list)
    for out in session.scalars(select(o).join(r, r.id == o.run_id).where(*own, o.output_type == "scalar")
                               .order_by(o.name, o.id)):
        outputs[out.run_id].append(dict(name=out.name, value=_number(out.value), unit=out.unit))
    snapshots = set(session.scalars(
        select(snap.run_id).join(r, r.id == snap.run_id).where(*own, snap.sha256 == r.input_sha256)))
    items = []
    # Exclude potentially large waveforms, solver results and snapshot JSON.
    for run in session.execute(select(r.id, r.kind, r.solver, r.solver_version, r.status,
                                      r.calibration_status, r.input_sha256)
                               .where(*own).order_by(r.created_at.desc(), r.id)):
        evidence = "placeholder" if (run.id, run.input_sha256) in _DEMO_RUNS else "calculation"
        scalars = outputs[run.id]
        snapshot = run.id in snapshots
        detail = "有同摘要快照" if snapshot else "未见同摘要快照"
        items.append(_row(run.id, f"{run.kind} · {run.solver} {run.solver_version}",
                          f"{detail} · {len(scalars)} 项标量输出 · 标定状态 {run.calibration_status}",
                          run.status, evidence, calibration_status=run.calibration_status,
                          input_sha256=run.input_sha256, has_snapshot=snapshot, outputs=scalars))
    return items


def _measurements(session, store, obj):
    # Measurements use the measured part's id but samples belong to the
    # enclosing module. Never import sibling measurements from a shared sample.
    owners, current = {obj.id}, obj
    while current.parent_id and current.parent_id not in owners:
        parent = session.get(m.Object, current.parent_id)
        if not parent or parent.project_id != obj.project_id or parent.level >= current.level:
            break
        if parent.level == 2:
            owners.add(parent.id)
            break
        current = parent
    r, s, a, f = m.MeasurementRun, m.Sample, m.Artifact, m.FitResult
    records = session.execute(
        select(r, s, a.byte_size).join(s, r.sample_id == s.id)
        .outerjoin(a, a.sha256 == r.raw_artifact_sha)
        .where(r.object_id == obj.id, s.project_id == obj.project_id, s.object_id.in_(owners))
        .order_by(r.measured_at.desc(), r.id)
    ).all()
    fits = defaultdict(list)
    for fit in session.execute(
        select(f.id, f.measurement_id, f.model_kind, f.status)
        .where(f.measurement_id.in_([run.id for run, _, _ in records])).order_by(f.id)
    ):
        fits[fit.measurement_id].append(dict(id=fit.id, model_kind=fit.model_kind, status=fit.status))
    samples = {item.id: item for item in session.scalars(select(s).where(
        s.project_id == obj.project_id, s.object_id == obj.id).order_by(s.id))}
    measurements, remaining = [], [262144]
    for run, sample, size in records:
        samples[sample.id] = sample
        evidence = _file(store, run.raw_artifact_sha, size, run.filename + " " + (run.notes or ""),
                         measurement=run, remaining=remaining)
        measurements.append(_row(
            run.id, f"{run.kind} · {sample.serial_number}",
            f"{run.measured_at.isoformat()} · {run.temperature_k:g} K · {run.reference_plane} · 拟合 {len(fits[run.id])} 条",
            run.status, evidence, sample_id=sample.id, measured_at=run.measured_at,
            temperature_k=_number(run.temperature_k), filename=run.filename,
            raw_artifact_sha=run.raw_artifact_sha, fits=fits[run.id]))
    listing = []
    for item in samples.values():
        evidence = "placeholder" if (item.id, item.serial_number) in _DEMO_SAMPLES else (
            "demo" if demo_label(item.serial_number + " " + (item.notes or "")) else "project")
        role = "本对象样品" if item.object_id == obj.id else "本对象测次引用的模块样品"
        listing.append(_row(item.id, item.serial_number, f"{role} · {item.object_id}",
                            item.status, evidence, object_id=item.object_id))
    return listing, measurements


def _requirements(session, obj, measurements, simulations):
    q, r, alloc = m.Requirement, m.RequirementRevision, m.RequirementAllocation
    rows = session.execute(
        select(q, r, alloc.allocation_type)
        .outerjoin(r, and_(r.id == q.current_revision_id, r.requirement_id == q.id, r.status == "current"))
        .outerjoin(alloc, and_(alloc.requirement_revision_id == r.id,
                               alloc.object_id == obj.id, alloc.status == "active"))
        .where(q.project_id == obj.project_id, or_(q.owner_object_id == obj.id, alloc.id.is_not(None)))
        .order_by(q.id, alloc.id)
    ).all()
    reqs = {}
    for req, rev, allocation in rows:
        if req.id not in reqs:
            rid = rev.id if rev else None
            kind = "placeholder" if (req.id, rid) in _DEMO_REQUIREMENTS else "project"
            target = {}
            if rev:
                target = dict(target_min=_number(rev.target_min), target_max=_number(rev.target_max),
                              target_value=_number(rev.target_value), unit=rev.unit,
                              acceptance_rule=rev.acceptance_rule)
            reqs[req.id] = _row(req.id, req.title, "待核", req.status, kind,
                                current_revision_id=rid, allocations=[], evidence=[], **target)
        if allocation:
            reqs[req.id]["allocations"].append(allocation)
    if not reqs:
        return []
    # Explicit evidence only. A requirement used as an input to a solver
    # is not a verification result, even if the solver completed successfully.
    refs = {("measurement_run", row["id"]): row for row in measurements}
    refs.update({("simulation_run", row["id"]): row for row in simulations})
    refs.update({("fit_result", fit["id"]): {**fit, "evidence_kind": row["evidence_kind"]}
                 for row in measurements for fit in row["fits"]})
    def link(key, rev, typ, eid):
        item, record = reqs.get(key), refs.get((typ, eid))
        if not record or not item or not item["current_revision_id"] or (rev and rev != item["current_revision_id"]):
            return
        entry = dict(id=eid, type=typ, status=record["status"], evidence_kind=record["evidence_kind"],
                     revision_id=rev)
        if entry not in item["evidence"]:
            item["evidence"].append(entry)

    edge, prov = m.DependencyEdge, m.ProvenanceEdge
    for row in session.scalars(select(edge).where(
        edge.project_id == obj.project_id, edge.edge_type == "test_evidence", edge.status == "active",
        or_(and_(edge.source_type == "requirement", edge.source_id.in_(reqs)),
            and_(edge.target_type == "requirement", edge.target_id.in_(reqs)))).order_by(edge.id)):
        if row.source_type == "requirement":
            link(row.source_id, row.source_revision, row.target_type, row.target_id)
        else:
            link(row.target_id, row.target_revision, row.source_type, row.source_id)
    for row in session.scalars(select(prov).where(
        prov.relation == "evidence_for", prov.output_type == "requirement",
        prov.output_id.in_(reqs)).order_by(prov.id)):
        link(row.output_id, row.output_revision, row.input_type, row.input_id)
    for item in reqs.values():
        target = "未见当前修订"
        if item["current_revision_id"]:
            parts = [f"{label}{item[k]:g}" for label, k in (("目标 ", "target_value"),
                     ("≥ ", "target_min"), ("≤ ", "target_max")) if item[k] is not None]
            target = "、".join(parts) + " " + item["unit"]
        refs_count = len(item["evidence"])
        note = f"{refs_count} 条关联，待核版本及适用性" if refs_count else "未见本对象验证证据"
        item["detail"] = f"{_LABEL[item['evidence_kind']]} · {target} · {note} · 未判定达标"
    return list(reqs.values())

def _changes(session, obj, data):
    # Entity ids are polymorphic. Require a matching type and an owned id.
    owned = {
        "object": [obj.id],
        "model_contract": list(session.scalars(select(m.ModelContract.id).where(
            m.ModelContract.owner_object_id == obj.id))),
        "port": list(session.scalars(select(m.Port.id).where(m.Port.object_id == obj.id))),
        "test_recipe": list(session.scalars(select(m.TestRecipe.id).where(
            m.TestRecipe.project_id == obj.project_id, m.TestRecipe.object_id == obj.id))),
    }
    for typ, group in (("design_delivery", "deliveries"), ("drawing", "drawings"),
                       ("requirement", "requirements"), ("parameter_value", "parameters"),
                       ("simulation_run", "simulations"), ("measurement_run", "measurements")):
        owned[typ] = [row["id"] for row in data[group]]
    owned["parameter"] = [row["parameter_id"] for row in data["parameters"]]

    def matches(type_column, id_column):
        return or_(*(and_(type_column == key, id_column.in_(ids)) for key, ids in owned.items() if ids))

    c, a, t = m.ChangeRequest, m.ImpactAssessment, m.ImpactItem
    impacts, indirect = {}, set()
    direct = matches(c.entity_type, c.entity_id)
    for assessment, change, item in session.execute(
        select(a, c, t).join(c, c.id == a.change_id)
        .outerjoin(t, and_(t.assessment_id == a.id, matches(t.target_type, t.target_id)))
        .where(c.project_id == obj.project_id, a.project_id == obj.project_id,
               or_(direct, t.id.is_not(None)))
        .order_by(a.created_at.desc(), a.id, t.id)
    ):
        indirect.add(change.id)
        demo = "demo" if change.id in _DEMO_CHANGES else "project"
        row = impacts.setdefault(assessment.id, _row(
            assessment.id, f"影响评估 · {change.id}", "未列出本对象相关影响项", assessment.status,
            demo, change_id=change.id, items=[]))
        if item:
            row["items"].append(dict(id=item.id, target_type=item.target_type, target_id=item.target_id,
                                     classification=item.classification, confirmed=item.confirmed))
            labels = {"review": "复核", "recompute": "重算", "valid": "维持"}
            row["detail"] = f"{_LABEL[demo]} · " + "、".join(
                f"{x['target_id']} {labels.get(x['classification'], '待核')}" for x in row["items"][:5])
            if len(row["items"]) > 5:
                row["detail"] += f" 等 {len(row['items'])} 项"
    changes = []
    for change in session.scalars(select(c).where(
        c.project_id == obj.project_id, or_(direct, c.id.in_(indirect))).order_by(c.created_at.desc(), c.id)):
        role = "直接关联" if change.entity_id in owned.get(change.entity_type, []) else "经影响评估关联"
        changes.append(_row(change.id, f"{change.id} · {change.scope}", f"{role} · {change.reason[:180]}",
                            change.status, "demo" if change.id in _DEMO_CHANGES else "project",
                            entity_type=change.entity_type, entity_id=change.entity_id))
    return changes, list(impacts.values())


def _check_read_access(session: Session, actor: Actor, project_id: str) -> None:
    """Match material_api's read scope, including revoked-only assignments."""
    principal = session.get(m.Principal, actor.principal_id)
    if principal is not None and principal.status != "active":
        raise HTTPException(403, "账号已停用")
    roles = actor.roles & ALL_ROLES
    grants = session.scalars(select(m.RoleAssignment).where(
        m.RoleAssignment.principal_id == actor.principal_id)).all()
    if grants:
        roles = roles.intersection(
            grant.role_id for grant in grants if grant.revoked_at is None
            and (grant.scope == "global" or grant.project_id == project_id)
        )
    if not roles:
        raise HTTPException(403, "缺少该项目的工程档案读取权限")


def dossier(session: Session, store, object_id: str, project_id: str | None = None, *, actor: Actor):
    obj = session.get(m.Object, object_id)
    if obj is None or (project_id is not None and obj.project_id != project_id):
        raise HTTPException(404, "object not found")
    # Authorize the stored project even when the caller omits the query parameter.
    _check_read_access(session, actor, obj.project_id)
    data = dict(object_id=obj.id, project_id=obj.project_id,
                notice="按本对象登记关系汇总。未重算模型、核验原件摘要或作达标判定。流程状态不代表真机实测。")
    data["drawings"] = _drawings(session, store, obj)
    data["deliveries"], data["geometry"] = _deliveries(session, store, obj)
    data["simulations"] = _simulations(session, obj)
    data["samples"], data["measurements"] = _measurements(session, store, obj)
    data["parameters"] = _parameters(session, store, obj, data)
    data["requirements"] = _requirements(session, obj, data["measurements"], data["simulations"])
    data["changes"], data["impacts"] = _changes(session, obj, data)
    return data


@router.get("/{object_id}/dossier")
def object_dossier(request: Request, response: Response, object_id: str,
                   project_id: str | None = None, actor: Actor = Depends(get_actor)):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as session:
        return dossier(session, request.app.state.storage, object_id, project_id, actor=actor)
