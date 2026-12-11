"""Versioned port contracts and connections pinned to exact revisions."""

from __future__ import annotations

import math
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import InterfaceConnection, InternalTransfer, ObjectNode, Port, PortReview, PortRevision


router = APIRouter(prefix="/api", tags=["interfaces"])


def _db(request: Request):
    with request.app.state.sessions() as session:
        yield session


class PortCreate(BaseModel):
    id: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    object_id: str
    direction: Literal["input", "output", "bidirectional"]
    medium: str = Field(min_length=1, max_length=80)
    quantity: str = Field(min_length=1, max_length=80)
    unit: str = Field(min_length=1, max_length=40)
    reference_plane: str = Field(min_length=1, max_length=200)
    temperature_min_k: float | None = None
    temperature_max_k: float | None = None
    notes: str = Field(default="", max_length=2000)


class PortRevisionCreate(BaseModel):
    direction: Literal["input", "output", "bidirectional"]
    medium: str = Field(min_length=1, max_length=80)
    quantity: str = Field(min_length=1, max_length=80)
    unit: str = Field(min_length=1, max_length=40)
    reference_plane: str = Field(min_length=1, max_length=200)
    temperature_min_k: float | None = None
    temperature_max_k: float | None = None
    notes: str = Field(default="", max_length=2000)


class PortReviewCreate(BaseModel):
    decision: Literal["accept", "reject"]
    reviewer: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class ConnectionCreate(BaseModel):
    id: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    from_port_revision_id: str
    to_port_revision_id: str
    note: str = Field(default="", max_length=2000)


class TransferCreate(BaseModel):
    id: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    from_port_revision_id: str
    to_port_revision_id: str
    model_kind: Literal["attenuation_db", "gain_db", "delay_ns", "mapping"]
    value: float | None = None
    uncertainty: float | None = None
    note: str = Field(default="", max_length=2000)


class PortOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    object_id: str
    current_revision_id: str | None
    candidate_revision_id: str | None


class RevisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    port_id: str
    parent_revision_id: str | None
    direction: str
    medium: str
    quantity: str
    unit: str
    reference_plane: str
    temperature_min_k: float | None
    temperature_max_k: float | None
    notes: str
    status: str


def _revision(session: Session, port: Port, payload: PortCreate | PortRevisionCreate) -> PortRevision:
    if port.candidate_revision_id:
        raise HTTPException(status_code=409, detail="review current candidate before a new revision")
    for field in ("medium", "quantity", "unit", "reference_plane"):
        if not getattr(payload, field).strip():
            raise HTTPException(status_code=422, detail=f"{field} is required")
    lo, hi = payload.temperature_min_k, payload.temperature_max_k
    if any(value is not None and (not math.isfinite(value) or value < 0) for value in (lo, hi)):
        raise HTTPException(status_code=422, detail="temperature bounds must be finite and nonnegative")
    if lo is not None and hi is not None and lo > hi:
        raise HTTPException(status_code=422, detail="temperature minimum exceeds maximum")
    parent_revision_id = port.current_revision_id or session.scalar(
        select(PortRevision.id).where(PortRevision.port_id == port.id)
        .order_by(PortRevision.created_at.desc(), PortRevision.id.desc()).limit(1)
    )
    item = PortRevision(
        id="PRTREV-" + uuid4().hex[:12], port_id=port.id,
        parent_revision_id=parent_revision_id,
        direction=payload.direction, medium=payload.medium.strip(),
        quantity=payload.quantity.strip(), unit=payload.unit.strip(),
        reference_plane=payload.reference_plane.strip(),
        temperature_min_k=lo, temperature_max_k=hi,
        notes=payload.notes.strip(), status="candidate_unverified",
    )
    session.add(item)
    port.candidate_revision_id = item.id
    session.commit()
    session.refresh(item)
    return item


@router.get("/interfaces")
def interfaces(session: Session = Depends(_db)):
    ports = session.scalars(select(Port).order_by(Port.id)).all()
    revisions = session.scalars(select(PortRevision).order_by(PortRevision.created_at, PortRevision.id)).all()
    reviews = session.scalars(select(PortReview).order_by(PortReview.created_at, PortReview.id)).all()
    connections = session.scalars(select(InterfaceConnection).order_by(InterfaceConnection.id)).all()
    transfers = session.scalars(select(InternalTransfer).order_by(InternalTransfer.id)).all()
    heads = {port.id: port for port in ports}
    revs = {rev.id: rev for rev in revisions}
    return {
        "ports": [PortOut.model_validate(item) for item in ports],
        "revisions": [RevisionOut.model_validate(item) for item in revisions],
        "reviews": [
            {"id": item.id, "revision_id": item.revision_id,
             "decision": item.decision, "reviewer": item.reviewer,
             "note": item.note, "created_at": item.created_at}
            for item in reviews
        ],
        "connections": [
            {
                "id": item.id,
                "from_port_revision_id": item.from_port_revision_id,
                "to_port_revision_id": item.to_port_revision_id,
                "status": item.status,
                "note": item.note,
                "stale": (
                    heads[revs[item.from_port_revision_id].port_id].current_revision_id != item.from_port_revision_id
                    or heads[revs[item.to_port_revision_id].port_id].current_revision_id != item.to_port_revision_id
                ),
            }
            for item in connections
        ],
        "transfers": [
            {"id": item.id, "from_port_revision_id": item.from_port_revision_id,
             "to_port_revision_id": item.to_port_revision_id,
             "model_kind": item.model_kind, "value": item.value,
             "uncertainty": item.uncertainty, "status": item.status,
             "note": item.note,
             "stale": (
                 heads[revs[item.from_port_revision_id].port_id].current_revision_id != item.from_port_revision_id
                 or heads[revs[item.to_port_revision_id].port_id].current_revision_id != item.to_port_revision_id
             )}
            for item in transfers
        ],
    }


@router.post("/ports", response_model=RevisionOut, status_code=201)
def create_port(payload: PortCreate, session: Session = Depends(_db)):
    if session.get(Port, payload.id):
        raise HTTPException(status_code=409, detail="port ID already exists")
    if session.get(ObjectNode, payload.object_id) is None:
        raise HTTPException(status_code=422, detail="unknown object_id")
    port = Port(id=payload.id, object_id=payload.object_id)
    session.add(port)
    session.flush()
    return RevisionOut.model_validate(_revision(session, port, payload))


@router.post("/ports/{port_id}/revisions", response_model=RevisionOut, status_code=201)
def create_port_revision(port_id: str, payload: PortRevisionCreate, session: Session = Depends(_db)):
    port = session.get(Port, port_id)
    if port is None:
        raise HTTPException(status_code=404, detail="port not found")
    return RevisionOut.model_validate(_revision(session, port, payload))


@router.post("/ports/{port_id}/revisions/{revision_id}/review", status_code=201)
def review_port(
    port_id: str, revision_id: str, payload: PortReviewCreate,
    session: Session = Depends(_db),
):
    port = session.get(Port, port_id)
    revision = session.get(PortRevision, revision_id)
    if port is None or revision is None or revision.port_id != port_id:
        raise HTTPException(status_code=404, detail="port revision not found")
    if port.candidate_revision_id != revision_id or revision.status != "candidate_unverified":
        raise HTTPException(status_code=409, detail="revision is not active candidate")
    reviewer = payload.reviewer.strip()
    if not reviewer:
        raise HTTPException(status_code=422, detail="reviewer is required")
    review = PortReview(
        id="PRTRVW-" + uuid4().hex[:12], revision_id=revision_id,
        decision=payload.decision, reviewer=reviewer, note=payload.note.strip(),
    )
    session.add(review)
    revision.status = "reviewed" if payload.decision == "accept" else "rejected"
    port.candidate_revision_id = None
    if payload.decision == "accept":
        port.current_revision_id = revision_id
    session.commit()
    return {"id": review.id, "decision": review.decision, "revision_id": revision_id,
            "current_revision_id": port.current_revision_id}


@router.post("/interface-connections", status_code=201)
def create_connection(payload: ConnectionCreate, session: Session = Depends(_db)):
    if session.get(InterfaceConnection, payload.id):
        raise HTTPException(status_code=409, detail="connection ID already exists")
    source = session.get(PortRevision, payload.from_port_revision_id)
    target = session.get(PortRevision, payload.to_port_revision_id)
    if source is None or target is None:
        raise HTTPException(status_code=422, detail="unknown port revision")
    source_port = session.get(Port, source.port_id)
    target_port = session.get(Port, target.port_id)
    if source_port.current_revision_id != source.id or target_port.current_revision_id != target.id:
        raise HTTPException(status_code=422, detail="connection requires current reviewed revisions")
    if source_port.object_id == target_port.object_id:
        raise HTTPException(status_code=422, detail="use internal transfer for ports on one object")
    if source.direction not in {"output", "bidirectional"} or target.direction not in {"input", "bidirectional"}:
        raise HTTPException(status_code=422, detail="port directions do not connect")
    if (source.medium != target.medium or source.quantity != target.quantity
            or source.unit != target.unit):
        raise HTTPException(status_code=422, detail="medium, quantity or unit mismatch")
    item = InterfaceConnection(
        id=payload.id, from_port_revision_id=source.id,
        to_port_revision_id=target.id, status="recorded_unverified", note=payload.note.strip(),
    )
    session.add(item)
    session.commit()
    return {"id": item.id, "from_port_revision_id": source.id,
            "to_port_revision_id": target.id, "status": item.status, "stale": False}


@router.post("/internal-transfers", status_code=201)
def create_transfer(payload: TransferCreate, session: Session = Depends(_db)):
    if session.get(InternalTransfer, payload.id):
        raise HTTPException(status_code=409, detail="transfer ID already exists")
    source = session.get(PortRevision, payload.from_port_revision_id)
    target = session.get(PortRevision, payload.to_port_revision_id)
    if source is None or target is None:
        raise HTTPException(status_code=422, detail="unknown port revision")
    source_port = session.get(Port, source.port_id)
    target_port = session.get(Port, target.port_id)
    if source_port.current_revision_id != source.id or target_port.current_revision_id != target.id:
        raise HTTPException(status_code=422, detail="transfer requires current reviewed revisions")
    if source_port.object_id != target_port.object_id or source.id == target.id:
        raise HTTPException(status_code=422, detail="internal transfer requires two ports on one object")
    if source.direction not in {"input", "bidirectional"} or target.direction not in {"output", "bidirectional"}:
        raise HTTPException(status_code=422, detail="transfer directions must be input to output")
    if payload.model_kind != "mapping" and (source.quantity != target.quantity or source.unit != target.unit):
        raise HTTPException(status_code=422, detail="transfer quantities or units do not match")
    if payload.model_kind != "mapping" and (payload.value is None or not math.isfinite(payload.value)):
        raise HTTPException(status_code=422, detail="numeric transfer requires finite value")
    if payload.uncertainty is not None and (not math.isfinite(payload.uncertainty) or payload.uncertainty < 0):
        raise HTTPException(status_code=422, detail="uncertainty must be finite and nonnegative")
    item = InternalTransfer(
        id=payload.id, from_port_revision_id=source.id,
        to_port_revision_id=target.id, model_kind=payload.model_kind,
        value=payload.value, uncertainty=payload.uncertainty,
        status="recorded_unverified", note=payload.note.strip(),
    )
    session.add(item)
    session.commit()
    return {"id": item.id, "from_port_revision_id": source.id,
            "to_port_revision_id": target.id, "model_kind": item.model_kind,
            "value": item.value, "uncertainty": item.uncertainty,
            "status": item.status, "stale": False}
