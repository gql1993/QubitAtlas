"""Append-only review rectangles anchored to the selected drawing, never its CAD companion."""
from __future__ import annotations

from datetime import timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field, StrictFloat, field_validator
from sqlalchemy import select

from . import drawing_drafts as drafts, drawing_edits as edits, models as m
from .device_solver import digest
from .drawing_drafts import Target, User

router = APIRouter(prefix="/v1/drawing-edits", tags=["Drawing review"])
ACTION = "drawing.markup"
_SHA = "^[0-9a-f]{64}$"
_Identifier = Annotated[str, Query(min_length=1, max_length=80, pattern=r"\S")]


class Markup(edits.Source):
    revision_id: str = Field(min_length=1, max_length=80)
    fingerprint: str = Field(pattern=_SHA)
    bbox: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]
    note: str = Field(min_length=1, max_length=240)

    @field_validator("bbox")
    @classmethod
    def _inside_page(cls, value):
        x, y, width, height = value
        if not (0 <= x < x + width <= 1 and 0 <= y < y + height <= 1):
            raise ValueError("批注框必须位于图内且宽高为正")
        return value

    @field_validator("note")
    @classmethod
    def _plain_text(cls, value):
        if any(not char.isprintable() and char not in "\n\r\t" for char in value):
            raise ValueError("批注内容含不可显示字符")
        return value


def _anchor(context, fingerprint):
    if context["fingerprint"] != fingerprint:
        raise HTTPException(409, "底图、关联修订或设计条件已变化，请重新识别")
    record = context["record"]
    anchor = {k: record[k] for k in ("project_id", "object_id", "drawing_id", "revision_id", "sha256", "page")}
    if record["format"] == "dwg":
        preview = record["structure"].get("preview_sha256")
        if not preview or not record["structure"].get("preview"):
            raise HTTPException(422, "DWG 暂无与原件摘要匹配的预览，无法定位批注")
        anchor["preview_sha256"] = preview
    return anchor


def _list(db, anchor):
    events = db.scalars(select(m.AuditEvent).where(
        m.AuditEvent.entity_type == "drawing_revision", m.AuditEvent.entity_id == anchor["revision_id"],
        m.AuditEvent.action == ACTION, m.AuditEvent.result == "success",
    ).order_by(m.AuditEvent.occurred_at, m.AuditEvent.id))
    items = []
    for event in events:
        meta = event.metadata_
        if not isinstance(meta, dict) or any(meta.get(k) != v for k, v in anchor.items()):
            continue
        when = event.occurred_at
        if when.tzinfo is None:  # SQLite stores our UTC timestamps without their offset.
            when = when.replace(tzinfo=timezone.utc)
        items.append(dict(id=event.id, actor_id=event.actor_id, created_at=when.isoformat(),
                          note=meta["note"], bbox=meta["bbox"]))
    return {"items": items, "sha256": anchor["sha256"]}


@router.get("/markups")
def markups(request: Request, response: Response, actor: User, project_id: _Identifier, revision_id: _Identifier,
            fingerprint: Annotated[str, Query(pattern=_SHA)], page: Annotated[int, Query(ge=1, le=10000)] = 1):
    response.headers["Cache-Control"] = "no-store"
    source = edits.Source(project_id=project_id, revision_id=revision_id, page=page)
    with request.app.state.sessions() as db:
        # _resolve authorizes project reads and rechecks that the requested revision is still active.
        context, _ = edits._resolve(db, request.app.state.storage, actor, source)
        return _list(db, _anchor(context, fingerprint))


@router.post("/markups")
def append_markup(body: Markup, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    source = edits.Source(project_id=body.project_id, revision_id=body.revision_id, page=body.page)
    context, _ = edits._load(request, actor, source, body.fingerprint)
    initial = _anchor(context, body.fingerprint)
    target = Target(project_id=source.project_id, object_id=initial["object_id"])
    with request.app.state.sessions() as db:
        # Serialize with other writers before checking the current original a second time.
        _, roles = drafts._access(db, target, actor, lock=True)
        db.get(m.Drawing, initial["drawing_id"], with_for_update=True)
        db.get(m.DrawingRevision, body.revision_id, with_for_update=True)
        current, _ = edits._resolve(db, request.app.state.storage, actor, source)
        anchor = _anchor(current, body.fingerprint)
        if initial != anchor:
            raise HTTPException(409, "底图已变化，请重新识别后批注")
        meta = dict(anchor, bbox=list(body.bbox), note=body.note)
        identifier = "EVT-MARKUP-" + digest(dict(meta, actor_id=actor.principal_id))
        if not db.get(m.AuditEvent, identifier):
            db.add(m.AuditEvent(id=identifier, actor_id=actor.principal_id,
                   actor_role=sorted(roles)[0] if actor.authenticated else "system", action=ACTION,
                   entity_type="drawing_revision", entity_id=body.revision_id, result="success",
                   metadata_=dict(meta, fingerprint=body.fingerprint)))
            db.flush()
        result = _list(db, anchor)
        db.commit()
    return result
