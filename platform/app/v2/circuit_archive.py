"""Immutable drawing-based simulation runs, including the exact analyzed vector."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from . import models as m
from .device_api import _writer
from .device_solver import digest

KIND = "drawing_subcircuit"


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _sha(data):
    return sha256(data).hexdigest()


def _store(db, store, name, raw, actor_id, run_id):
    mime = {"json":"application/json", "dwg":"image/vnd.dwg", "dxf":"image/vnd.dxf"}[name.split(".")[-1]]
    up = store.save_bytes(raw, name, mime)
    key = _sha(raw)
    path = store.path_for(key)
    if (up.sha256 != key or path.is_symlink() or path.stat().st_size != len(raw)
            or _sha(path.read_bytes()) != key):
        raise HTTPException(409, "归档附件摘要异常，请核对原件库")
    if not db.get(m.Artifact, key):
        db.add(m.Artifact(sha256=key, byte_size=len(raw), media_type=mime))
        db.flush()
    db.add(m.ArtifactLink(id="AL-"+uuid4().hex, owner_type="simulation_run", owner_id=run_id,
                          artifact_sha=key, filename=name, created_by=actor_id,
                          role="circuit_report" if name == "circuit.json" else "circuit_input"))
    return key


def read(db, store, project_id, run_id):
    run = db.get(m.SimulationRun, run_id)
    if not run or run.project_id != project_id or run.kind != KIND or run.status != "completed":
        raise HTTPException(404, "本项目没有此电路仿真记录")
    snap = db.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == run_id))
    output = db.scalar(select(m.RunOutput).where(m.RunOutput.run_id == run_id, m.RunOutput.name == "report"))
    key = run.result.get("artifact_sha256")
    if (not snap or len(snap.items) != 1 or digest(snap.items[0]) != snap.sha256
            or run.input_sha256 != snap.sha256 or "CKT-"+snap.sha256 != run.id
            or not output or not key or output.artifact_sha != key or snap.items[0].get("artifact_sha256") != key):
        raise HTTPException(409, "电路输入快照与归档索引不符")
    expected = {**snap.items[0]["files"], "circuit.json":key}
    linked = db.scalars(select(m.ArtifactLink).where(
        m.ArtifactLink.owner_type == "simulation_run", m.ArtifactLink.owner_id == run.id,
        m.ArtifactLink.role.in_(("circuit_report", "circuit_input")))).all()
    if len(linked) != len(expected) or {f.filename:f.artifact_sha for f in linked} != expected:
        raise HTTPException(409, "电路模型附件登记缺失或摘要不符")
    try:
        for name, sha in expected.items():
            asset = db.get(m.Artifact, sha)
            path = store.path_for(sha)
            if not asset or path.is_symlink() or path.stat().st_size != asset.byte_size:
                raise ValueError
            if name == "circuit.json":
                raw = path.read_bytes()
                if _sha(raw) != key:
                    raise ValueError
            else:
                with path.open("rb") as f:
                    if file_digest(f, "sha256").hexdigest() != sha:
                        raise ValueError
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "电路报告或关联输入文件缺失、摘要不一致") from exc
    return raw


def archive(db, store, actor, roles, project_id, report, files):
    """The caller holds current project, object and drawing locks and has re-solved."""
    src = report["source"]
    model = report["model"]
    params = model["selection"]["parameters"]
    obj_rev = report["object_revision_id"]
    files_index = {name:_sha(raw) for name, raw in files.items()}
    target = report["model_target"]
    content = {k:v for k,v in report.items() if k not in ("preview_id", "review_id", "targets")}
    document = encode(dict(content, schema="QA-CIRCUIT-ARCHIVE/1", files=files_index, project_id=project_id))
    key = _sha(document)
    snapshot = dict(project_id=project_id, source=src, object_revision_id=obj_rev, model_target=target,
                    mode=report["mode"], files=files_index, vector_sha256=report["vector_sha256"],
                    candidate_sha256=report["candidate_sha256"], model_sha256=report["model_sha256"],
                    selection=model["selection"], artifact_sha256=key)
    fingerprint = digest(snapshot)
    run_id = "CKT-" + fingerprint
    receipt = dict(id=run_id, sha256=key, object_id=target["id"])
    if db.get(m.SimulationRun, run_id):
        read(db, store, project_id, run_id)
        return dict(receipt, created=False)
    _writer(db, actor)
    for name, data in {**files, "circuit.json":document}.items():
        _store(db, store, name, data, actor.principal_id, run_id)
    run = m.SimulationRun(
        id=run_id, project_id=project_id, object_id=target["id"], kind=KIND, parameters=params,
        units={f["key"]:f["unit"] for f in model["candidate"]["fields"]}, input_sha256=fingerprint,
        solver="QubitAtlas / "+model["candidate"]["kind"].upper(), solver_version=model["model"]["version"],
        calibration_status="uncalibrated", status="completed", completed_at=datetime.now(timezone.utc),
        result=dict(artifact_sha256=key, source_revision_id=src["revision_id"], page=src["page"],
                    mode=report["mode"], origin=model["selection"]["origin"], title=model["candidate"]["title"],
                    boundary=model["model"].get("boundary", {}).get("label"),
                    kind=model["candidate"]["kind"], model_sha256=report["model_sha256"], metrics=model["metrics"]))
    db.add(run)
    db.flush()
    db.add(m.RunInputSnapshot(id="SNAP-"+uuid4().hex, run_id=run_id, items=[snapshot], sha256=fingerprint))
    db.add(m.RunOutput(id="OUT-"+uuid4().hex, run_id=run_id, output_type="artifact", name="report", artifact_sha=key))
    for item in model["metrics"]:
        db.add(m.RunOutput(id="OUT-"+uuid4().hex, run_id=run_id, output_type="scalar",
                           name=item["label"], value=item["value"], unit=item["unit"]))
    origins = [("object", src["object_id"], obj_rev, None),
               ("drawing_revision", src["revision_id"], src["revision_id"], src["sha256"])]
    if target["id"] != src["object_id"]:
        origins.append(("object", target["id"], target["revision_id"], None))
    for entity, eid, rev, evidence in origins:
        db.add(m.ProvenanceEdge(id="PE-"+uuid4().hex, input_type=entity, input_id=eid, input_revision=rev,
                                output_type="simulation_run", output_id=run.id, artifact_sha=evidence,
                                relation="derived_from", tool_version=run.solver_version))
        db.add(m.DependencyEdge(id="DEP-"+uuid4().hex, project_id=project_id,
                                source_type="drawing" if entity == "drawing_revision" else entity,
                                source_id=src["drawing_id"] if entity == "drawing_revision" else eid,
                                source_revision=rev, target_type="simulation_run", target_id=run.id,
                                field_scope="*", created_by=actor.principal_id, edge_type="simulation_dependency"))
    db.add(m.AuditEvent(id="EVT-"+uuid4().hex, actor_id=actor.principal_id,
                        actor_role=sorted(roles)[0] if actor.authenticated else "system",
                        action="circuit.archive", entity_type="simulation_run", entity_id=run_id,
                        result="success", metadata_=dict(snapshot, reviewed=True)))
    db.flush()
    return dict(receipt, created=True)
