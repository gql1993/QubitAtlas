"""Append-only, object-revision-specific drawing prechecks. Never signs a release."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from . import models as m
from .auth import ALL_ROLES, Actor, get_actor
from .device_api import _writer


ENTITY = "object_drawing_precheck"
PATH = "/v1/objects/{object_id}/drawing-checks"
EDITORS = {"admin", "architect", "chip_designer", "sim_engineer", "test_engineer"}
Identifier = Annotated[str, Field(min_length=1, max_length=80)]


class Precheck(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: Identifier
    revision_id: Identifier
    check_id: str = Field(pattern=r"^CK-[0-9]{2}$")
    result: Literal["pass", "fail", "missing", "na"]
    note: str = Field(min_length=1, max_length=2000)
    previous_id: Identifier | None

    @field_validator("*")
    @classmethod
    def valid_text(cls, value):
        if value is not None and "\x00" in value:
            raise ValueError("无效文本")
        return value


def _db(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as session:
        try:
            yield session
        except (IntegrityError, OperationalError) as exc:
            session.rollback()
            if isinstance(exc, OperationalError) and not any(
                item in str(exc.orig).lower() for item in ("locked", "busy", "deadlock", "serialize")
            ):
                raise
            raise HTTPException(409, "并发更新，未保存本次检查，请刷新后核对") from exc


Db = Annotated[Session, Depends(_db)]
User = Annotated[Actor, Depends(get_actor)]


def _context(db, actor, project_id, object_id, revision_id, write=False):
    # SQLite ignores SELECT FOR UPDATE. Reserve the write transaction before
    # reading the current revision, grant and predecessor in that dialect.
    if write and db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    obj = db.get(m.Object, object_id, with_for_update=write)
    if not obj or obj.project_id != project_id:
        raise HTTPException(404, "项目中没有该对象")
    principal = db.get(m.Principal, actor.principal_id)
    if principal and principal.status != "active":
        raise HTTPException(403, "账号已停用")
    roles = actor.roles & ALL_ROLES
    assignments = db.scalars(select(m.RoleAssignment).where(
        m.RoleAssignment.principal_id == actor.principal_id)).all()
    if assignments:
        roles = roles.intersection(a.role_id for a in assignments if not a.revoked_at
                                   and (a.scope == "global" or a.project_id == project_id))
    if not roles or (write and not roles.intersection(EDITORS)):
        raise HTTPException(403, "缺少该项目的出图预审权限")
    project = db.get(m.Project, project_id)
    config = db.get(m.Configuration, obj.configuration_id)
    if write and revision_id != obj.current_revision_id:
        raise HTTPException(409, "对象当前修订已变更，请刷新后重新预审")
    target = revision_id or obj.current_revision_id
    rev = db.get(m.ObjectRevision, target, with_for_update=write) if target else None
    if target and (not rev or rev.object_id != obj.id):
        raise HTTPException(404, "该修订不属于当前对象")
    editable = bool(roles.intersection(EDITORS) and project and project.status == "active"
                    and config and config.project_id == project_id and config.status == "active"
                    and obj.lifecycle_status in {"active", "draft"} and rev
                    and rev.status == "current" and rev.id == obj.current_revision_id)
    if write and not editable:
        raise HTTPException(409, "仅在用项目、可编辑配置和对象的当前修订可登记预审")
    return obj, rev, editable


def _utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _record(review, check):
    return {
        "id": review.id, "revision_id": review.entity_id, "check_id": check.check_code,
        "actor_id": review.reviewer, "created_at": _utc(review.created_at), "note": review.note,
        "result": check.details["reported_result"], "previous_id": review.checks["previous_id"],
        "definition": review.checks["definition"], "checklist_sha256": review.checks["checklist_sha256"],
        "guide_version": review.checks["guide_version"], "configuration_id": review.checks["configuration_id"],
    }


def _records(db, revision_id, code=None):
    statement = (select(m.ReviewRecord, m.CheckItem)
                 .join(m.CheckItem, m.CheckItem.review_id == m.ReviewRecord.id)
                 .where(m.ReviewRecord.entity_type == ENTITY, m.ReviewRecord.entity_id == revision_id)
                 .order_by(m.ReviewRecord.created_at.desc(), m.ReviewRecord.id.desc()))
    if code:
        statement = statement.where(m.CheckItem.check_code == code).limit(1)
    return [_record(*pair) for pair in db.execute(statement)]


def _append(db, actor, obj, rev, payload, version, digest, definition):
    previous = _records(db, rev.id, payload.check_id)
    if payload.previous_id != (previous[0]["id"] if previous else None):
        raise HTTPException(409, "本项已有更新，请刷新后核对最新依据")
    now = datetime.now(timezone.utc)
    if previous:
        now = max(now, previous[0]["created_at"] + timedelta(microseconds=1))
    # A single possible successor per revision, check and predecessor also
    # enforces the concurrency invariant at the database primary key.
    key = json.dumps([obj.project_id, obj.id, rev.id, payload.check_id, payload.previous_id])
    rid = "DPC-" + sha256(key.encode()).hexdigest()
    _writer(db, actor)
    meta = {"object_id": obj.id, "project_id": obj.project_id, "configuration_id": obj.configuration_id,
            "previous_id": payload.previous_id, "guide_version": version, "checklist_sha256": digest,
            "precheck_only": True}
    # ReviewRecord's decision enum has no annotation. Use the non-approval
    # disposition "return" in a distinct entity namespace for every result.
    review = m.ReviewRecord(id=rid, entity_type=ENTITY, entity_id=rev.id, decision="return",
                            reviewer=actor.principal_id, checks={**meta, "definition": definition},
                            note=payload.note, created_at=now)
    db.add(review)
    db.flush()
    # A missing item cannot pass. Preserve the submitted four-state outcome
    # separately from the legacy three-state CheckItem constraint.
    check = m.CheckItem(id="CHK-" + uuid4().hex, review_id=rid, check_code=payload.check_id, created_at=now,
                        result="fail" if payload.result == "missing" else payload.result,
                        details={"reported_result": payload.result, "precheck_only": True})
    db.add(check)
    db.add(m.AuditEvent(
        id="EVT-" + uuid4().hex, occurred_at=now, actor_id=actor.principal_id,
        actor_role=",".join(sorted(actor.roles))[:80] if actor.authenticated else "system",
        action="record_drawing_precheck", entity_type=ENTITY, entity_id=rev.id,
        metadata_={**meta, "review_id": rid, "check_id": payload.check_id, "reported_result": payload.result},
    ))
    db.commit()
    return _record(review, check)


def register(router, checklist):
    """The guide provides its pinned form-08 loader; prechecks do not import its router."""
    @router.get(PATH)
    def get_prechecks(object_id: str, project_id: Annotated[str, Query(min_length=1, max_length=80)],
                      db: Db, actor: User, revision_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None):
        _, rev, editable = _context(db, actor, project_id, object_id, revision_id)
        history = _records(db, rev.id) if rev else []
        latest = {}
        for entry in history:
            latest.setdefault(entry["check_id"], entry)
        try:
            checklist()
            available = True
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            available = False
        return {"revision_id": rev.id if rev else None, "can_edit": editable and available,
                "checklist_available": available, "items": list(latest.values()), "history": history}

    @router.post(PATH, status_code=201)
    def add_precheck(object_id: str, payload: Precheck, db: Db, actor: User):
        obj, rev, _ = _context(db, actor, payload.project_id, object_id, payload.revision_id, write=True)
        version, digest, definitions = checklist()
        definition = next((row for row in definitions if row["id"] == payload.check_id), None)
        if not definition:
            raise HTTPException(422, "检查编号未列入当前规范表单 08")
        return _append(db, actor, obj, rev, payload, version, digest, definition)
