"""Persistence models for the first engineering vertical slice."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ObjectNode(Base):
    __tablename__ = "object_nodes"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("object_nodes.id"), nullable=True
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(80), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PortConnection(Base):
    __tablename__ = "port_connections"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    from_object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    to_object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    from_port: Mapped[str] = mapped_column(String(120), nullable=False)
    to_port: Mapped[str] = mapped_column(String(120), nullable=False)
    medium: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(80), nullable=False)


class ModelDelivery(Base):
    __tablename__ = "model_deliveries"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    from_object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    to_object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    output: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(80), nullable=False)


class Artifact(Base):
    __tablename__ = "artifacts"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Drawing(Base):
    __tablename__ = "drawings"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    number: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    source_hint: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(80), nullable=False, default="draft")
    tool_route: Mapped[str] = mapped_column(String(120), nullable=False)
    current_revision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    candidate_revision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class DrawingChange(Base):
    __tablename__ = "drawing_changes"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    drawing_id: Mapped[str] = mapped_column(ForeignKey("drawings.id"))
    base_revision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    scope: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(80), nullable=False, default="awaiting_delivery"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class DrawingRevision(Base):
    __tablename__ = "drawing_revisions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    drawing_id: Mapped[str] = mapped_column(ForeignKey("drawings.id"))
    parent_revision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    change_id: Mapped[str | None] = mapped_column(
        ForeignKey("drawing_changes.id"), nullable=True
    )
    source_revision: Mapped[str] = mapped_column(String(120), nullable=False)
    artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(80), nullable=False, default="candidate_unverified"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class RevisionReview(Base):
    __tablename__ = "revision_reviews"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("drawing_revisions.id"))
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(120), nullable=False)
    checks: Mapped[dict] = mapped_column(JSON, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class SimulationRun(Base):
    __tablename__ = "simulation_runs"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSON, nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Sample(Base):
    __tablename__ = "samples"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    serial_number: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Measurement(Base):
    __tablename__ = "measurements"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    sample_id: Mapped[str] = mapped_column(ForeignKey("samples.id"))
    object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"))
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    measured_at: Mapped[str] = mapped_column(String(40), nullable=False)
    temperature_k: Mapped[float] = mapped_column(nullable=False)
    power_dbm: Mapped[float | None] = mapped_column(nullable=True)
    reference_plane: Mapped[str] = mapped_column(String(200), nullable=False)
    artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    drawing_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("drawing_revisions.id"), nullable=True
    )
    simulation_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("simulation_runs.id"), nullable=True
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Port(Base):
    __tablename__ = "ports"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    object_id: Mapped[str] = mapped_column(ForeignKey("object_nodes.id"), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    candidate_revision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class PortRevision(Base):
    __tablename__ = "port_revisions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    port_id: Mapped[str] = mapped_column(ForeignKey("ports.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)
    medium: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[str] = mapped_column(String(80), nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_plane: Mapped[str] = mapped_column(String(200), nullable=False)
    temperature_min_k: Mapped[float | None] = mapped_column(nullable=True)
    temperature_max_k: Mapped[float | None] = mapped_column(nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class PortReview(Base):
    __tablename__ = "port_reviews"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("port_revisions.id"), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class InterfaceConnection(Base):
    __tablename__ = "interface_connections"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    from_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    to_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class InternalTransfer(Base):
    __tablename__ = "internal_transfers"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    from_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    to_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    model_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float | None] = mapped_column(nullable=True)
    uncertainty: Mapped[float | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
