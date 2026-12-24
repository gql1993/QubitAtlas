"""Object-revision materials. A correction appends an event and never edits another use."""
from __future__ import annotations

from datetime import timezone
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from .auth import Actor, ALL_ROLES, get_actor
from .device_api import _writer
from .seed import DEFAULT_FIXTURE, load_fixture

router = APIRouter(prefix="/v1/objects", tags=["materials"])
EDITORS = frozenset({"admin", "architect", "chip_designer", "test_engineer"})
_DEMO_SAMPLES = {(r["id"], r["serial_number"]) for r in
                 (load_fixture().get("samples", []) if DEFAULT_FIXTURE.is_file() else [])}
_FIELDS = ("spec_id", "process_id", "batch_id", "position", "layer_order", "sample_id",
           "witness", "source", "inspection_status", "note")


class MaterialInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: str | None = Field(default=None, max_length=80)
    revision_id: str = Field(min_length=1, max_length=80)
    action: Literal["add", "correct", "withdraw"] = "add"
    supersedes_id: str | None = Field(default=None, max_length=80)
    reason: str | None = Field(default=None, max_length=2000)
    spec_no: str | None = Field(default=None, max_length=120)
    material: str | None = Field(default=None, max_length=200)
    grade: str | None = Field(default=None, max_length=200)
    process_no: str | None = Field(default=None, max_length=120)
    process: str | None = Field(default=None, max_length=2000)
    batch_no: str | None = Field(default=None, max_length=120)
    layer_order: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    position: str | None = Field(default=None, max_length=200)
    sample_id: str | None = Field(default=None, max_length=80)
    witness: str | None = Field(default=None, max_length=200)
    source: str | None = Field(default=None, max_length=2000)
    inspection_status: Literal["unverified", "pending", "received", "failed"] = "unverified"
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("*", mode="before")
    @classmethod
    def clean_text(cls, value):
        if isinstance(value, str):
            if "\x00" in value:
                raise ValueError("无效文本")
            return value.strip() or None
        return value


def _session(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as session:
        try:
            yield session
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(409, "并发更新或编号冲突，未保存本次操作，请刷新后重试") from exc


Db = Annotated[Session, Depends(_session)]
User = Annotated[Actor, Depends(get_actor)]


def _context(s, actor, object_id, project_id, revision_id, write=False):
    obj = s.get(m.Object, object_id, with_for_update=write)
    if not obj or (project_id and project_id != obj.project_id):
        raise HTTPException(404, "项目中没有该对象")
    principal = s.get(m.Principal, actor.principal_id)
    if principal and principal.status != "active":
        raise HTTPException(403, "账号已停用")
    roles = actor.roles & ALL_ROLES
    grants = list(s.scalars(select(m.RoleAssignment).where(m.RoleAssignment.principal_id == actor.principal_id)))
    if grants:
        roles = roles.intersection(g.role_id for g in grants if g.revoked_at is None and
                                   (g.scope == "global" or g.project_id == obj.project_id))
    if not roles or (write and not roles.intersection(EDITORS)):
        raise HTTPException(403, "缺少该项目的材料登记权限")
    project = s.get(m.Project, obj.project_id)
    if revision_id is None:
        revision_id = obj.current_revision_id or s.scalar(select(m.ObjectRevision.id).where(
            m.ObjectRevision.object_id == obj.id, m.ObjectRevision.status == "candidate"
        ).order_by(m.ObjectRevision.revision_no.desc()).limit(1))
    rev = s.get(m.ObjectRevision, revision_id, with_for_update=write) if revision_id else None
    if revision_id and (not rev or rev.object_id != obj.id):
        raise HTTPException(422, "修订不属于当前对象")
    editable = bool(roles.intersection(EDITORS) and project and project.status == "active"
                    and obj.lifecycle_status in {"active", "draft"} and rev
                    and (rev.status == "candidate"
                         or (rev.status == "current" and obj.current_revision_id == rev.id)))
    if write and not editable:
        raise HTTPException(409, "项目、对象或修订已不可编辑，请重新选择有效修订")
    return obj, revision_id, editable, roles


def _samples(s, obj):
    # A chip sample can witness its constituent qubit or junction. Never offer
    # unrelated sibling samples just because their project is the same.
    ancestors = set()
    cursor = obj
    while cursor and cursor.id not in ancestors and cursor.project_id == obj.project_id:
        ancestors.add(cursor.id)
        cursor = s.get(m.Object, cursor.parent_id) if cursor.parent_id else None
    query = select(m.Sample).where(m.Sample.project_id == obj.project_id,
        m.Sample.status == "active", m.Sample.object_id.in_(ancestors)).order_by(m.Sample.serial_number)
    if _DEMO_SAMPLES:
        query = query.where(tuple_(m.Sample.id, m.Sample.serial_number).not_in(sorted(_DEMO_SAMPLES)))
    return query


def _spec(s, project_id, data):
    q = select(m.MaterialSpecification).where(
        m.MaterialSpecification.project_id == project_id, m.MaterialSpecification.spec_no == data.spec_no)
    if not data.spec_no:
        q = q.where(m.MaterialSpecification.material == data.material, m.MaterialSpecification.grade == data.grade)
    spec = s.scalar(q.order_by(m.MaterialSpecification.created_at, m.MaterialSpecification.id).limit(1))
    if spec:
        if ((data.material and data.material != spec.material) or (data.grade and data.grade != spec.grade)):
            raise HTTPException(409, "规格号已对应其他材料或牌号，请核对后使用新规格号")
        return spec
    if not data.material:
        raise HTTPException(422, "请填写材料名称，或选择本项目已有的规格号")
    spec = m.MaterialSpecification(id="MSP-" + uuid4().hex, project_id=project_id,
                                   material=data.material, spec_no=data.spec_no, grade=data.grade)
    s.add(spec)
    s.flush()
    return spec


def _process(s, project_id, data):
    if not data.process_no and not data.process:
        return None
    q = select(m.MaterialProcess).where(
        m.MaterialProcess.project_id == project_id, m.MaterialProcess.process_no == data.process_no)
    if not data.process_no:
        q = q.where(m.MaterialProcess.process == data.process)
    proc = s.scalar(q.order_by(m.MaterialProcess.created_at, m.MaterialProcess.id).limit(1))
    if proc:
        if data.process and data.process != proc.process:
            raise HTTPException(409, "该工艺号对应的工艺内容不同，请核对或另建编号")
        return proc
    if not data.process:
        raise HTTPException(422, "新工艺号需要提供工艺内容")
    proc = m.MaterialProcess(id="MPR-" + uuid4().hex, project_id=project_id,
                             process_no=data.process_no, process=data.process)
    s.add(proc)
    s.flush()
    return proc


def _batch(s, spec, batch_no):
    if not batch_no:
        return None
    batch = s.scalar(select(m.MaterialBatch).where(
        m.MaterialBatch.project_id == spec.project_id, m.MaterialBatch.spec_id == spec.id,
        m.MaterialBatch.batch_no == batch_no))
    if not batch:
        batch = m.MaterialBatch(id="MBT-" + uuid4().hex, project_id=spec.project_id,
                                spec_id=spec.id, batch_no=batch_no)
        s.add(batch)
        s.flush()
    return batch


def _values(s, obj, data):
    if data.inspection_status in {"received", "failed"} and not data.source:
        raise HTTPException(422, "登记收到检验记录或检验异常时需要来源依据")
    if data.sample_id and not s.scalar(_samples(s, obj).where(m.Sample.id == data.sample_id).with_for_update()):
        raise HTTPException(422, "须选择同一项目内本对象或其上级对象的有效样品，演示占位样品不可关联")
    spec = _spec(s, obj.project_id, data)
    proc = _process(s, obj.project_id, data)
    batch = _batch(s, spec, data.batch_no)
    return dict(spec_id=spec.id, process_id=proc.id if proc else None, batch_id=batch.id if batch else None,
                layer_order=data.layer_order, position=data.position, sample_id=data.sample_id,
                witness=data.witness, source=data.source, inspection_status=data.inspection_status, note=data.note)


def _previous(s, obj, data):
    if data.action == "add":
        if data.supersedes_id:
            raise HTTPException(422, "新增记录不能指定被更正记录")
        return None
    if not data.supersedes_id or not data.reason:
        raise HTTPException(422, "更正或撤回需指明原记录及原因")
    old = s.get(m.MaterialRecord, data.supersedes_id, with_for_update=True)
    if (not old or old.project_id != obj.project_id or old.object_id != obj.id
            or old.revision_id != data.revision_id):
        raise HTTPException(422, "原材料记录不属于当前项目、对象和修订")
    if old.action == "withdraw" or s.scalar(select(m.MaterialRecord.id).where(
            m.MaterialRecord.supersedes_id == old.id)):
        raise HTTPException(409, "原记录已被更正或撤回，请刷新")
    return old


def _payload(s, row, superseded=False):
    spec = s.get(m.MaterialSpecification, row.spec_id)
    process = s.get(m.MaterialProcess, row.process_id) if row.process_id else None
    batch = s.get(m.MaterialBatch, row.batch_id) if row.batch_id else None
    sample = s.get(m.Sample, row.sample_id) if row.sample_id else None
    status = "withdrawn" if row.action == "withdraw" else ("superseded" if superseded else "active")
    stamp = row.created_at
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return {
        **{key: getattr(row, key) for key in _FIELDS},
        "id": row.id, "project_id": row.project_id, "object_id": row.object_id,
        "revision_id": row.revision_id, "action": row.action, "status": status,
        "supersedes_id": row.supersedes_id, "reason": row.reason, "actor_id": row.actor_id,
        "created_at": stamp, "spec_no": spec.spec_no, "material": spec.material, "grade": spec.grade,
        "process_no": process.process_no if process else None, "process": process.process if process else None,
        "batch_no": batch.batch_no if batch else None, "sample_serial": sample.serial_number if sample else None,
    }


@router.get("/{object_id}/materials")
def list_materials(object_id: str, session: Db, actor: User,
                   project_id: str | None = None, revision_id: str | None = None):
    obj, rid, editable, _ = _context(session, actor, object_id, project_id, revision_id)
    pid = obj.project_id
    specs = list(session.scalars(select(m.MaterialSpecification).where(
        m.MaterialSpecification.project_id == pid).order_by(m.MaterialSpecification.material, m.MaterialSpecification.id)))
    processes = list(session.scalars(select(m.MaterialProcess).where(
        m.MaterialProcess.project_id == pid).order_by(m.MaterialProcess.created_at, m.MaterialProcess.id)))
    batches = list(session.scalars(select(m.MaterialBatch).where(
        m.MaterialBatch.project_id == pid).order_by(m.MaterialBatch.batch_no, m.MaterialBatch.id)))
    rows = list(session.scalars(select(m.MaterialRecord).where(
        m.MaterialRecord.object_id == obj.id, m.MaterialRecord.project_id == pid
    ).order_by(m.MaterialRecord.created_at.desc(), m.MaterialRecord.id.desc())))
    replaced = {r.supersedes_id for r in rows if r.supersedes_id}
    history = [_payload(session, row, row.id in replaced) for row in rows]
    items = [entry for entry in history if entry["status"] == "active" and entry["revision_id"] == rid]
    items.sort(key=lambda item: (item["layer_order"] is None, item["layer_order"] or 0, item["position"] or ""))
    return {
        "project_id": pid, "object_id": obj.id, "revision_id": rid, "can_edit": editable,
        "items": items, "history": history,
        "specifications": [{"id": r.id, "spec_no": r.spec_no, "material": r.material, "grade": r.grade} for r in specs],
        "processes": [{"id": r.id, "process_no": r.process_no, "process": r.process} for r in processes],
        "batches": [{"id": r.id, "spec_id": r.spec_id, "batch_no": r.batch_no} for r in batches],
        "samples": [{"id": r.id, "object_id": r.object_id, "serial_number": r.serial_number}
                    for r in session.scalars(_samples(session, obj))],
    }


@router.post("/{object_id}/materials", status_code=201)
def record_material(object_id: str, data: MaterialInput, session: Db, actor: User):
    obj, rid, _, roles = _context(session, actor, object_id, data.project_id, data.revision_id, write=True)
    previous = _previous(session, obj, data)
    _writer(session, actor)
    if data.action == "withdraw":
        if data.model_fields_set - {"action", "reason", "project_id", "revision_id", "supersedes_id"}:
            raise HTTPException(422, "撤回只允许指定原记录、所属修订及撤回原因")
        values = {key: getattr(previous, key) for key in _FIELDS}
    else:
        values = _values(session, obj, data)
    row = m.MaterialRecord(id="MAT-" + uuid4().hex, object_id=obj.id, project_id=obj.project_id,
        revision_id=rid, action=data.action, actor_id=actor.principal_id, reason=data.reason,
        supersedes_id=data.supersedes_id, **values)
    session.add(row)
    session.flush()
    session.add(m.AuditEvent(id="EVT-" + uuid4().hex, action="material_" + data.action,
        actor_id=actor.principal_id, actor_role="system" if not actor.authenticated else ",".join(sorted(roles))[:80],
        entity_type="material_record", entity_id=row.id, before_revision=data.supersedes_id,
        after_revision=row.id, reason=data.reason, result="success", metadata_={
            "project_id": row.project_id, "object_id": obj.id, "revision_id": rid, "spec_id": row.spec_id,
            "process_id": row.process_id, "batch_id": row.batch_id, "sample_id": row.sample_id,
            "inspection_status": row.inspection_status,
        }))
    result = _payload(session, row)
    session.commit()
    return result
