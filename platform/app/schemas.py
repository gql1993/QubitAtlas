"""Request and response contracts shared with the web client."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DrawingKind = Literal[
    "chip_layout", "junction_process", "test_timing", "measurement_diagram",
    "package", "control", "facility", "other",
]


class DrawingCreate(BaseModel):
    number: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    kind: DrawingKind
    object_id: str


class NodeCreate(BaseModel):
    id: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    parent_id: str
    name: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=2000)


class ChangeCreate(BaseModel):
    scope: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=2000)


class ReviewCreate(BaseModel):
    decision: Literal["accept", "reject"]
    reviewer: str = Field(min_length=1, max_length=120)
    checks: dict[str, bool]
    note: str = Field(default="", max_length=2000)


class SimulationCreate(BaseModel):
    kind: Literal["transmon", "rabi"]
    object_id: str
    parameters: dict[str, float | int]


class SampleCreate(BaseModel):
    id: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    object_id: str
    serial_number: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=2000)


class SampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    object_id: str
    serial_number: str
    notes: str
    created_at: datetime


class MeasurementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sample_id: str
    object_id: str
    kind: str
    measured_at: str
    temperature_k: float
    power_dbm: float | None
    reference_plane: str
    artifact_sha: str
    filename: str
    drawing_revision_id: str | None
    simulation_run_id: str | None
    notes: str
    created_at: datetime


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    parent_id: str | None
    level: int
    kind: str
    name: str
    status: str
    summary: str


class ConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    from_object_id: str
    to_object_id: str
    from_port: str
    to_port: str
    medium: str
    status: str


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    from_object_id: str
    to_object_id: str
    output: str
    input: str
    condition: str
    status: str


class DrawingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    number: str
    title: str
    kind: str
    object_id: str
    source_hint: str
    status: str
    tool_route: str
    current_revision: str | None
    candidate_revision: str | None
    created_at: datetime


class ChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    drawing_id: str
    base_revision_id: str | None
    scope: str
    reason: str
    route: str
    status: str
    created_at: datetime


class RevisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    drawing_id: str
    parent_revision_id: str | None
    change_id: str | None
    source_revision: str
    artifact_sha: str
    filename: str
    notes: str
    status: str
    created_at: datetime


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    revision_id: str
    decision: str
    reviewer: str
    checks: dict[str, bool]
    note: str
    created_at: datetime


class SimulationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    object_id: str
    kind: str
    parameters: dict
    input_sha256: str
    status: str
    result: dict | None
    error: str | None
    created_at: datetime
    completed_at: datetime | None
