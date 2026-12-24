"""Minimal /v1 API for the V0.2 target schema.

The first slice exposes change requests and the impact engine. It deliberately
uses a separate FastAPI app so the existing MVP API in ``app.main`` keeps
working while the target endpoints are introduced.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.compute import run_rabi, run_transmon
from app.storage import ArtifactStore, StoredUpload

from . import models as m
from .auth import (
    Actor,
    IdentityBackendUnavailable,
    InvalidCredentials,
    authenticate,
    get_actor,
    issue_token,
    require_roles,
    token_ttl_seconds,
)
from .cad import (
    CadAdapterUnavailable,
    CadExecutionError,
    cad_adapter_payload,
    get_cad_adapter,
)
from .db import create_engine_for_url, create_schema, make_session_factory
from .device_api import Archive, Contributor, router as device_router
from . import retirement, study_jobs
from .cad_trials import register_cad_trials
from .device_concept import referenced_pages
from .drc import check_gds
from .drawing_sheets import drawing_sheets
from .drawing_guide import router as guide_router
from .drawing_drafts import register_drafts, SOURCE as CAD_DRAFT_SOURCE, EDIT_SOURCE as CAD_EDIT_SOURCE
from .draft_klayout import router as draft_klayout_router
from .material_api import router as material_router
from .object_dossier import router as dossier_router
from .impact import calculate_impact, load_impact_items
from .inspect import inspect_file, inspect_gds_port_shapes
from .measurement_import import demo_label, demo_measurement
from .preview import (
    dwg_evidence,
    pdf_page_count,
    preview_placeholder_svg,
    render_dxf_svg,
    render_pdf_png,
)
from .rabi_api import router as rabi_router
from .seed import DEFAULT_FIXTURE, DUMMY_SHA, ensure_reference, load_fixture


ChangeType = Literal[
    "drawing", "parameter", "design_delivery", "requirement", "test_timing", "other"
]


class ChangeCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    change_type: ChangeType
    entity_type: str = Field(min_length=1, max_length=60)
    entity_id: str = Field(min_length=1, max_length=80)
    base_revision_id: str | None = Field(default=None, max_length=80)
    scope: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=4000)
    affected_refs: list[dict[str, Any]] | None = None


class ChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    change_type: str
    entity_type: str
    entity_id: str
    base_revision_id: str | None
    scope: str
    reason: str
    status: str
    created_at: datetime


class ChangeListOut(BaseModel):
    items: list[ChangeOut]


class ImpactRequest(BaseModel):
    field_diff: dict[str, Any] = Field(default_factory=dict)


class ImpactConfirmRequest(BaseModel):
    note: str = Field(default="", max_length=4000)


class ImpactOverrideRequest(BaseModel):
    classification: Literal["recompute", "review", "valid"]
    note: str = Field(min_length=1, max_length=2000)


class DrawingCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    number: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    kind: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    tool_route: str = Field(default="external", max_length=120)


class DrawingReviewRequest(BaseModel):
    decision: Literal["accept", "reject"]
    checks: dict[str, bool] = Field(default_factory=dict)
    reviewer: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)


class DrawingChangeCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    drawing_id: str = Field(min_length=1, max_length=80)
    base_revision_id: str | None = Field(default=None, max_length=80)
    scope: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=4000)


class BaselineItemCreate(BaseModel):
    entity_type: str = Field(min_length=1, max_length=60)
    entity_id: str = Field(min_length=1, max_length=80)
    revision_id: str = Field(min_length=1, max_length=80)
    artifact_sha: str | None = Field(default=None, max_length=64)
    role: str | None = Field(default=None, max_length=60)


class BaselineCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    configuration_id: str = Field(min_length=1, max_length=80)
    state: Literal["design", "manufacturing", "test"]
    note: str = Field(default="", max_length=2000)
    items: list[BaselineItemCreate] = Field(default_factory=list)


class ReleaseCreate(BaseModel):
    drawing_id: str = Field(min_length=1, max_length=80)
    source_revision_id: str = Field(min_length=1, max_length=80)
    input_baseline_id: str = Field(min_length=1, max_length=80)
    tool_id: str | None = Field(default=None, max_length=80)
    tool_version: str | None = Field(default=None, max_length=80)


class ReleaseWithdrawRequest(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


class ObjectCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    parent_id: str | None = Field(default=None, max_length=80)
    kind: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    configuration_id: str = Field(min_length=1, max_length=80)
    definition_id: str | None = Field(default=None, max_length=80)
    summary: str = Field(default="", max_length=2000)


class ObjectDefinitionCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(min_length=1, max_length=80)
    attributes: dict[str, Any] = Field(default_factory=dict)


class ObjectRevisionCreate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    summary: str = Field(default="", max_length=2000)
    attributes: dict[str, Any] = Field(default_factory=dict)
    effective_condition: dict[str, Any] | None = None


class SimpleReviewRequest(BaseModel):
    decision: Literal["accept", "reject"]
    reviewer: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=512)


class PortCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    direction: Literal["input", "output", "bidirectional"]
    medium: str = Field(min_length=1, max_length=80)
    quantity: str = Field(min_length=1, max_length=80)
    unit: str = Field(min_length=1, max_length=40)
    reference_plane: str = Field(min_length=1, max_length=200)
    temperature_min_k: float | None = None
    temperature_max_k: float | None = None
    power_min_dbm: float | None = None
    power_max_dbm: float | None = None
    impedance_ohm: float | None = None
    frequency_min_hz: float | None = None
    frequency_max_hz: float | None = None
    notes: str = Field(default="", max_length=2000)


class PortRevisionCreate(BaseModel):
    direction: Literal["input", "output", "bidirectional"]
    medium: str = Field(min_length=1, max_length=80)
    quantity: str = Field(min_length=1, max_length=80)
    unit: str = Field(min_length=1, max_length=40)
    reference_plane: str = Field(min_length=1, max_length=200)
    temperature_min_k: float | None = None
    temperature_max_k: float | None = None
    power_min_dbm: float | None = None
    power_max_dbm: float | None = None
    impedance_ohm: float | None = None
    frequency_min_hz: float | None = None
    frequency_max_hz: float | None = None
    notes: str = Field(default="", max_length=2000)


class ConnectionCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    from_port_revision_id: str = Field(min_length=1, max_length=80)
    to_port_revision_id: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=2000)


class TransferCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    from_port_revision_id: str = Field(min_length=1, max_length=80)
    to_port_revision_id: str = Field(min_length=1, max_length=80)
    model_kind: Literal["attenuation_db", "gain_db", "delay_ns", "mapping"]
    value: float | None = None
    uncertainty: float | None = None
    model_version: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)


class ModelContractCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    owner_object_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    conditions: dict[str, Any] | None = None
    uncertainty: dict[str, Any] | None = None
    solver_method: str | None = Field(default=None, max_length=120)
    calibration_status: Literal["uncalibrated", "partial", "calibrated"] = "uncalibrated"


class ModelContractRevisionCreate(BaseModel):
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    conditions: dict[str, Any] | None = None
    uncertainty: dict[str, Any] | None = None
    solver_method: str | None = Field(default=None, max_length=120)
    calibration_status: Literal["uncalibrated", "partial", "calibrated"] = "uncalibrated"


class TestRecipeCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(min_length=1, max_length=60)
    content: dict[str, Any] = Field(default_factory=dict)
    drawing_revision_id: str | None = Field(default=None, max_length=80)


class TestRecipeRevisionCreate(BaseModel):
    content: dict[str, Any] = Field(default_factory=dict)
    drawing_revision_id: str | None = Field(default=None, max_length=80)


class DeliveryEdgeCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    from_contract_revision_id: str = Field(min_length=1, max_length=80)
    to_contract_revision_id: str = Field(min_length=1, max_length=80)
    condition: dict[str, Any] | None = None


class DesignDeliveryCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    tool_id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=200)


class DeliveryValidationRequest(BaseModel):
    decision: Literal["accept", "reject"]
    checks: dict[str, Literal["pass", "fail", "na"]] = Field(default_factory=dict)
    reviewer: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)


class DrcRule(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    type: Literal[
        "min_area",
        "min_width",
        "min_space",
        "min_enclosure",
        "via_enclosure",
        "min_via_count",
        "min_via_per_metal",
        "min_hole",
        "min_hole_space",
        "antenna_ratio",
        "min_density",
        "max_density",
    ]
    value: float
    layers: list[list[int]] = Field(default_factory=list)
    other_layers: list[list[int]] = Field(default_factory=list)
    window: float | None = None
    step: float | None = None


class DrcCheckRequest(BaseModel):
    rules: list[DrcRule] = Field(default_factory=list)


class ToolManifestCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=80)
    environment: str | None = Field(default=None, max_length=2000)
    license: str | None = Field(default=None, max_length=2000)
    capabilities: list[str] = Field(default_factory=list)
    input_schema: str = Field(min_length=1, max_length=120)
    output_schema: str = Field(min_length=1, max_length=120)
    error_codes: list[str] = Field(default_factory=list)
    owner: str | None = Field(default=None, max_length=120)


class JobCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    type: Literal["cad_pdf", "simulation", "parse", "report"]
    tool_id: str | None = Field(default=None, max_length=80)
    input_baseline_id: str | None = Field(default=None, max_length=80)
    input_sha256: str | None = Field(default=None, max_length=64)
    parameters: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=128)


class JobCompleteRequest(BaseModel):
    log_artifact_sha: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=2000)


class JobFailRequest(BaseModel):
    error_code: str = Field(min_length=1, max_length=80)
    error_message: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)


class JobBlockRequest(BaseModel):
    error_code: str = Field(default="TOOL_BLOCKED", max_length=80)
    error_message: str = Field(default="", max_length=2000)


class SimulationRunCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    kind: Literal["transmon", "rabi"]
    parameters: dict[str, Any] = Field(default_factory=dict)
    contract_revision_id: str | None = Field(default=None, max_length=80)
    mode: Literal["sync", "job"] = "sync"
    idempotency_key: str | None = Field(default=None, max_length=128)


class BenchmarkCaseCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    model_kind: Literal["transmon", "rabi"]
    inputs: dict[str, Any] = Field(default_factory=dict)
    reference_outputs: dict[str, float] = Field(default_factory=dict)
    tolerance: dict[str, float] = Field(default_factory=dict)
    tool_id: str | None = Field(default=None, max_length=80)
    tool_version: str | None = Field(default=None, max_length=80)


class BenchmarkRunRequest(BaseModel):
    simulation_run_id: str | None = Field(default=None, max_length=80)


class ParameterCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    symbol: str = Field(min_length=1, max_length=80)
    canonical_name: str = Field(min_length=1, max_length=120)
    dimension: str = Field(min_length=1, max_length=40)
    canonical_unit: str = Field(min_length=1, max_length=40)
    definition: str | None = Field(default=None, max_length=4000)
    source_ref: str | None = Field(default=None, max_length=4000)
    applicable_condition: dict[str, Any] | None = None
    adjudication_status: Literal["pending", "confirmed", "conflict", "retired"] = "pending"


class ParameterAdjudicateRequest(BaseModel):
    status: Literal["confirmed", "conflict", "retired"]
    note: str = Field(default="", max_length=2000)


class SampleCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    serial_number: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=2000)


class FitCreate(BaseModel):
    model_kind: str = Field(min_length=1, max_length=60)
    parameters: dict[str, Any] = Field(default_factory=dict)
    units: dict[str, Any] = Field(default_factory=dict)
    uncertainty: dict[str, Any] | None = None
    artifact_sha: str | None = Field(default=None, max_length=64)
    parent_fit_id: str | None = Field(default=None, max_length=80)


class CalibrationCreate(BaseModel):
    target_object_id: str = Field(min_length=1, max_length=80)
    parameter_id: str = Field(min_length=1, max_length=80)
    fit_id: str | None = Field(default=None, max_length=80)
    previous_value: float | None = None
    new_value: float
    unit: str = Field(min_length=1, max_length=40)
    condition: dict[str, Any] | None = None


class ComparisonMapping(BaseModel):
    temperature_offset_k: float = 0.0
    power_offset_db: float = 0.0
    flux_offset_phi0: float = 0.0
    reference_plane: str | None = Field(default=None, max_length=200)


class MeasurementConditionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    value: float
    unit: str | None = Field(default=None, max_length=40)
    source: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)


class RequirementCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    owner_object_id: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    source_ref: str | None = Field(default=None, max_length=4000)


class RequirementRevisionCreate(BaseModel):
    target_value: float | None = None
    target_min: float | None = None
    target_max: float | None = None
    unit: str = Field(min_length=1, max_length=40)
    condition: dict[str, Any] | None = None
    acceptance_rule: str | None = Field(default=None, max_length=4000)
    source_page: str | None = Field(default=None, max_length=120)


class AllocationCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)
    allocation_type: Literal["target", "derived", "verification"] = "target"
    condition: dict[str, Any] | None = None


class ConfigurationCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    project_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    state: Literal["design", "manufacturing", "test"]


class BomItemCreate(BaseModel):
    id: str | None = Field(default=None, max_length=80)
    configuration_id: str = Field(min_length=1, max_length=80)
    parent_object_id: str = Field(min_length=1, max_length=80)
    child_object_id: str = Field(min_length=1, max_length=80)
    quantity: float
    unit: str = Field(min_length=1, max_length=40)
    serial_number: str | None = Field(default=None, max_length=120)


class ImpactItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    target_type: str
    target_id: str
    target_revision: str | None
    classification: str
    causal_path: list[str]
    reason: str
    confirmed: bool
    confirmation_note: str | None
    original_classification: str | None
    overridden_by: str | None
    overridden_at: datetime | None
    override_note: str | None


class ImpactAssessmentOut(BaseModel):
    id: str
    project_id: str
    change_id: str
    baseline_id: str | None
    field_diff: dict[str, Any]
    status: str
    created_by: str
    created_at: datetime
    confirmed_by: str | None
    confirmed_at: datetime | None
    items: list[ImpactItemOut]


class ImpactAssessmentListOut(BaseModel):
    items: list[ImpactAssessmentOut]


def _assessment_out(session: Session, assessment: m.ImpactAssessment) -> ImpactAssessmentOut:
    items = [
        ImpactItemOut.model_validate(item)
        for item in load_impact_items(session, assessment.id)
    ]
    return ImpactAssessmentOut(
        id=assessment.id,
        project_id=assessment.project_id,
        change_id=assessment.change_id,
        baseline_id=assessment.baseline_id,
        field_diff=assessment.field_diff or {},
        status=assessment.status,
        created_by=assessment.created_by,
        created_at=assessment.created_at,
        confirmed_by=assessment.confirmed_by,
        confirmed_at=assessment.confirmed_at,
        items=items,
    )


def create_v2_app(
    database_url: str | None = None,
    *,
    auto_create: bool = True,
    data_dir: str | Path | None = None,
) -> FastAPI:
    url = (
        database_url
        or os.getenv("PLATFORM_V2_DATABASE_URL")
        or "sqlite:///data/platform_v2.sqlite3"
    )
    engine = create_engine_for_url(url)
    sessions = make_session_factory(engine)
    if auto_create:
        create_schema(engine)
        with sessions() as session:
            ensure_reference(session)
    storage = ArtifactStore(Path(data_dir or os.getenv("PLATFORM_V2_DATA_DIR", "data")))

    app = FastAPI(
        title="QubitAtlas · 超导量子工程设计与仿真平台 V0.2 API",
        version="1.0.0",
    )
    app.state.engine = engine
    app.state.sessions = sessions
    app.state.storage = storage
    # Identity and immutable input digest together distinguish the bundled
    # fixture from a project record whose display name happens to be similar.
    fixture = load_fixture() if DEFAULT_FIXTURE.is_file() else {}
    demo_runs = {(x["id"], x["input_sha256"]) for x in fixture.get("simulation_runs", [])}
    demo_deliveries = {(x["id"], x["current_revision_id"]) for x in fixture.get("design_deliveries", [])}
    app.include_router(rabi_router)
    app.include_router(device_router)
    app.include_router(material_router)
    app.include_router(dossier_router)
    app.include_router(guide_router)
    register_cad_trials(app)
    register_drafts(app)
    app.include_router(draft_klayout_router)

    static_dir = Path(__file__).resolve().parents[2] / "static" / "v2"
    if static_dir.is_dir():
        app.mount("/ui", StaticFiles(directory=static_dir, html=True), name="ui")

    def _db(request: Request):
        with request.app.state.sessions() as session:
            yield session

    def _add_artifact(session: Session, upload: StoredUpload) -> None:
        if session.get(m.Artifact, upload.sha256) is None:
            session.add(
                m.Artifact(
                    sha256=upload.sha256,
                    byte_size=upload.byte_size,
                    media_type=upload.media_type,
                    created_at=datetime.now(timezone.utc),
                )
            )

    def _link_artifact(
        session: Session,
        upload: StoredUpload,
        owner_type: str,
        owner_id: str,
        role: str,
    ) -> None:
        session.add(
            m.ArtifactLink(
                id="AL-" + uuid4().hex[:12],
                artifact_sha=upload.sha256,
                owner_type=owner_type,
                owner_id=owner_id,
                role=role,
                filename=upload.filename,
                created_by="USR-SYSTEM",
                created_at=datetime.now(timezone.utc),
            )
        )

    def _next_revision_no(session: Session, drawing_id: str) -> int:
        value = session.scalar(
            select(func.max(m.DrawingRevision.revision_no)).where(
                m.DrawingRevision.drawing_id == drawing_id
            )
        )
        return int(value or 0) + 1

    def _active_drawing_change(session: Session, drawing_id: str):
        return session.scalar(
            select(m.ChangeRequest)
            .where(
                m.ChangeRequest.entity_type == "drawing",
                m.ChangeRequest.entity_id == drawing_id,
                m.ChangeRequest.status.in_(
                    ("draft", "awaiting_delivery", "candidate_review")
                ),
            )
            .limit(1)
        )

    def _artifact_available(
        request: Request | None, sha256: str | None
    ) -> bool:
        if request is None or not sha256:
            return False
        try:
            path = request.app.state.storage.path_for(sha256)
        except ValueError:
            return False
        return path.is_file()

    def _measurement_evidence(run: m.MeasurementRun) -> str:
        if run.raw_artifact_sha == DUMMY_SHA:
            return "placeholder"
        try:
            raw = storage.path_for(run.raw_artifact_sha)
        except ValueError:
            return "missing"
        if not raw.is_file():
            return "missing"
        if demo_measurement(run, raw):
            return "synthetic"
        return "uploaded"

    def _simulation_evidence(run: m.SimulationRun) -> str:
        if (run.id, run.input_sha256) in demo_runs:
            return "placeholder"
        return "calculation"

    def _drawing_evidence(revision: m.DrawingRevision | None) -> str:
        if revision is None:
            return "missing"
        if revision.artifact_sha == DUMMY_SHA:
            return "placeholder"
        if revision.source_revision in (CAD_DRAFT_SOURCE, CAD_EDIT_SOURCE):
            return "generated"
        if demo_label(revision.filename + " " + (revision.notes or "")):
            return "synthetic"
        return "uploaded"

    def _audit(
        session: Session,
        action: str,
        entity_type: str,
        entity_id: str,
        reason: str = "",
        actor_id: str = "USR-SYSTEM",
    ) -> None:
        session.add(
            m.AuditEvent(
                id="EVT-" + uuid4().hex[:12],
                actor_id=actor_id,
                actor_role="system" if actor_id == "USR-SYSTEM" else "reviewer",
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                result="success",
                reason=reason,
            )
        )

    def _drawing_payload(drawing: m.Drawing) -> dict[str, Any]:
        return {
            "id": drawing.id,
            "project_id": drawing.project_id,
            "number": drawing.number,
            "title": drawing.title,
            "kind": drawing.kind,
            "object_id": drawing.object_id,
            "tool_route": drawing.tool_route,
            "status": drawing.status,
            "current_revision_id": drawing.current_revision_id,
            "candidate_revision_id": drawing.candidate_revision_id,
        }

    def _revision_payload(revision: m.DrawingRevision) -> dict[str, Any]:
        return {
            "id": revision.id,
            "evidence_kind": _drawing_evidence(revision),
            "drawing_id": revision.drawing_id,
            "parent_revision_id": revision.parent_revision_id,
            "change_id": revision.change_id,
            "revision_no": revision.revision_no,
            "source_revision": revision.source_revision,
            "artifact_sha": revision.artifact_sha,
            "filename": revision.filename,
            "status": revision.status,
        }

    def _baseline_payload(
        session: Session, baseline: m.InputBaseline
    ) -> dict[str, Any]:
        items = session.scalars(
            select(m.BaselineItem)
            .where(m.BaselineItem.baseline_id == baseline.id)
            .order_by(m.BaselineItem.created_at)
        ).all()
        return {
            "id": baseline.id,
            "project_id": baseline.project_id,
            "configuration_id": baseline.configuration_id,
            "state": baseline.state,
            "status": baseline.status,
            "frozen_by": baseline.frozen_by,
            "frozen_at": baseline.frozen_at,
            "items": [
                {
                    "entity_type": item.entity_type,
                    "entity_id": item.entity_id,
                    "revision_id": item.revision_id,
                    "artifact_sha": item.artifact_sha,
                    "role": item.role,
                }
                for item in items
            ],
        }

    def _release_payload(release: m.DrawingRelease) -> dict[str, Any]:
        return {
            "id": release.id,
            "drawing_id": release.drawing_id,
            "source_revision_id": release.source_revision_id,
            "input_baseline_id": release.input_baseline_id,
            "pdf_artifact_sha": release.pdf_artifact_sha,
            "pdf_filename": release.pdf_filename,
            "job_id": release.job_id,
            "tool_id": release.tool_id,
            "tool_version": release.tool_version,
            "status": release.status,
            "approved_by": release.approved_by,
            "approved_at": release.approved_at,
        }

    def _release_provenance_missing(
        session: Session, release: m.DrawingRelease
    ) -> list[str]:
        missing: list[str] = []
        revision = session.get(m.DrawingRevision, release.source_revision_id)
        if revision is None or session.get(m.Artifact, revision.artifact_sha) is None:
            missing.append("source_revision")
        if (
            not release.pdf_artifact_sha
            or session.get(m.Artifact, release.pdf_artifact_sha) is None
        ):
            missing.append("pdf_artifact")
        baseline = session.get(m.InputBaseline, release.input_baseline_id)
        if baseline is None or baseline.status != "frozen":
            missing.append("input_baseline")
        edges = session.scalars(
            select(m.ProvenanceEdge).where(
                m.ProvenanceEdge.output_type == "drawing_release",
                m.ProvenanceEdge.output_id == release.id,
            )
        ).all()
        input_types = {edge.input_type for edge in edges}
        for required in ("input_baseline", "drawing_revision", "artifact"):
            if required not in input_types:
                missing.append(f"provenance:{required}")
        return missing

    def _add_release_provenance(
        session: Session, release: m.DrawingRelease, relation: str = "produced_from"
    ) -> None:
        existing = session.scalar(
            select(m.ProvenanceEdge.id).where(
                m.ProvenanceEdge.output_type == "drawing_release",
                m.ProvenanceEdge.output_id == release.id,
                m.ProvenanceEdge.input_type == "input_baseline",
            )
        )
        if existing is None:
            session.add(
                m.ProvenanceEdge(
                    id="PROV-" + uuid4().hex[:12],
                    output_type="drawing_release",
                    output_id=release.id,
                    input_type="input_baseline",
                    input_id=release.input_baseline_id,
                    relation=relation,
                    tool_version=release.tool_version,
                )
            )
        revision = session.get(m.DrawingRevision, release.source_revision_id)
        if revision is not None and session.scalar(
            select(m.ProvenanceEdge.id).where(
                m.ProvenanceEdge.output_type == "drawing_release",
                m.ProvenanceEdge.output_id == release.id,
                m.ProvenanceEdge.input_type == "drawing_revision",
            )
        ) is None:
            session.add(
                m.ProvenanceEdge(
                    id="PROV-" + uuid4().hex[:12],
                    output_type="drawing_release",
                    output_id=release.id,
                    input_type="drawing_revision",
                    input_id=revision.id,
                    input_revision=revision.id,
                    artifact_sha=revision.artifact_sha,
                    relation=relation,
                    tool_version=release.tool_version,
                )
            )
        if release.pdf_artifact_sha and session.scalar(
            select(m.ProvenanceEdge.id).where(
                m.ProvenanceEdge.output_type == "drawing_release",
                m.ProvenanceEdge.output_id == release.id,
                m.ProvenanceEdge.input_type == "artifact",
            )
        ) is None:
            session.add(
                m.ProvenanceEdge(
                    id="PROV-" + uuid4().hex[:12],
                    output_type="drawing_release",
                    output_id=release.id,
                    input_type="artifact",
                    input_id=release.pdf_artifact_sha,
                    artifact_sha=release.pdf_artifact_sha,
                    relation="released_as",
                    tool_version=release.tool_version,
                )
            )

    def _reviewer(
        session: Session, value: str | None, actor: Actor | None = None
    ) -> str:
        if actor is not None and actor.authenticated:
            reviewer = actor.principal_id
        else:
            reviewer = (value or "USR-SYSTEM").strip() or "USR-SYSTEM"
        if session.get(m.Principal, reviewer) is None:
            raise HTTPException(status_code=422, detail="unknown reviewer")
        return reviewer

    def _validate_port_bounds(payload: PortCreate | PortRevisionCreate) -> None:
        for low, high, label in [
            (payload.temperature_min_k, payload.temperature_max_k, "temperature"),
            (payload.frequency_min_hz, payload.frequency_max_hz, "frequency"),
        ]:
            if low is not None and (not math.isfinite(low) or low < 0):
                raise HTTPException(status_code=422, detail=f"{label} lower bound is invalid")
            if high is not None and (not math.isfinite(high) or high < 0):
                raise HTTPException(status_code=422, detail=f"{label} upper bound is invalid")
            if low is not None and high is not None and low > high:
                raise HTTPException(status_code=422, detail=f"{label} lower bound exceeds upper")
        if payload.power_min_dbm is not None and not math.isfinite(payload.power_min_dbm):
            raise HTTPException(status_code=422, detail="power lower bound is invalid")
        if payload.power_max_dbm is not None and not math.isfinite(payload.power_max_dbm):
            raise HTTPException(status_code=422, detail="power upper bound is invalid")
        if (
            payload.power_min_dbm is not None
            and payload.power_max_dbm is not None
            and payload.power_min_dbm > payload.power_max_dbm
        ):
            raise HTTPException(status_code=422, detail="power lower bound exceeds upper")
        if payload.impedance_ohm is not None and (
            not math.isfinite(payload.impedance_ohm) or payload.impedance_ohm <= 0
        ):
            raise HTTPException(status_code=422, detail="impedance_ohm must be positive")

    def _next_object_revision_no(session: Session, object_id: str) -> int:
        value = session.scalar(
            select(func.max(m.ObjectRevision.revision_no)).where(
                m.ObjectRevision.object_id == object_id
            )
        )
        return int(value or 0) + 1

    def _next_port_revision_no(session: Session, port_id: str) -> int:
        value = session.scalar(
            select(func.max(m.PortRevision.revision_no)).where(
                m.PortRevision.port_id == port_id
            )
        )
        return int(value or 0) + 1

    def _next_contract_revision_no(session: Session, contract_id: str) -> int:
        value = session.scalar(
            select(func.max(m.ModelContractRevision.revision_no)).where(
                m.ModelContractRevision.contract_id == contract_id
            )
        )
        return int(value or 0) + 1

    def _object_revision_payload(revision: m.ObjectRevision) -> dict[str, Any]:
        return {
            "id": revision.id,
            "object_id": revision.object_id,
            "revision_no": revision.revision_no,
            "name": revision.name,
            "summary": revision.summary,
            "status": revision.status,
            "attributes": revision.attributes,
            "effective_condition": revision.effective_condition,
        }

    def _port_payload(port: m.Port, revision: m.PortRevision | None) -> dict[str, Any]:
        return {
            "id": port.id,
            "object_id": port.object_id,
            "name": port.name,
            "current_revision_id": port.current_revision_id,
            "candidate_revision_id": port.candidate_revision_id,
            "status": port.status,
            "revision": _port_revision_payload(revision) if revision else None,
        }

    def _port_revision_payload(revision: m.PortRevision) -> dict[str, Any]:
        return {
            "id": revision.id,
            "port_id": revision.port_id,
            "revision_no": revision.revision_no,
            "direction": revision.direction,
            "medium": revision.medium,
            "quantity": revision.quantity,
            "unit": revision.unit,
            "reference_plane": revision.reference_plane,
            "temperature_min_k": revision.temperature_min_k,
            "temperature_max_k": revision.temperature_max_k,
            "power_min_dbm": revision.power_min_dbm,
            "power_max_dbm": revision.power_max_dbm,
            "impedance_ohm": revision.impedance_ohm,
            "frequency_min_hz": revision.frequency_min_hz,
            "frequency_max_hz": revision.frequency_max_hz,
            "status": revision.status,
        }

    def _connection_payload(connection: m.Connection) -> dict[str, Any]:
        return {
            "id": connection.id,
            "from_port_revision_id": connection.from_port_revision_id,
            "to_port_revision_id": connection.to_port_revision_id,
            "status": connection.status,
            "note": connection.note,
        }

    def _transfer_payload(transfer: m.InternalTransfer) -> dict[str, Any]:
        return {
            "id": transfer.id,
            "from_port_revision_id": transfer.from_port_revision_id,
            "to_port_revision_id": transfer.to_port_revision_id,
            "model_kind": transfer.model_kind,
            "value": transfer.value,
            "uncertainty": transfer.uncertainty,
            "model_version": transfer.model_version,
            "status": transfer.status,
            "note": transfer.note,
        }

    def _contract_payload(
        contract: m.ModelContract, revision: m.ModelContractRevision | None
    ) -> dict[str, Any]:
        return {
            "id": contract.id,
            "owner_object_id": contract.owner_object_id,
            "name": contract.name,
            "current_revision_id": contract.current_revision_id,
            "candidate_revision_id": contract.candidate_revision_id,
            "status": contract.status,
            "revision": _contract_revision_payload(revision) if revision else None,
        }

    def _contract_revision_payload(revision: m.ModelContractRevision) -> dict[str, Any]:
        return {
            "id": revision.id,
            "contract_id": revision.contract_id,
            "revision_no": revision.revision_no,
            "inputs": revision.inputs,
            "outputs": revision.outputs,
            "conditions": revision.conditions,
            "uncertainty": revision.uncertainty,
            "solver_method": revision.solver_method,
            "calibration_status": revision.calibration_status,
            "status": revision.status,
        }

    def _test_recipe_revision_payload(
        revision: m.TestRecipeRevision,
    ) -> dict[str, Any]:
        return {
            "id": revision.id,
            "recipe_id": revision.recipe_id,
            "revision_no": revision.revision_no,
            "content": revision.content,
            "drawing_revision_id": revision.drawing_revision_id,
            "status": revision.status,
        }

    def _test_recipe_payload(
        session: Session, recipe: m.TestRecipe
    ) -> dict[str, Any]:
        current = (
            session.get(m.TestRecipeRevision, recipe.current_revision_id)
            if recipe.current_revision_id
            else None
        )
        candidate_id = session.scalar(
            select(m.TestRecipeRevision.id)
            .where(
                m.TestRecipeRevision.recipe_id == recipe.id,
                m.TestRecipeRevision.status == "candidate",
            )
            .limit(1)
        )
        candidate = (
            session.get(m.TestRecipeRevision, candidate_id)
            if candidate_id and current is None
            else None
        )
        shown = current or candidate
        return {
            "id": recipe.id,
            "project_id": recipe.project_id,
            "name": recipe.name,
            "object_id": recipe.object_id,
            "kind": recipe.kind,
            "status": recipe.status,
            "current_revision_id": recipe.current_revision_id,
            "candidate_revision_id": candidate_id,
            "revision": (
                _test_recipe_revision_payload(shown) if shown else None
            ),
        }

    def _next_recipe_revision_no(
        session: Session, recipe_id: str
    ) -> int:
        value = session.scalar(
            select(func.max(m.TestRecipeRevision.revision_no)).where(
                m.TestRecipeRevision.recipe_id == recipe_id
            )
        )
        return int(value or 0) + 1

    def _delivery_edge_payload(edge: m.DeliveryEdge) -> dict[str, Any]:
        return {
            "id": edge.id,
            "from_contract_revision_id": edge.from_contract_revision_id,
            "to_contract_revision_id": edge.to_contract_revision_id,
            "condition": edge.condition,
            "status": edge.status,
        }

    def _next_delivery_revision_no(session: Session, delivery_id: str) -> int:
        value = session.scalar(
            select(func.max(m.DesignDeliveryRevision.revision_no)).where(
                m.DesignDeliveryRevision.delivery_id == delivery_id
            )
        )
        return int(value or 0) + 1

    def _delivery_file_role(filename: str) -> str:
        suffix = Path(filename).suffix.lower()
        return {
            ".gds": "gds",
            ".gdsii": "gds",
            ".dwg": "dwg",
            ".dxf": "dxf",
            ".pdf": "pdf",
        }.get(suffix, "other")

    def _json_form(value: str, field: str) -> dict[str, Any]:
        if not value or not value.strip():
            return {}
        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"{field} must be JSON") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=422, detail=f"{field} must be a JSON object")
        return parsed

    def _delivery_revision_payload(
        session: Session, revision: m.DesignDeliveryRevision
    ) -> dict[str, Any]:
        files = session.scalars(
            select(m.DeliveryFile)
            .where(m.DeliveryFile.delivery_revision_id == revision.id)
            .order_by(m.DeliveryFile.filename)
        ).all()
        return {
            "id": revision.id,
            "delivery_id": revision.delivery_id,
            "revision_no": revision.revision_no,
            "external_revision": revision.external_revision,
            "exported_at": revision.exported_at,
            "responsible": revision.responsible,
            "units": revision.units,
            "topcell": revision.topcell,
            "layer_table": revision.layer_table,
            "port_list": revision.port_list,
            "diff_note": revision.diff_note,
            "status": revision.status,
            "files": [
                {
                    "id": item.id,
                    "artifact_sha": item.artifact_sha,
                    "role": item.role,
                    "filename": item.filename,
                    "media_type": item.media_type,
                    "byte_size": item.byte_size,
                }
                for item in files
            ],
        }

    def _tool_payload(tool: m.ToolManifest) -> dict[str, Any]:
        return {
            "id": tool.id,
            "name": tool.name,
            "version": tool.version,
            "environment": tool.environment,
            "license": tool.license,
            "capabilities": tool.capabilities,
            "input_schema": tool.input_schema,
            "output_schema": tool.output_schema,
            "error_codes": tool.error_codes,
            "owner": tool.owner,
            "status": tool.status,
        }

    def _job_payload(job: m.Job) -> dict[str, Any]:
        return {
            "id": job.id,
            "project_id": job.project_id,
            "type": job.type,
            "tool_id": job.tool_id,
            "input_baseline_id": job.input_baseline_id,
            "input_sha256": job.input_sha256,
            "parameters": job.parameters,
            "idempotency_key": job.idempotency_key,
            "status": job.status,
            "error_code": job.error_code,
            "error_message": job.error_message,
            "log_artifact_sha": job.log_artifact_sha,
            "requested_by": job.requested_by,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "heartbeat_at": job.heartbeat_at,
        }

    def _persist_simulation(
        session: Session,
        *,
        project_id: str,
        object_id: str,
        kind: str,
        parameters: dict[str, Any],
        contract_revision_id: str | None = None,
        job_id: str | None = None,
    ) -> tuple[m.SimulationRun, dict[str, Any]]:
        solver = run_transmon if kind == "transmon" else run_rabi
        try:
            result = solver(parameters)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ImportError as exc:
            raise HTTPException(
                status_code=503, detail=f"solver unavailable: {exc}"
            ) from exc

        snapshot = {
            "kind": kind,
            "object_id": object_id,
            "inputs": result["inputs"],
            "solver": result["solver"],
            "solver_version": result["solver_version"],
        }
        digest = hashlib.sha256(
            json.dumps(
                snapshot,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        run = m.SimulationRun(
            id="SIM-" + uuid4().hex[:12],
            job_id=job_id,
            project_id=project_id,
            object_id=object_id,
            contract_revision_id=contract_revision_id,
            kind=kind,
            parameters=result["inputs"],
            units=result["units"],
            solver=result["solver"],
            solver_version=result["solver_version"],
            input_sha256=digest,
            status="completed",
            result=result,
            calibration_status="uncalibrated",
            completed_at=datetime.now(timezone.utc),
        )
        session.add(run)
        session.flush()
        session.add(
            m.RunInputSnapshot(
                id="SNAP-" + uuid4().hex[:12],
                run_id=run.id,
                items=[
                    {"name": key, "value": value}
                    for key, value in result["inputs"].items()
                ],
                sha256=digest,
            )
        )
        if kind == "transmon":
            for name, unit in [
                ("f01_GHz", "GHz"),
                ("f12_GHz", "GHz"),
                ("anharmonicity_MHz", "MHz"),
            ]:
                value = result.get(name)
                if isinstance(value, (int, float)):
                    session.add(
                        m.RunOutput(
                            id="OUT-" + uuid4().hex[:12],
                            run_id=run.id,
                            output_type="scalar",
                            name=name,
                            value=float(value),
                            unit=unit,
                        )
                    )
        return run, result

    def _simulation_payload(session: Session, run: m.SimulationRun) -> dict[str, Any]:
        outputs = session.scalars(
            select(m.RunOutput)
            .where(m.RunOutput.run_id == run.id)
            .order_by(m.RunOutput.name)
        ).all()
        return {
            "id": run.id,
            "evidence_kind": _simulation_evidence(run),
            "job_id": run.job_id,
            "project_id": run.project_id,
            "object_id": run.object_id,
            "contract_revision_id": run.contract_revision_id,
            "kind": run.kind,
            "parameters": run.parameters,
            "units": run.units,
            "solver": run.solver,
            "solver_version": run.solver_version,
            "input_sha256": run.input_sha256,
            "status": run.status,
            "result": run.result,
            "calibration_status": run.calibration_status,
            "error": run.error,
            "created_at": run.created_at,
            "completed_at": run.completed_at,
            "outputs": [
                {
                    "name": item.name,
                    "value": item.value,
                    "unit": item.unit,
                    "uncertainty": item.uncertainty,
                }
                for item in outputs
            ],
        }

    def _benchmark_payload(case: m.BenchmarkCase) -> dict[str, Any]:
        return {
            "id": case.id,
            "project_id": case.project_id,
            "name": case.name,
            "object_id": case.object_id,
            "model_kind": case.model_kind,
            "inputs": case.inputs,
            "reference_outputs": case.reference_outputs,
            "tolerance": case.tolerance,
            "tool_id": case.tool_id,
            "tool_version": case.tool_version,
            "status": case.status,
            "approved_by": case.approved_by,
            "approved_at": case.approved_at,
        }

    def _benchmark_value(result: dict[str, Any], key: str) -> float:
        if key in result and isinstance(result[key], (int, float)):
            return float(result[key])
        if key == "p_excited_peak" and isinstance(result.get("p_excited"), list):
            return float(max(result["p_excited"]))
        if key == "p_excited_final" and isinstance(result.get("p_excited"), list):
            return float(result["p_excited"][-1])
        raise HTTPException(
            status_code=422, detail=f"benchmark output not found in result: {key}"
        )

    def _parse_datetime(value: str, field: str) -> datetime:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"{field} must be ISO 8601"
            ) from exc
        if parsed.tzinfo is None:
            raise HTTPException(
                status_code=422, detail=f"{field} must include a timezone"
            )
        return parsed.astimezone(timezone.utc)

    def _is_descendant(session: Session, object_id: str, ancestor_id: str) -> bool:
        current = session.get(m.Object, object_id)
        while current is not None:
            if current.id == ancestor_id:
                return True
            current = (
                session.get(m.Object, current.parent_id)
                if current.parent_id
                else None
            )
        return False

    def _parameter_payload(parameter: m.ParameterDictionary) -> dict[str, Any]:
        return {
            "id": parameter.id,
            "project_id": parameter.project_id,
            "symbol": parameter.symbol,
            "canonical_name": parameter.canonical_name,
            "dimension": parameter.dimension,
            "canonical_unit": parameter.canonical_unit,
            "definition": parameter.definition,
            "source_ref": parameter.source_ref,
            "applicable_condition": parameter.applicable_condition,
            "adjudication_status": parameter.adjudication_status,
            "adjudicated_by": parameter.adjudicated_by,
            "adjudicated_at": parameter.adjudicated_at,
        }

    def _sample_payload(sample: m.Sample) -> dict[str, Any]:
        return {
            "id": sample.id,
            "project_id": sample.project_id,
            "object_id": sample.object_id,
            "serial_number": sample.serial_number,
            "notes": sample.notes,
            "status": sample.status,
            "created_at": sample.created_at,
        }

    def _measurement_payload(
        measurement: m.MeasurementRun, session: Session | None = None
    ) -> dict[str, Any]:
        payload = {
            "id": measurement.id,
            "evidence_kind": _measurement_evidence(measurement),
            "sample_id": measurement.sample_id,
            "object_id": measurement.object_id,
            "kind": measurement.kind,
            "measured_at": measurement.measured_at,
            "temperature_k": measurement.temperature_k,
            "power_dbm": measurement.power_dbm,
            "reference_plane": measurement.reference_plane,
            "raw_artifact_sha": measurement.raw_artifact_sha,
            "filename": measurement.filename,
            "drawing_revision_id": measurement.drawing_revision_id,
            "simulation_run_id": measurement.simulation_run_id,
            "notes": measurement.notes,
            "status": measurement.status,
            "created_at": measurement.created_at,
        }
        if session is not None:
            conditions = session.scalars(
                select(m.MeasurementCondition)
                .where(m.MeasurementCondition.measurement_id == measurement.id)
                .order_by(m.MeasurementCondition.created_at)
            ).all()
            payload["conditions"] = [
                {
                    "name": item.name,
                    "value": item.value,
                    "unit": item.unit,
                    "source": item.source,
                    "note": item.note,
                }
                for item in conditions
            ]
        return payload

    def _measurement_flux(
        session: Session, measurement_id: str
    ) -> float | None:
        condition = session.scalar(
            select(m.MeasurementCondition)
            .where(
                m.MeasurementCondition.measurement_id == measurement_id,
                m.MeasurementCondition.name == "flux_phi0",
            )
            .order_by(m.MeasurementCondition.created_at.desc())
            .limit(1)
        )
        return condition.value if condition else None

    def _simulation_conditions(
        session: Session, run: m.SimulationRun
    ) -> dict[str, Any]:
        conditions: dict[str, Any] = {}
        if run.contract_revision_id:
            revision = session.get(
                m.ModelContractRevision, run.contract_revision_id
            )
            if revision and isinstance(revision.conditions, dict):
                conditions.update(revision.conditions)
        parameters = run.parameters or {}
        for key in ("temperature_k", "power_dbm", "reference_plane", "flux_phi0"):
            if key in parameters:
                conditions[key] = parameters[key]
        return conditions

    def _number_match(
        measured: Any,
        simulated: Any,
        tolerance: float,
        offset: float = 0.0,
    ) -> bool | None:
        if measured is None or simulated is None:
            return None
        try:
            return abs(float(measured) - (float(simulated) + offset)) <= tolerance
        except (TypeError, ValueError):
            return None

    def _comparison_payload(
        session: Session,
        measurement: m.MeasurementRun,
        mapping: ComparisonMapping,
        temperature_tolerance_k: float,
        power_tolerance_db: float,
        flux_tolerance_phi0: float = 0.001,
    ) -> dict[str, Any]:
        run = (
            session.get(m.SimulationRun, measurement.simulation_run_id)
            if measurement.simulation_run_id
            else None
        )
        simulation_conditions = _simulation_conditions(session, run) if run else {}
        measured_reference = mapping.reference_plane or measurement.reference_plane
        simulated_reference = simulation_conditions.get("reference_plane")
        measured_flux = _measurement_flux(session, measurement.id)
        simulated_flux = simulation_conditions.get("flux_phi0")

        matches = {
            "temperature_k": _number_match(
                measurement.temperature_k,
                simulation_conditions.get("temperature_k"),
                temperature_tolerance_k,
                mapping.temperature_offset_k,
            ),
            "power_dbm": _number_match(
                measurement.power_dbm,
                simulation_conditions.get("power_dbm"),
                power_tolerance_db,
                mapping.power_offset_db,
            ),
            "reference_plane": (
                None
                if not simulated_reference
                else str(measured_reference).strip().lower()
                == str(simulated_reference).strip().lower()
            ),
        }
        if measured_flux is not None or simulated_flux is not None:
            matches["flux_phi0"] = _number_match(
                measured_flux,
                simulated_flux,
                flux_tolerance_phi0,
                mapping.flux_offset_phi0,
            )
        mapping_required = [key for key, value in matches.items() if value is not True]
        evidence = _measurement_evidence(measurement)
        blocked = None
        if evidence == "missing":
            blocked = "缺少测次原件，不能进行实测对照。"
        elif evidence != "uploaded":
            blocked = "演示或占位测次不参与实测对照。"
        elif not _saved_digest_matches(measurement.raw_artifact_sha):
            blocked = "测次原件与登记摘要不符，不能进行实测对照。"
        elif run and _simulation_evidence(run) == "placeholder":
            blocked = "关联的是占位仿真，请重新计算并绑定可查的运行。"
        comparison_allowed = bool(
            run
            and not blocked
            and run.status == "completed"
            and run.object_id == measurement.object_id
            and all(value is True for value in matches.values())
        )

        prediction: dict[str, Any] = {}
        if run and isinstance(run.result, dict):
            result = run.result
            if isinstance(result.get("f01_GHz"), (int, float)):
                prediction = {
                    "f01_GHz": result.get("f01_GHz"),
                    "f12_GHz": result.get("f12_GHz"),
                    "anharmonicity_MHz": result.get("anharmonicity_MHz"),
                }
            elif isinstance(result.get("p_excited"), list) and result["p_excited"]:
                prediction = {
                    "p_excited_peak": max(result["p_excited"]),
                    "p_excited_final": result["p_excited"][-1],
                }

        return {
            "measurement_id": measurement.id,
            "simulation_run_id": measurement.simulation_run_id,
            "comparison_allowed": comparison_allowed,
            "mapping_required": mapping_required,
            "applied_mapping": mapping.model_dump(),
            "condition_match": matches,
            "measurement": {
                "kind": measurement.kind,
                "measured_at": measurement.measured_at,
                "temperature_k": measurement.temperature_k,
                "power_dbm": measurement.power_dbm,
                "flux_phi0": measured_flux,
                "reference_plane": measurement.reference_plane,
            },
            "simulation_conditions": simulation_conditions,
            "evidence_kind": evidence,
            "prediction": {} if blocked else prediction,
            "note": blocked or (
                "条件一致，可在同一条件下对照"
                if comparison_allowed
                else "条件不一致或缺失，需先完成条件映射"
            ),
        }

    def _fit_payload(fit: m.FitResult) -> dict[str, Any]:
        return {
            "id": fit.id,
            "measurement_id": fit.measurement_id,
            "parent_fit_id": fit.parent_fit_id,
            "model_kind": fit.model_kind,
            "parameters": fit.parameters,
            "units": fit.units,
            "uncertainty": fit.uncertainty,
            "artifact_sha": fit.artifact_sha,
            "status": fit.status,
            "created_at": fit.created_at,
        }

    def _calibration_payload(record: m.CalibrationRecord) -> dict[str, Any]:
        return {
            "id": record.id,
            "target_object_id": record.target_object_id,
            "parameter_id": record.parameter_id,
            "fit_id": record.fit_id,
            "previous_value": record.previous_value,
            "new_value": record.new_value,
            "unit": record.unit,
            "condition": record.condition,
            "status": record.status,
            "approved_by": record.approved_by,
            "approved_at": record.approved_at,
            "created_at": record.created_at,
        }

    def _job_or_404(session: Session, job_id: str) -> m.Job:
        job = session.get(m.Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return job

    def _input_sha(payload: JobCreate) -> str:
        material = {
            "type": payload.type,
            "tool_id": payload.tool_id,
            "input_baseline_id": payload.input_baseline_id,
            "parameters": payload.parameters,
        }
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    def _normalize_unit(value: Any) -> str:
        text = str(value or "").strip().lower()
        text = text.replace("µ", "u").replace("μ", "u")
        return {
            "millimeter": "mm",
            "millimetre": "mm",
            "centimeter": "cm",
            "centimetre": "cm",
            "micrometer": "um",
            "micrometre": "um",
            "micron": "um",
            "nanometer": "nm",
            "nanometre": "nm",
            "meter": "m",
            "metre": "m",
        }.get(text, text)

    def _inspect_delivery_revision(
        request: Request, session: Session, revision: m.DesignDeliveryRevision
    ) -> list[dict[str, Any]]:
        files = session.scalars(
            select(m.DeliveryFile)
            .where(m.DeliveryFile.delivery_revision_id == revision.id)
            .order_by(m.DeliveryFile.filename)
        ).all()
        results: list[dict[str, Any]] = []
        for item in files:
            try:
                path = request.app.state.storage.path_for(item.artifact_sha)
            except ValueError:
                results.append(
                    {
                        "file_id": item.id,
                        "filename": item.filename,
                        "role": item.role,
                        "sha256": item.artifact_sha,
                        "format": "unknown",
                        "status": "error",
                        "reason": "invalid artifact hash",
                    }
                )
                continue
            if not path.is_file():
                results.append(
                    {
                        "file_id": item.id,
                        "filename": item.filename,
                        "role": item.role,
                        "sha256": item.artifact_sha,
                        "format": "unknown",
                        "status": "error",
                        "reason": "artifact file missing",
                    }
                )
                continue
            try:
                inspection = inspect_file(path.read_bytes(), item.filename)
            except ValueError as exc:
                inspection = {
                    "format": Path(item.filename).suffix.lstrip("."),
                    "status": "error",
                    "reason": str(exc),
                }
            results.append(
                {
                    "file_id": item.id,
                    "filename": item.filename,
                    "role": item.role,
                    "sha256": item.artifact_sha,
                    **inspection,
                }
            )
        return results

    def _layer_pair(value: Any) -> tuple[int, int] | None:
        try:
            if isinstance(value, (list, tuple)):
                return (
                    int(value[0]),
                    int(value[1]) if len(value) > 1 else 0,
                )
            return (int(value), 0)
        except (TypeError, ValueError, IndexError):
            return None

    def _declared_layer_pairs(layer_table: Any) -> set[tuple[int, int]]:
        if not isinstance(layer_table, dict):
            return set()
        pairs: set[tuple[int, int]] = set()
        for item in layer_table.get("layers", []):
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("number"))
                datatype = int(item.get("datatype", 0) or 0)
            except (TypeError, ValueError):
                continue
            pairs.add((number, datatype))
        return pairs

    def _detected_gds_layers(
        inspections: list[dict[str, Any]]
    ) -> set[tuple[int, int]]:
        pairs: set[tuple[int, int]] = set()
        for item in inspections:
            if item.get("format") != "gds" or item.get("status") != "parsed":
                continue
            for pair in item.get("layers", []):
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    pairs.add((int(pair[0]), int(pair[1])))
        return pairs

    def _layer_check(
        revision: m.DesignDeliveryRevision,
        inspections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        declared = _declared_layer_pairs(revision.layer_table)
        detected = _detected_gds_layers(inspections)
        missing = sorted(declared - detected)
        undeclared = sorted(detected - declared)
        if not declared:
            reason = "delivery has no declared layer table"
        elif not detected:
            reason = "no parsed GDS layer information"
        elif missing:
            reason = "declared layers missing from GDS"
        elif undeclared:
            reason = "GDS contains undeclared layers"
        else:
            reason = "layer table matches GDS"
        return {
            "passed": bool(declared and detected and not missing and not undeclared),
            "reason": reason,
            "declared": [list(pair) for pair in sorted(declared)],
            "detected": [list(pair) for pair in sorted(detected)],
            "missing": [list(pair) for pair in missing],
            "undeclared": [list(pair) for pair in undeclared],
        }

    def _declared_ports(
        revision: m.DesignDeliveryRevision,
    ) -> dict[str, dict[str, Any]]:
        if not isinstance(revision.port_list, dict):
            return {}
        ports: dict[str, dict[str, Any]] = {}
        for item in revision.port_list.get("ports", []):
            if not isinstance(item, dict) or not item.get("name"):
                continue
            position = item.get("position")
            if not isinstance(position, (list, tuple)) or len(position) < 2:
                position = None
            ports[str(item["name"])] = {
                "position": (
                    [float(position[0]), float(position[1])]
                    if position is not None
                    else None
                ),
                "direction": item.get("direction"),
                "reference_plane": item.get("reference_plane"),
                "side": item.get("side"),
            }
        return ports

    def _declared_direction_map(
        revision: m.DesignDeliveryRevision,
    ) -> dict[str, set[str]]:
        if not isinstance(revision.port_list, dict):
            return {}
        mapping = revision.port_list.get("direction_map")
        if not isinstance(mapping, dict):
            return {}
        return {
            str(direction): {str(side) for side in sides}
            for direction, sides in mapping.items()
            if isinstance(sides, (list, tuple))
        }

    def _declared_port_layer(
        revision: m.DesignDeliveryRevision,
    ) -> tuple[int, int] | None:
        if not isinstance(revision.port_list, dict):
            return None
        return _layer_pair(revision.port_list.get("layer"))

    def _detected_ports(
        inspections: list[dict[str, Any]],
        layer_filter: tuple[int, int] | None = None,
    ) -> dict[str, dict[str, Any]]:
        ports: dict[str, dict[str, Any]] = {}
        for item in inspections:
            if item.get("format") != "gds" or item.get("status") != "parsed":
                continue
            for label in item.get("labels", []):
                name = str(label.get("text", "")).strip()
                if not name:
                    continue
                key = (
                    int(label.get("layer", 0)),
                    int(label.get("texttype", 0)),
                )
                if layer_filter is not None and key != layer_filter:
                    continue
                ports[name] = {
                    "position": label.get("position"),
                    "layer": label.get("layer"),
                    "cell": label.get("cell"),
                }
        return ports

    def _shape_ports(
        request: Request,
        session: Session,
        revision: m.DesignDeliveryRevision,
        inspections: list[dict[str, Any]],
        layer_pair: tuple[int, int],
        tolerance: float,
        edge_tolerance: float = 0.01,
    ) -> dict[str, dict[str, Any]]:
        declared = _declared_ports(revision)
        if not declared:
            return {}
        shapes: list[dict[str, Any]] = []
        for item in inspections:
            if item.get("format") != "gds" or item.get("status") != "parsed":
                continue
            path = request.app.state.storage.path_for(item["sha256"])
            try:
                result = inspect_gds_port_shapes(
                    path.read_bytes(),
                    layer_pair[0],
                    layer_pair[1],
                    edge_tolerance,
                )
            except ValueError:
                continue
            shapes.extend(result["shapes"])
        detected: dict[str, dict[str, Any]] = {}
        used: set[int] = set()
        for name, info in sorted(declared.items()):
            position = info.get("position")
            if position is None or not shapes:
                continue
            best_index = None
            best_distance = None
            for index, shape in enumerate(shapes):
                if index in used:
                    continue
                distance = (
                    (float(position[0]) - shape["center"][0]) ** 2
                    + (float(position[1]) - shape["center"][1]) ** 2
                ) ** 0.5
                if best_distance is None or distance < best_distance:
                    best_index = index
                    best_distance = distance
            if best_index is not None and best_distance is not None and best_distance <= tolerance:
                used.add(best_index)
                shape = shapes[best_index]
                detected[name] = {
                    "position": shape["center"],
                    "source": "shape",
                    "bounding_box": shape["bounding_box"],
                    "cell": shape["cell"],
                    "side": shape.get("side"),
                    "normal": shape.get("normal"),
                }
        return detected

    def _port_check(
        revision: m.DesignDeliveryRevision,
        inspections: list[dict[str, Any]],
        position_tolerance: float = 0.001,
        shape_ports: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        declared = _declared_ports(revision)
        port_layer = _declared_port_layer(revision)
        label_ports = _detected_ports(inspections, port_layer)
        detected = label_ports or (shape_ports or {})
        detection = "label" if label_ports else ("shape" if detected else "none")
        missing = sorted(set(declared) - set(detected))
        undeclared = sorted(set(detected) - set(declared))
        mismatched: list[dict[str, Any]] = []
        for name in sorted(set(declared) & set(detected)):
            before = declared[name].get("position")
            after = detected[name].get("position")
            if before is None or after is None:
                continue
            distance = (
                (float(before[0]) - float(after[0])) ** 2
                + (float(before[1]) - float(after[1])) ** 2
            ) ** 0.5
            if distance > position_tolerance:
                mismatched.append(
                    {
                        "name": name,
                        "declared": before,
                        "detected": after,
                        "distance": distance,
                    }
                )
        orientation_mismatch = []
        for name in sorted(set(declared) & set(detected)):
            declared_side = declared[name].get("side")
            detected_side = detected[name].get("side")
            if (
                declared_side
                and detected_side
                and str(declared_side) != str(detected_side)
            ):
                orientation_mismatch.append(
                    {
                        "name": name,
                        "declared": declared_side,
                        "detected": detected_side,
                    }
                )
        direction_map = _declared_direction_map(revision)
        direction_mismatch = []
        for name in sorted(set(declared) & set(detected)):
            direction = declared[name].get("direction")
            side = detected[name].get("side")
            allowed = direction_map.get(str(direction)) if direction else None
            if allowed and side and str(side) not in allowed:
                direction_mismatch.append(
                    {
                        "name": name,
                        "direction": direction,
                        "detected_side": side,
                        "allowed_sides": sorted(allowed),
                    }
                )
        if not declared:
            reason = "delivery has no declared port list"
        elif not detected:
            reason = "no GDS labels or port shapes found for ports"
        elif missing:
            reason = "declared ports missing from GDS"
        elif undeclared:
            reason = "GDS labels contain undeclared ports"
        elif mismatched:
            reason = "port positions exceed tolerance"
        elif orientation_mismatch:
            reason = "port orientation does not match declared side"
        elif direction_mismatch:
            reason = "port side does not match the declared direction map"
        else:
            reason = "port list matches GDS labels or shapes"
        return {
            "passed": bool(
                declared
                and detected
                and not missing
                and not undeclared
                and not mismatched
                and not orientation_mismatch
                and not direction_mismatch
            ),
            "reason": reason,
            "port_layer": list(port_layer) if port_layer else None,
            "detection": detection,
            "direction_map": {
                key: sorted(value) for key, value in direction_map.items()
            },
            "declared": declared,
            "detected": detected,
            "missing": missing,
            "undeclared": undeclared,
            "position_mismatch": mismatched,
            "orientation_mismatch": orientation_mismatch,
            "direction_mismatch": direction_mismatch,
            "position_tolerance": position_tolerance,
        }

    def _delivery_diff(
        base_files: list[dict[str, Any]],
        target_files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        base = {item["filename"]: item for item in base_files}
        target = {item["filename"]: item for item in target_files}
        added = sorted(set(target) - set(base))
        removed = sorted(set(base) - set(target))
        common = sorted(set(base) & set(target))
        changed = [
            name for name in common if base[name].get("sha256") != target[name].get("sha256")
        ]
        unchanged = [name for name in common if name not in changed]

        geometry: list[dict[str, Any]] = []
        for name in changed:
            before, after = base[name], target[name]
            changes: dict[str, Any] = {}
            if before.get("status") == "parsed" and after.get("status") == "parsed":
                for key in ("units", "entity_count", "topcells", "layers", "bounding_box"):
                    if before.get(key) != after.get(key):
                        changes[key] = {
                            "from": before.get(key),
                            "to": after.get(key),
                        }
                if before.get("format") == "gds" and after.get("format") == "gds":
                    base_layers = {tuple(pair) for pair in before.get("layers", [])}
                    target_layers = {tuple(pair) for pair in after.get("layers", [])}
                    changes["layers_added"] = [list(pair) for pair in sorted(target_layers - base_layers)]
                    changes["layers_removed"] = [list(pair) for pair in sorted(base_layers - target_layers)]
                    base_cells = set(before.get("topcells", []))
                    target_cells = set(after.get("topcells", []))
                    changes["topcells_added"] = sorted(target_cells - base_cells)
                    changes["topcells_removed"] = sorted(base_cells - target_cells)
                if before.get("format") == "dxf" and after.get("format") == "dxf":
                    base_layers = set(before.get("layers", []))
                    target_layers = set(after.get("layers", []))
                    changes["layers_added"] = sorted(target_layers - base_layers)
                    changes["layers_removed"] = sorted(base_layers - target_layers)
            if changes:
                geometry.append(
                    {
                        "filename": name,
                        "format": after.get("format"),
                        "changes": changes,
                    }
                )

        return {
            "files": {
                "added": added,
                "removed": removed,
                "changed": changed,
                "unchanged": unchanged,
            },
            "geometry": geometry,
            "summary": {
                "added": len(added),
                "removed": len(removed),
                "changed": len(changed),
                "unchanged": len(unchanged),
            },
        }

    def _auto_delivery_checks(
        revision: m.DesignDeliveryRevision, inspections: list[dict[str, Any]]
    ) -> dict[str, str]:
        parsed = [item for item in inspections if item.get("status") == "parsed"]
        failed = [
            item
            for item in inspections
            if item.get("status") in {"error", "missing"}
        ]
        checks = {
            "source": "fail" if failed else "pass",
            "units": "na",
            "layers": "na",
            "topcell": "na",
            "ports": "na",
            "diff": "na",
        }

        declared_units = _normalize_unit(revision.units)
        detected_units = {
            _normalize_unit(item.get("units", {}).get("name"))
            for item in parsed
        }
        detected_units.discard("")
        if declared_units and detected_units:
            checks["units"] = (
                "pass" if declared_units in detected_units else "fail"
            )

        has_gds = any(
            item.get("format") == "gds" and item.get("status") == "parsed"
            for item in parsed
        )
        if has_gds:
            checks["layers"] = (
                "pass" if _layer_check(revision, inspections)["passed"] else "fail"
            )
        else:
            dxf_layers = [
                layer
                for item in parsed
                if item.get("format") == "dxf"
                for layer in item.get("layers", [])
            ]
            if any(item.get("format") == "dxf" for item in parsed):
                checks["layers"] = "pass" if dxf_layers else "fail"

        topcells = {
            cell for item in parsed for cell in item.get("topcells", [])
        }
        if revision.topcell and topcells:
            checks["topcell"] = (
                "pass" if revision.topcell in topcells else "fail"
            )
        elif revision.topcell and not topcells:
            checks["topcell"] = "na"

        if _declared_ports(revision) or _detected_ports(inspections):
            checks["ports"] = (
                "pass" if _port_check(revision, inspections)["passed"] else "fail"
            )

        return checks

    def _next_requirement_revision_no(
        session: Session, requirement_id: str
    ) -> int:
        value = session.scalar(
            select(func.max(m.RequirementRevision.revision_no)).where(
                m.RequirementRevision.requirement_id == requirement_id
            )
        )
        return int(value or 0) + 1

    def _requirement_revision_payload(
        revision: m.RequirementRevision,
    ) -> dict[str, Any]:
        return {
            "id": revision.id,
            "requirement_id": revision.requirement_id,
            "revision_no": revision.revision_no,
            "target_value": revision.target_value,
            "target_min": revision.target_min,
            "target_max": revision.target_max,
            "unit": revision.unit,
            "condition": revision.condition,
            "acceptance_rule": revision.acceptance_rule,
            "source_page": revision.source_page,
            "status": revision.status,
        }

    def _requirement_payload(
        requirement: m.Requirement,
        revision: m.RequirementRevision | None,
    ) -> dict[str, Any]:
        return {
            "id": requirement.id,
            "project_id": requirement.project_id,
            "owner_object_id": requirement.owner_object_id,
            "title": requirement.title,
            "source_ref": requirement.source_ref,
            "status": requirement.status,
            "current_revision_id": requirement.current_revision_id,
            "revision": (
                _requirement_revision_payload(revision) if revision else None
            ),
        }

    def _allocation_payload(allocation: m.RequirementAllocation) -> dict[str, Any]:
        return {
            "id": allocation.id,
            "requirement_revision_id": allocation.requirement_revision_id,
            "object_id": allocation.object_id,
            "allocation_type": allocation.allocation_type,
            "condition": allocation.condition,
            "status": allocation.status,
        }

    def _configuration_payload(configuration: m.Configuration) -> dict[str, Any]:
        return {
            "id": configuration.id,
            "project_id": configuration.project_id,
            "name": configuration.name,
            "state": configuration.state,
            "status": configuration.status,
        }

    def _bom_payload(item: m.BomItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "configuration_id": item.configuration_id,
            "parent_object_id": item.parent_object_id,
            "child_object_id": item.child_object_id,
            "quantity": float(item.quantity),
            "unit": item.unit,
            "serial_number": item.serial_number,
            "status": item.status,
        }

    def _current_port_revision(
        session: Session, revision_id: str
    ) -> tuple[m.PortRevision, m.Port]:
        revision = session.get(m.PortRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=422, detail="unknown port revision")
        port = session.get(m.Port, revision.port_id)
        if port is None or port.current_revision_id != revision.id:
            raise HTTPException(
                status_code=422, detail="connection requires current port revisions"
            )
        return revision, port

    def _current_contract_revision(
        session: Session, revision_id: str
    ) -> tuple[m.ModelContractRevision, m.ModelContract]:
        revision = session.get(m.ModelContractRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=422, detail="unknown model contract revision")
        contract = session.get(m.ModelContract, revision.contract_id)
        if contract is None or contract.current_revision_id != revision.id:
            raise HTTPException(
                status_code=422, detail="delivery edge requires current contract revisions"
            )
        return revision, contract

    @app.get("/v1/health")
    def health():
        return {"status": "ok", "version": "1.0.0",
                "preview_copy": os.getenv("QUBITATLAS_PREVIEW_COPY") == "1"}

    @app.get("/v1/ready")
    def ready(response: Response):
        checks: dict[str, str] = {}
        try:
            with sessions() as session:
                session.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001 - report readiness, do not crash
            checks["database"] = f"error: {type(exc).__name__}"
        try:
            probe = storage.tmp / ".ready"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            checks["storage"] = "ok"
        except OSError as exc:
            checks["storage"] = f"error: {type(exc).__name__}"
        healthy = all(value == "ok" for value in checks.values())
        if not healthy:
            response.status_code = 503
        return {
            "status": "ready" if healthy else "degraded",
            "checks": checks,
            "version": "1.0.0",
        }

    @app.post("/v1/auth/login")
    def login(payload: LoginRequest, session: Session = Depends(_db)):
        username = payload.username.strip()
        try:
            actor = authenticate(username, payload.password)
            token = issue_token(
                actor.principal_id, actor.roles, source=actor.source
            )
        except InvalidCredentials:
            raise HTTPException(
                status_code=401,
                detail="invalid username or password",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        except IdentityBackendUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        principal = session.get(m.Principal, actor.principal_id)
        if principal is None:
            conflict = session.scalar(
                select(m.Principal.id).where(m.Principal.username == username)
            )
            if conflict is not None:
                raise HTTPException(
                    status_code=409,
                    detail="username is bound to another principal",
                )
            session.add(
                m.Principal(
                    id=actor.principal_id,
                    username=username,
                    display_name=username,
                    source=actor.source,
                    status="active",
                )
            )
            session.commit()
        elif principal.status != "active":
            raise HTTPException(status_code=403, detail="principal is not active")

        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": token_ttl_seconds(),
            "principal_id": actor.principal_id,
            "roles": sorted(actor.roles),
        }

    @app.get("/v1/auth/me")
    def auth_me(actor: Actor = Depends(get_actor)):
        return {
            "principal_id": actor.principal_id,
            "roles": sorted(actor.roles),
            "authenticated": actor.authenticated,
        }

    def _project_payload(session: Session, project: m.Project) -> dict[str, Any]:
        def count(model: Any) -> int:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.project_id == project.id)
                )
                or 0
            )

        return {
            "id": project.id,
            "code": project.code,
            "name": project.name,
            "status": project.status,
            "object_count": count(m.Object),
            "drawing_count": count(m.Drawing),
            "requirement_count": count(m.Requirement),
            "configuration_count": count(m.Configuration),
        }

    @app.get("/v1/projects")
    def list_projects(
        status: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.Project)
        if status is not None:
            statement = statement.where(m.Project.status == status)
        projects = session.scalars(statement.order_by(m.Project.id)).all()
        return {
            "items": [_project_payload(session, project) for project in projects]
        }

    @app.get("/v1/projects/{project_id}")
    def get_project(project_id: str, session: Session = Depends(_db)):
        project = session.get(m.Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return _project_payload(session, project)

    @app.get("/v1/objects")
    def list_objects(
        project_id: str,
        parent_id: str | None = None,
        level: int | None = None,
        limit: int | None = Query(default=None, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(_db),
    ):
        statement = select(m.Object).where(m.Object.project_id == project_id)
        if parent_id is not None:
            statement = statement.where(m.Object.parent_id == parent_id)
        if level is not None:
            statement = statement.where(m.Object.level == level)
        objects = session.scalars(
            statement.order_by(m.Object.level, m.Object.id).offset(offset).limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": item.id,
                    "parent_id": item.parent_id,
                    "level": item.level,
                    "kind": item.kind,
                    "name": item.name,
                    "definition_id": item.definition_id,
                    "lifecycle_status": item.lifecycle_status,
                    "current_revision_id": item.current_revision_id,
                }
                for item in objects
            ]
        }

    @app.get("/v1/drawing-sheets", dependencies=[Depends(get_actor)])
    def sheet_index(project_id: str, session: Session = Depends(_db)):
        index = drawing_sheets(session, storage, project_id)
        index["concept_pages"] = referenced_pages(storage, index)
        return index

    preview_dir = storage.root.parent / "previews"

    def _dwg(revision: m.DrawingRevision) -> dict:
        if not revision.filename.lower().endswith(".dwg"):
            return {}
        try:
            source = storage.path_for(revision.artifact_sha)
        except ValueError:
            return {}
        return dwg_evidence(source, preview_dir, revision.artifact_sha) or {}

    def _pages(revision: m.DrawingRevision) -> int | None:
        if not revision.filename.lower().endswith(".pdf"):
            return None
        try:
            path = storage.path_for(revision.artifact_sha)
        except ValueError:
            return None
        return pdf_page_count(path) if path.is_file() else None

    @app.get("/v1/drawings")
    def list_drawings(
        request: Request,
        project_id: str,
        kind: str | None = None,
        status: str | None = None,
        limit: int | None = Query(default=None, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(_db),
    ):
        statement = select(m.Drawing).where(m.Drawing.project_id == project_id)
        if kind is not None:
            statement = statement.where(m.Drawing.kind == kind)
        if status is not None:
            statement = statement.where(m.Drawing.status == status)
        drawings = session.scalars(statement.order_by(m.Drawing.number).offset(offset).limit(limit)).all()
        # Fetch in bounded batches. Keep each drawing's current/candidate/latest precedence.
        revisions = {}
        sources = {}
        for start in range(0, len(drawings), 400):
            group = drawings[start:start+400]
            wanted = {d.id: d.current_revision_id or d.candidate_revision_id for d in group}
            active = {d.id: (d.current_revision_id, d.candidate_revision_id) for d in group}
            latest = select(m.DrawingRevision.drawing_id, func.max(m.DrawingRevision.revision_no).label("n")).where(
                m.DrawingRevision.drawing_id.in_(list(wanted))).group_by(m.DrawingRevision.drawing_id).subquery()
            query = select(m.DrawingRevision).join(latest, latest.c.drawing_id == m.DrawingRevision.drawing_id).where(
                or_(m.DrawingRevision.id.in_([v for pair in active.values() for v in pair if v]),
                    m.DrawingRevision.revision_no == latest.c.n))
            for rev in session.scalars(query):
                if (rev.id in active[rev.drawing_id] and rev.status in ("candidate", "verified")
                        and Path(rev.filename or "").suffix.lower() in {".dxf", ".dwg", ".pdf", ".jpg", ".jpeg", ".png"}
                        and _artifact_available(request, rev.artifact_sha)):
                    sources.setdefault(rev.drawing_id, []).append(dict(
                        revision_id=rev.id, filename=rev.filename, status=rev.status,
                        dwg_preview=bool(_dwg(rev).get("dwg_preview"))))
                if rev.drawing_id not in revisions or rev.id == wanted[rev.drawing_id]:
                    revisions[rev.drawing_id] = rev
        items = []
        for item in drawings:
            revision = revisions.get(item.id)
            items.append(
                {
                    "id": item.id,
                    "number": item.number,
                    "title": item.title,
                    "kind": item.kind,
                    "object_id": item.object_id,
                    "status": item.status,
                    "current_revision_id": item.current_revision_id,
                    "candidate_revision_id": item.candidate_revision_id,
                    "preview_revision_id": revision.id if revision else None,
                    "evidence_kind": _drawing_evidence(revision),
                    "preview_filename": revision.filename if revision else None,
                    "preview_status": revision.status if revision else None,
                    "edit_sources": sources.get(item.id, []),
                    "artifact_available": bool(revision and _artifact_available(request, revision.artifact_sha)),
                    "dwg_preview": bool(revision and _dwg(revision).get("dwg_preview")),
                }
            )
        return {"items": items}

    @app.get(
        "/v1/drawings/{drawing_id}/revisions/{revision_id}/inspection"
    )
    def inspect_drawing_revision(
        drawing_id: str,
        revision_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DrawingRevision, revision_id)
        if revision is None or revision.drawing_id != drawing_id:
            raise HTTPException(
                status_code=404, detail="drawing revision not found"
            )
        try:
            path = request.app.state.storage.path_for(revision.artifact_sha)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="drawing artifact not found"
            ) from None
        if not path.is_file():
            raise HTTPException(
                status_code=404, detail="drawing artifact file missing"
            )
        try:
            inspection = _dwg(revision) or inspect_file(path.read_bytes(), revision.filename)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "drawing_id": drawing_id,
            "revision_id": revision.id,
            "filename": revision.filename,
            "sha256": revision.artifact_sha,
            "inspection": inspection,
        }

    @app.get(
        "/v1/drawings/{drawing_id}/revisions/{revision_id}/preview"
    )
    def preview_drawing_revision(
        drawing_id: str,
        revision_id: str,
        page: int = 1,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DrawingRevision, revision_id)
        if revision is None or revision.drawing_id != drawing_id:
            raise HTTPException(
                status_code=404, detail="drawing revision not found"
            )
        try:
            path = request.app.state.storage.path_for(revision.artifact_sha)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="drawing artifact not found"
            ) from None
        if not path.is_file():
            raise HTTPException(
                status_code=404, detail="drawing artifact file missing"
            )
        suffix = Path(revision.filename or "").suffix.lower()
        if page < 1 or (page != 1 and suffix != ".pdf"):
            raise HTTPException(status_code=422, detail="该图纸不支持指定页码")
        if suffix == ".dwg" and _dwg(revision).get("dwg_preview"):
            return FileResponse(
                preview_dir / f"{revision.artifact_sha}.dwg.png", media_type="image/png",
                headers={"Cache-Control": "private, max-age=3600"},
            )
        if suffix == ".dxf":
            preview_dir.mkdir(parents=True, exist_ok=True)
            cached = preview_dir / f"{revision.artifact_sha}.svg"
            if not cached.is_file():
                try:
                    svg = render_dxf_svg(path.read_bytes())
                except ValueError as exc:
                    return Response(
                        preview_placeholder_svg(f"DXF 预览失败：{exc}"),
                        media_type="image/svg+xml",
                        headers={"Cache-Control": "no-store", "X-QA-Placeholder": "1"},
                    )
                temporary = cached.with_suffix(f".{uuid4().hex}.part")
                temporary.write_bytes(svg)
                os.replace(temporary, cached)
            return Response(
                cached.read_bytes(),
                media_type="image/svg+xml",
                headers={"Cache-Control": "private, max-age=3600"},
            )
        if suffix == ".pdf":
            preview_dir.mkdir(parents=True, exist_ok=True)
            cached = preview_dir / f"{revision.artifact_sha}.p{page}.png"
            if not cached.is_file():
                try:
                    png = render_pdf_png(path.read_bytes(), page_number=page)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422, detail=str(exc)
                    ) from exc
                temporary = cached.with_suffix(f".{uuid4().hex}.part")
                temporary.write_bytes(png)
                os.replace(temporary, cached)
            return Response(
                cached.read_bytes(),
                media_type="image/png",
                headers={"Cache-Control": "private, max-age=3600"},
            )
        media_type = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }.get(suffix)
        if media_type:
            return FileResponse(path, media_type=media_type)
        raise HTTPException(
            status_code=415,
            detail=(
                "preview requires an authorized CAD or Visio tool for this format"
            ),
        )

    @app.get("/v1/drawings/{drawing_id}")
    def drawing_detail(
        drawing_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        drawing = session.get(m.Drawing, drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        revisions = session.scalars(
            select(m.DrawingRevision)
            .where(m.DrawingRevision.drawing_id == drawing_id)
            .order_by(m.DrawingRevision.revision_no)
        ).all()
        changes = session.scalars(
            select(m.ChangeRequest)
            .where(
                m.ChangeRequest.entity_type == "drawing",
                m.ChangeRequest.entity_id == drawing_id,
            )
            .order_by(m.ChangeRequest.created_at)
        ).all()
        return {
            "drawing": {
                "id": drawing.id,
                "number": drawing.number,
                "title": drawing.title,
                "kind": drawing.kind,
                "object_id": drawing.object_id,
                "tool_route": drawing.tool_route,
                "status": drawing.status,
                "current_revision_id": drawing.current_revision_id,
                "candidate_revision_id": drawing.candidate_revision_id,
            },
            "revisions": [
                {
                    "id": revision.id,
                    "revision_no": revision.revision_no,
                    "source_revision": revision.source_revision,
                    "artifact_sha": revision.artifact_sha,
                    "filename": revision.filename,
                    "status": revision.status,
                    "change_id": revision.change_id,
                    "page_count": _pages(revision),
                    "dwg_preview": bool(_dwg(revision).get("dwg_preview")),
                    "artifact_available": _artifact_available(
                        request, revision.artifact_sha
                    ),
                }
                for revision in revisions
            ],
            "changes": [
                {
                    "id": change.id,
                    "scope": change.scope,
                    "reason": change.reason,
                    "status": change.status,
                    "change_type": change.change_type,
                }
                for change in changes
            ],
        }

    @app.post("/v1/drawings", status_code=201)
    def create_drawing(payload: DrawingCreate, session: Session = Depends(_db)):
        if payload.tool_route == "qubitatlas_cad":
            raise HTTPException(422, "请从辅助绘图预览保存候选图纸")
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        obj = session.get(m.Object, payload.object_id)
        if obj is None or obj.project_id != payload.project_id:
            raise HTTPException(status_code=422, detail="unknown object_id")
        retirement.usable(obj)
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="title is required")
        drawing_id = "DWG-" + uuid4().hex[:12]
        number = (payload.number or "").strip() or "DRAFT-" + drawing_id[4:12].upper()
        exists = session.scalar(
            select(m.Drawing.id).where(
                m.Drawing.project_id == payload.project_id,
                m.Drawing.number == number,
            )
        )
        if exists is not None:
            raise HTTPException(status_code=409, detail="drawing number already exists")
        drawing = m.Drawing(
            id=drawing_id,
            project_id=payload.project_id,
            number=number,
            title=title,
            kind=payload.kind,
            object_id=payload.object_id,
            tool_route=payload.tool_route,
            status="draft",
        )
        session.add(drawing)
        session.commit()
        session.refresh(drawing)
        return _drawing_payload(drawing)

    @app.post("/v1/drawings/{drawing_id}/revisions", status_code=201)
    async def upload_drawing_revision(
        drawing_id: str,
        file: UploadFile = File(...),
        source_revision: str = Form(...),
        notes: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        drawing = session.get(m.Drawing, drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        if drawing.current_revision_id:
            raise HTTPException(
                status_code=409, detail="use a drawing change for a reviewed drawing"
            )
        if drawing.candidate_revision_id:
            raise HTTPException(status_code=409, detail="review the active candidate first")
        if _active_drawing_change(session, drawing_id) is not None:
            raise HTTPException(status_code=409, detail="drawing already has an active change")
        source_revision = source_revision.strip()
        if source_revision in (CAD_DRAFT_SOURCE, CAD_EDIT_SOURCE):
            raise HTTPException(422, "此来源标识专用于辅助绘图")
        if not source_revision:
            raise HTTPException(status_code=422, detail="source_revision is required")

        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        revision = m.DrawingRevision(
            id="REV-" + uuid4().hex[:12],
            drawing_id=drawing_id,
            parent_revision_id=drawing.current_revision_id,
            revision_no=_next_revision_no(session, drawing_id),
            source_revision=source_revision,
            artifact_sha=upload.sha256,
            filename=upload.filename,
            notes=notes.strip(),
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        _link_artifact(session, upload, "drawing_revision", revision.id, "source")
        drawing.candidate_revision_id = revision.id
        drawing.status = "submitted"
        session.commit()
        session.refresh(revision)
        return _revision_payload(revision)

    @app.post("/v1/drawing-changes", status_code=201)
    def create_drawing_change(
        payload: DrawingChangeCreate, session: Session = Depends(_db)
    ):
        drawing = session.get(m.Drawing, payload.drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        if not drawing.current_revision_id:
            raise HTTPException(status_code=422, detail="initial revision is required")
        if drawing.candidate_revision_id:
            raise HTTPException(status_code=409, detail="review the active candidate first")
        if _active_drawing_change(session, payload.drawing_id) is not None:
            raise HTTPException(status_code=409, detail="drawing already has an active change")
        change = m.ChangeRequest(
            id="CHG-" + uuid4().hex[:12],
            project_id=payload.project_id,
            change_type="drawing",
            entity_type="drawing",
            entity_id=payload.drawing_id,
            base_revision_id=payload.base_revision_id or drawing.current_revision_id,
            scope=payload.scope,
            reason=payload.reason,
            status="awaiting_delivery",
            created_by="USR-SYSTEM",
        )
        session.add(change)
        session.commit()
        session.refresh(change)
        return {
            "id": change.id,
            "drawing_id": change.entity_id,
            "base_revision_id": change.base_revision_id,
            "scope": change.scope,
            "reason": change.reason,
            "status": change.status,
        }

    @app.post("/v1/drawing-changes/{change_id}/deliveries", status_code=201)
    async def upload_drawing_delivery(
        change_id: str,
        file: UploadFile = File(...),
        source_revision: str = Form(...),
        notes: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        change = session.get(m.ChangeRequest, change_id)
        if change is None:
            raise HTTPException(status_code=404, detail="change request not found")
        if change.status != "awaiting_delivery":
            raise HTTPException(status_code=409, detail="change is not awaiting a delivery")
        drawing = session.get(m.Drawing, change.entity_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        if drawing.candidate_revision_id:
            raise HTTPException(status_code=409, detail="drawing already has a candidate")
        source_revision = source_revision.strip()
        if source_revision in (CAD_DRAFT_SOURCE, CAD_EDIT_SOURCE):
            raise HTTPException(422, "此来源标识专用于辅助绘图")
        if not source_revision:
            raise HTTPException(status_code=422, detail="source_revision is required")

        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        revision = m.DrawingRevision(
            id="REV-" + uuid4().hex[:12],
            drawing_id=drawing.id,
            parent_revision_id=change.base_revision_id,
            change_id=change.id,
            revision_no=_next_revision_no(session, drawing.id),
            source_revision=source_revision,
            artifact_sha=upload.sha256,
            filename=upload.filename,
            notes=notes.strip(),
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        _link_artifact(session, upload, "drawing_revision", revision.id, "source")
        drawing.candidate_revision_id = revision.id
        drawing.status = "submitted"
        change.status = "candidate_review"
        session.commit()
        session.refresh(revision)
        return _revision_payload(revision)

    @app.post("/v1/drawing-revisions/{revision_id}/review", status_code=201)
    def review_drawing_revision(
        revision_id: str,
        payload: DrawingReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.DrawingRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="drawing revision not found")
        drawing = session.get(m.Drawing, revision.drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        if (
            drawing.candidate_revision_id != revision_id
            or revision.status != "candidate"
        ):
            raise HTTPException(status_code=409, detail="revision is not the active candidate")

        required = {"source", "units", "geometry", "interfaces"}
        if payload.decision == "accept" and (
            set(payload.checks) != required or not all(payload.checks.values())
        ):
            raise HTTPException(
                status_code=422,
                detail="all four review checks must be confirmed",
            )

        reviewer = (
            actor.principal_id
            if actor.authenticated
            else ((payload.reviewer or "USR-SYSTEM").strip() or "USR-SYSTEM")
        )
        if session.get(m.Principal, reviewer) is None:
            raise HTTPException(status_code=422, detail="unknown reviewer")
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="drawing_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks=payload.checks,
            note=payload.note.strip(),
        )
        session.add(review)
        for code, result in payload.checks.items():
            session.add(
                m.CheckItem(
                    id="CHK-" + uuid4().hex[:12],
                    review_id=review.id,
                    check_code=code,
                    result="pass" if result else "fail",
                )
            )

        if payload.decision == "accept":
            revision.status = "verified"
            drawing.current_revision_id = revision.id
            drawing.candidate_revision_id = None
            drawing.status = "verified"
            if revision.change_id:
                change = session.get(m.ChangeRequest, revision.change_id)
                if change:
                    change.status = "verified"
        else:
            revision.status = "rejected"
            drawing.candidate_revision_id = None
            drawing.status = "verified" if drawing.current_revision_id else "draft"
            if revision.change_id:
                change = session.get(m.ChangeRequest, revision.change_id)
                if change:
                    change.status = "rejected"

        _audit(
            session,
            "review_drawing_revision",
            "drawing_revision",
            revision.id,
            payload.note.strip(),
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "reviewer": review.reviewer,
            "revision_status": revision.status,
            "drawing_status": drawing.status,
        }

    @app.post("/v1/input-baselines", status_code=201)
    def create_baseline(payload: BaselineCreate, session: Session = Depends(_db)):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        if session.get(m.Configuration, payload.configuration_id) is None:
            raise HTTPException(status_code=422, detail="unknown configuration_id")
        baseline = m.InputBaseline(
            id="BL-" + uuid4().hex[:12],
            project_id=payload.project_id,
            configuration_id=payload.configuration_id,
            state=payload.state,
            note=payload.note.strip(),
            status="draft",
        )
        session.add(baseline)
        for item in payload.items:
            if item.artifact_sha and session.get(m.Artifact, item.artifact_sha) is None:
                raise HTTPException(status_code=422, detail="unknown artifact_sha")
            session.add(
                m.BaselineItem(
                    id="BLI-" + uuid4().hex[:12],
                    baseline_id=baseline.id,
                    entity_type=item.entity_type,
                    entity_id=item.entity_id,
                    revision_id=item.revision_id,
                    artifact_sha=item.artifact_sha,
                    role=item.role,
                )
            )
        session.commit()
        session.refresh(baseline)
        return _baseline_payload(session, baseline)

    @app.post("/v1/input-baselines/{baseline_id}/freeze")
    def freeze_baseline(baseline_id: str, session: Session = Depends(_db)):
        baseline = session.get(m.InputBaseline, baseline_id)
        if baseline is None:
            raise HTTPException(status_code=404, detail="input baseline not found")
        if baseline.status != "draft":
            raise HTTPException(status_code=409, detail="baseline is not a draft")
        count = session.scalar(
            select(func.count()).select_from(m.BaselineItem).where(
                m.BaselineItem.baseline_id == baseline_id
            )
        )
        if not count:
            raise HTTPException(status_code=422, detail="baseline has no items")
        baseline.status = "frozen"
        baseline.frozen_by = "USR-SYSTEM"
        baseline.frozen_at = datetime.now(timezone.utc)
        _audit(session, "freeze_baseline", "input_baseline", baseline.id)
        session.commit()
        session.refresh(baseline)
        return _baseline_payload(session, baseline)

    @app.get("/v1/input-baselines/{baseline_id}")
    def get_baseline(baseline_id: str, session: Session = Depends(_db)):
        baseline = session.get(m.InputBaseline, baseline_id)
        if baseline is None:
            raise HTTPException(status_code=404, detail="input baseline not found")
        return _baseline_payload(session, baseline)

    @app.post("/v1/drawing-releases", status_code=201)
    def create_release(payload: ReleaseCreate, session: Session = Depends(_db)):
        drawing = session.get(m.Drawing, payload.drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        revision = session.get(m.DrawingRevision, payload.source_revision_id)
        if revision is None or revision.drawing_id != drawing.id:
            raise HTTPException(status_code=422, detail="source revision does not belong to drawing")
        if revision.status != "verified":
            raise HTTPException(status_code=409, detail="source revision is not verified")
        if drawing.current_revision_id != revision.id:
            raise HTTPException(status_code=409, detail="source revision is not the current revision")
        baseline = session.get(m.InputBaseline, payload.input_baseline_id)
        if baseline is None:
            raise HTTPException(status_code=422, detail="unknown input baseline")
        if baseline.status != "frozen":
            raise HTTPException(status_code=409, detail="input baseline is not frozen")
        if payload.tool_id and session.get(m.ToolManifest, payload.tool_id) is None:
            raise HTTPException(status_code=422, detail="unknown tool_id")

        release = m.DrawingRelease(
            id="REL-" + uuid4().hex[:12],
            drawing_id=drawing.id,
            source_revision_id=revision.id,
            input_baseline_id=baseline.id,
            tool_id=payload.tool_id,
            tool_version=payload.tool_version,
            status="draft",
        )
        session.add(release)
        session.flush()
        _add_release_provenance(session, release)
        session.commit()
        session.refresh(release)
        return _release_payload(release)

    @app.post("/v1/drawing-releases/{release_id}/pdf")
    async def attach_release_pdf(
        release_id: str,
        file: UploadFile = File(...),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status not in {"draft", "signed"}:
            raise HTTPException(status_code=409, detail="release cannot accept a PDF")
        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        release.pdf_artifact_sha = upload.sha256
        release.pdf_filename = upload.filename
        _link_artifact(session, upload, "drawing_release", release.id, "pdf")
        _add_release_provenance(session, release)
        session.commit()
        session.refresh(release)
        return _release_payload(release)

    @app.post("/v1/drawing-releases/{release_id}/publish")
    def publish_release(
        release_id: str,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status not in {"draft", "signed"}:
            raise HTTPException(status_code=409, detail="release is not publishable")
        if not release.pdf_artifact_sha:
            raise HTTPException(status_code=422, detail="PDF artifact is required")
        missing = _release_provenance_missing(session, release)
        if missing:
            raise HTTPException(
                status_code=422,
                detail={"code": "PROVENANCE_INCOMPLETE", "missing": missing},
            )
        release.status = "published"
        release.approved_by = actor.principal_id
        release.approved_at = datetime.now(timezone.utc)
        _audit(
            session,
            "publish_drawing_release",
            "drawing_release",
            release.id,
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(release)
        return _release_payload(release)

    @app.post("/v1/drawing-releases/{release_id}/withdraw")
    def withdraw_release(
        release_id: str,
        payload: ReleaseWithdrawRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer", "admin")),
    ):
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status != "published":
            raise HTTPException(
                status_code=409, detail="only a published release can be withdrawn"
            )
        release.status = "withdrawn"
        _audit(
            session,
            "withdraw_drawing_release",
            "drawing_release",
            release.id,
            payload.note.strip(),
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(release)
        return _release_payload(release)

    @app.get("/v1/drawing-releases")
    def list_drawing_releases(
        project_id: str,
        drawing_id: str | None = None,
        status: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = (
            select(m.DrawingRelease)
            .join(m.Drawing, m.Drawing.id == m.DrawingRelease.drawing_id)
            .where(m.Drawing.project_id == project_id)
        )
        if drawing_id is not None:
            statement = statement.where(m.DrawingRelease.drawing_id == drawing_id)
        if status is not None:
            statement = statement.where(m.DrawingRelease.status == status)
        releases = session.scalars(
            statement.order_by(m.DrawingRelease.created_at.desc())
        ).all()
        return {"items": [_release_payload(release) for release in releases]}

    @app.get("/v1/drawing-releases/{release_id}")
    def get_release(release_id: str, session: Session = Depends(_db)):
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        return _release_payload(release)

    @app.post("/v1/objects", status_code=201)
    def create_object(payload: ObjectCreate, session: Session = Depends(_db)):
        project = session.get(m.Project, payload.project_id)
        if project is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        configuration = session.get(m.Configuration, payload.configuration_id)
        if configuration is None or configuration.project_id != payload.project_id:
            raise HTTPException(status_code=422, detail="unknown configuration_id")
        retirement.editable(configuration)
        definition_id = None
        if payload.definition_id:
            definition = session.get(m.ObjectDefinition, payload.definition_id)
            if definition is None or definition.project_id != payload.project_id:
                raise HTTPException(status_code=422, detail="unknown definition_id")
            definition_id = definition.id

        parent = None
        level = 0
        if payload.parent_id:
            parent = session.get(m.Object, payload.parent_id)
            if parent is None:
                raise HTTPException(status_code=422, detail="unknown parent_id")
            if parent.project_id != payload.project_id:
                raise HTTPException(status_code=422, detail="parent belongs to another project")
            retirement.usable(parent)
            if parent.level >= 5:
                raise HTTPException(status_code=422, detail="parent is already at element level")
            level = parent.level + 1

        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name is required")
        object_id = payload.id or "OBJ-" + uuid4().hex[:12]
        if session.get(m.Object, object_id) is not None:
            raise HTTPException(status_code=409, detail="object ID already exists")

        obj = m.Object(
            id=object_id,
            project_id=payload.project_id,
            parent_id=parent.id if parent else None,
            level=level,
            kind=payload.kind,
            name=name,
            definition_id=definition_id,
            configuration_id=payload.configuration_id,
            lifecycle_status="draft",
        )
        session.add(obj)
        session.flush()
        revision = m.ObjectRevision(
            id="OREV-" + uuid4().hex[:12],
            object_id=object_id,
            revision_no=1,
            name=name,
            summary=payload.summary.strip(),
            attributes={},
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        session.commit()
        session.refresh(obj)
        session.refresh(revision)
        return {
            "object": {
                "id": obj.id,
                "project_id": obj.project_id,
                "parent_id": obj.parent_id,
                "level": obj.level,
                "kind": obj.kind,
                "name": obj.name,
                "configuration_id": obj.configuration_id,
                "definition_id": obj.definition_id,
                "lifecycle_status": obj.lifecycle_status,
                "current_revision_id": obj.current_revision_id,
            },
            "revision": _object_revision_payload(revision),
        }

    @app.get("/v1/objects/{object_id}/children")
    def get_object_children(object_id: str, session: Session = Depends(_db)):
        obj = session.get(m.Object, object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")
        children = session.scalars(
            select(m.Object)
            .where(m.Object.parent_id == object_id)
            .order_by(m.Object.id)
        ).all()
        return {
            "items": [
                {
                    "id": child.id,
                    "name": child.name,
                    "kind": child.kind,
                    "level": child.level,
                    "lifecycle_status": child.lifecycle_status,
                    "current_revision_id": child.current_revision_id,
                }
                for child in children
            ]
        }

    @app.get("/v1/objects/{object_id}")
    def get_object(object_id: str, session: Session = Depends(_db)):
        obj = session.get(m.Object, object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")
        current = (
            session.get(m.ObjectRevision, obj.current_revision_id)
            if obj.current_revision_id
            else None
        )
        children = session.scalars(
            select(m.Object)
            .where(m.Object.parent_id == object_id)
            .order_by(m.Object.name)
        ).all()
        return {
            "object": {
                "id": obj.id,
                "project_id": obj.project_id,
                "parent_id": obj.parent_id,
                "level": obj.level,
                "kind": obj.kind,
                "name": obj.name,
                "configuration_id": obj.configuration_id,
                "definition_id": obj.definition_id,
                "lifecycle_status": obj.lifecycle_status,
                "current_revision_id": obj.current_revision_id,
            },
            "current_revision": _object_revision_payload(current) if current else None,
            "children": [
                {"id": child.id, "name": child.name, "level": child.level}
                for child in children
            ],
        }

    @app.get("/v1/objects/{object_id}/revisions")
    def list_object_revisions(
        object_id: str, session: Session = Depends(_db)
    ):
        obj = session.get(m.Object, object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")
        revisions = session.scalars(
            select(m.ObjectRevision)
            .where(m.ObjectRevision.object_id == object_id)
            .order_by(m.ObjectRevision.revision_no)
        ).all()
        return {
            "items": [
                _object_revision_payload(revision) for revision in revisions
            ]
        }

    @app.post("/v1/objects/{object_id}/revisions", status_code=201)
    def create_object_revision(
        object_id: str,
        payload: ObjectRevisionCreate,
        session: Session = Depends(_db),
    ):
        obj = session.get(m.Object, object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")
        retirement.usable(obj)
        candidate = session.scalar(
            select(m.ObjectRevision.id).where(
                m.ObjectRevision.object_id == object_id,
                m.ObjectRevision.status == "candidate",
            ).limit(1)
        )
        if candidate is not None:
            raise HTTPException(status_code=409, detail="object already has an active candidate")
        revision = m.ObjectRevision(
            id="OREV-" + uuid4().hex[:12],
            object_id=object_id,
            parent_revision_id=obj.current_revision_id,
            revision_no=_next_object_revision_no(session, object_id),
            name=(payload.name or obj.name).strip() or obj.name,
            summary=payload.summary.strip(),
            attributes=payload.attributes,
            effective_condition=payload.effective_condition,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        session.commit()
        session.refresh(revision)
        return _object_revision_payload(revision)

    @app.post("/v1/object-revisions/{revision_id}/review", status_code=201)
    def review_object_revision(
        revision_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.ObjectRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="object revision not found")
        if revision.status != "candidate":
            raise HTTPException(status_code=409, detail="object revision is not a candidate")
        obj = session.get(m.Object, revision.object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")
        retirement.usable(obj)
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="object_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        if payload.decision == "accept":
            if obj.current_revision_id and obj.current_revision_id != revision.id:
                previous = session.get(m.ObjectRevision, obj.current_revision_id)
                if previous:
                    previous.status = "superseded"
            revision.status = "current"
            obj.current_revision_id = revision.id
            obj.lifecycle_status = "active"
        else:
            revision.status = "rejected"
        _audit(
            session,
            "review_object_revision",
            "object_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "object_status": obj.lifecycle_status,
        }

    @app.post("/v1/ports", status_code=201)
    def create_port(payload: PortCreate, session: Session = Depends(_db)):
        obj = session.get(m.Object, payload.object_id)
        if obj is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        retirement.usable(obj)
        _validate_port_bounds(payload)
        port_id = payload.id or "PORT-" + uuid4().hex[:12]
        if session.get(m.Port, port_id) is not None:
            raise HTTPException(status_code=409, detail="port ID already exists")
        duplicate = session.scalar(
            select(m.Port.id).where(
                m.Port.object_id == payload.object_id,
                m.Port.name == payload.name.strip(),
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="port name already exists on object")
        port = m.Port(
            id=port_id,
            object_id=payload.object_id,
            name=payload.name.strip(),
            status="active",
        )
        session.add(port)
        session.flush()
        revision = m.PortRevision(
            id="PREV-" + uuid4().hex[:12],
            port_id=port_id,
            revision_no=1,
            direction=payload.direction,
            medium=payload.medium.strip(),
            quantity=payload.quantity.strip(),
            unit=payload.unit.strip(),
            reference_plane=payload.reference_plane.strip(),
            temperature_min_k=payload.temperature_min_k,
            temperature_max_k=payload.temperature_max_k,
            power_min_dbm=payload.power_min_dbm,
            power_max_dbm=payload.power_max_dbm,
            impedance_ohm=payload.impedance_ohm,
            frequency_min_hz=payload.frequency_min_hz,
            frequency_max_hz=payload.frequency_max_hz,
            notes=payload.notes.strip(),
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        port.candidate_revision_id = revision.id
        session.commit()
        session.refresh(port)
        session.refresh(revision)
        return _port_payload(port, revision)

    @app.post("/v1/ports/{port_id}/revisions", status_code=201)
    def create_port_revision(
        port_id: str, payload: PortRevisionCreate, session: Session = Depends(_db)
    ):
        port = session.get(m.Port, port_id)
        if port is None:
            raise HTTPException(status_code=404, detail="port not found")
        if port.candidate_revision_id:
            raise HTTPException(status_code=409, detail="port already has an active candidate")
        _validate_port_bounds(payload)
        revision = m.PortRevision(
            id="PREV-" + uuid4().hex[:12],
            port_id=port_id,
            parent_revision_id=port.current_revision_id,
            revision_no=_next_port_revision_no(session, port_id),
            direction=payload.direction,
            medium=payload.medium.strip(),
            quantity=payload.quantity.strip(),
            unit=payload.unit.strip(),
            reference_plane=payload.reference_plane.strip(),
            temperature_min_k=payload.temperature_min_k,
            temperature_max_k=payload.temperature_max_k,
            power_min_dbm=payload.power_min_dbm,
            power_max_dbm=payload.power_max_dbm,
            impedance_ohm=payload.impedance_ohm,
            frequency_min_hz=payload.frequency_min_hz,
            frequency_max_hz=payload.frequency_max_hz,
            notes=payload.notes.strip(),
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        port.candidate_revision_id = revision.id
        session.commit()
        session.refresh(revision)
        return _port_revision_payload(revision)

    @app.post("/v1/port-revisions/{revision_id}/review", status_code=201)
    def review_port_revision(
        revision_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.PortRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="port revision not found")
        port = session.get(m.Port, revision.port_id)
        if (
            port is None
            or port.candidate_revision_id != revision.id
            or revision.status != "candidate"
        ):
            raise HTTPException(status_code=409, detail="revision is not the active candidate")
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="port_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        if payload.decision == "accept":
            old_current = port.current_revision_id
            if old_current and old_current != revision.id:
                previous = session.get(m.PortRevision, old_current)
                if previous:
                    previous.status = "superseded"
                session.execute(
                    update(m.Connection)
                    .where(
                        or_(
                            m.Connection.from_port_revision_id == old_current,
                            m.Connection.to_port_revision_id == old_current,
                        )
                    )
                    .values(status="stale")
                )
                session.execute(
                    update(m.InternalTransfer)
                    .where(
                        or_(
                            m.InternalTransfer.from_port_revision_id == old_current,
                            m.InternalTransfer.to_port_revision_id == old_current,
                        )
                    )
                    .values(status="stale")
                )
            revision.status = "current"
            port.current_revision_id = revision.id
            port.candidate_revision_id = None
        else:
            revision.status = "rejected"
            port.candidate_revision_id = None
        _audit(
            session,
            "review_port_revision",
            "port_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "current_revision_id": port.current_revision_id,
        }

    @app.get("/v1/ports")
    def list_ports(object_id: str | None = None, session: Session = Depends(_db)):
        statement = select(m.Port)
        if object_id is not None:
            statement = statement.where(m.Port.object_id == object_id)
        ports = session.scalars(statement.order_by(m.Port.id)).all()
        items = []
        for port in ports:
            revision_id = port.current_revision_id or port.candidate_revision_id
            revision = session.get(m.PortRevision, revision_id) if revision_id else None
            items.append(_port_payload(port, revision))
        return {"items": items}

    @app.get("/v1/ports/{port_id}")
    def get_port(port_id: str, session: Session = Depends(_db)):
        port = session.get(m.Port, port_id)
        if port is None:
            raise HTTPException(status_code=404, detail="port not found")
        revisions = session.scalars(
            select(m.PortRevision)
            .where(m.PortRevision.port_id == port_id)
            .order_by(m.PortRevision.revision_no)
        ).all()
        current = (
            session.get(m.PortRevision, port.current_revision_id)
            if port.current_revision_id
            else None
        )
        return {
            "port": _port_payload(port, current),
            "revisions": [_port_revision_payload(item) for item in revisions],
        }

    @app.get("/v1/interfaces")
    def list_interfaces(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        object_statement = select(m.Object)
        if project_id is not None:
            object_statement = object_statement.where(
                m.Object.project_id == project_id
            )
        objects = {
            obj.id: obj
            for obj in session.scalars(object_statement).all()
        }
        port_statement = select(m.Port)
        if project_id is not None:
            port_statement = port_statement.where(
                m.Port.object_id.in_(list(objects))
            )
        ports = {
            port.id: port
            for port in session.scalars(port_statement.order_by(m.Port.id)).all()
        }
        revision_statement = select(m.PortRevision).where(
            m.PortRevision.port_id.in_(list(ports))
        )
        revisions = {
            revision.id: revision
            for revision in session.scalars(revision_statement).all()
        }

        def port_ref(revision_id: str) -> dict[str, Any] | None:
            revision = revisions.get(revision_id)
            if revision is None:
                return None
            port = ports.get(revision.port_id)
            obj = objects.get(port.object_id) if port else None
            return {
                "revision_id": revision.id,
                "revision_no": revision.revision_no,
                "port_id": revision.port_id,
                "port_name": port.name if port else None,
                "object_id": obj.id if obj else None,
                "object_name": obj.name if obj else None,
                "direction": revision.direction,
                "medium": revision.medium,
                "quantity": revision.quantity,
                "unit": revision.unit,
                "reference_plane": revision.reference_plane,
            }

        connection_items = []
        for connection in session.scalars(
            select(m.Connection).order_by(m.Connection.id)
        ).all():
            source = port_ref(connection.from_port_revision_id)
            target = port_ref(connection.to_port_revision_id)
            if project_id is not None and (
                source is None or source["object_id"] not in objects
            ):
                continue
            connection_items.append(
                {
                    **_connection_payload(connection),
                    "from": source,
                    "to": target,
                }
            )

        transfer_items = []
        for transfer in session.scalars(
            select(m.InternalTransfer).order_by(m.InternalTransfer.id)
        ).all():
            source = port_ref(transfer.from_port_revision_id)
            target = port_ref(transfer.to_port_revision_id)
            if project_id is not None and (
                source is None or source["object_id"] not in objects
            ):
                continue
            transfer_items.append(
                {
                    **_transfer_payload(transfer),
                    "from": source,
                    "to": target,
                }
            )

        port_items = []
        for port in ports.values():
            revision_id = port.current_revision_id or port.candidate_revision_id
            revision = revisions.get(revision_id) if revision_id else None
            obj = objects.get(port.object_id)
            port_items.append(
                {
                    **_port_payload(port, revision),
                    "object_name": obj.name if obj else None,
                }
            )
        return {
            "ports": port_items,
            "connections": connection_items,
            "transfers": transfer_items,
        }

    @app.get("/v1/interfaces/stale")
    def list_stale_interfaces(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        overview = list_interfaces(project_id=project_id, session=session)
        return {
            "connections": [
                item
                for item in overview["connections"]
                if item["status"] == "stale"
            ],
            "transfers": [
                item
                for item in overview["transfers"]
                if item["status"] == "stale"
            ],
        }

    @app.post("/v1/connections", status_code=201)
    def create_connection(payload: ConnectionCreate, session: Session = Depends(_db)):
        source, source_port = _current_port_revision(
            session, payload.from_port_revision_id
        )
        target, target_port = _current_port_revision(
            session, payload.to_port_revision_id
        )
        if source_port.object_id == target_port.object_id:
            raise HTTPException(
                status_code=422, detail="use internal transfer for ports on one object"
            )
        if source.direction not in {"output", "bidirectional"} or target.direction not in {
            "input",
            "bidirectional",
        }:
            raise HTTPException(status_code=422, detail="port directions do not connect")
        if (
            source.medium != target.medium
            or source.quantity != target.quantity
            or source.unit != target.unit
        ):
            raise HTTPException(
                status_code=422, detail="medium, quantity or unit mismatch"
            )
        connection_id = payload.id or "CONN-" + uuid4().hex[:12]
        if session.get(m.Connection, connection_id) is not None:
            raise HTTPException(status_code=409, detail="connection ID already exists")
        connection = m.Connection(
            id=connection_id,
            from_port_revision_id=source.id,
            to_port_revision_id=target.id,
            status="recorded",
            note=payload.note.strip(),
            created_by="USR-SYSTEM",
        )
        session.add(connection)
        session.commit()
        session.refresh(connection)
        return _connection_payload(connection)

    @app.post("/v1/connections/{connection_id}/verify")
    def verify_connection(connection_id: str, session: Session = Depends(_db)):
        connection = session.get(m.Connection, connection_id)
        if connection is None:
            raise HTTPException(status_code=404, detail="connection not found")
        if connection.status not in {"recorded", "stale"}:
            raise HTTPException(status_code=409, detail="connection is not verifiable")
        connection.status = "verified"
        connection.verified_by = "USR-SYSTEM"
        connection.verified_at = datetime.now(timezone.utc)
        _audit(session, "verify_connection", "connection", connection.id)
        session.commit()
        session.refresh(connection)
        return _connection_payload(connection)

    @app.post("/v1/internal-transfers", status_code=201)
    def create_transfer(payload: TransferCreate, session: Session = Depends(_db)):
        source, source_port = _current_port_revision(
            session, payload.from_port_revision_id
        )
        target, target_port = _current_port_revision(
            session, payload.to_port_revision_id
        )
        if source_port.object_id != target_port.object_id or source.id == target.id:
            raise HTTPException(
                status_code=422,
                detail="internal transfer requires two ports on one object",
            )
        if source.direction not in {"input", "bidirectional"} or target.direction not in {
            "output",
            "bidirectional",
        }:
            raise HTTPException(
                status_code=422, detail="transfer directions must be input to output"
            )
        if payload.model_kind != "mapping" and (
            source.quantity != target.quantity or source.unit != target.unit
        ):
            raise HTTPException(
                status_code=422, detail="transfer quantities or units do not match"
            )
        if payload.model_kind != "mapping":
            if payload.value is None or not math.isfinite(payload.value):
                raise HTTPException(
                    status_code=422, detail="numeric transfer requires a finite value"
                )
        if payload.uncertainty is not None and (
            not math.isfinite(payload.uncertainty) or payload.uncertainty < 0
        ):
            raise HTTPException(
                status_code=422, detail="uncertainty must be finite and nonnegative"
            )
        transfer_id = payload.id or "XFER-" + uuid4().hex[:12]
        if session.get(m.InternalTransfer, transfer_id) is not None:
            raise HTTPException(status_code=409, detail="transfer ID already exists")
        transfer = m.InternalTransfer(
            id=transfer_id,
            from_port_revision_id=source.id,
            to_port_revision_id=target.id,
            model_kind=payload.model_kind,
            value=payload.value,
            uncertainty=payload.uncertainty,
            model_version=payload.model_version,
            status="recorded",
            note=payload.note.strip(),
            created_by="USR-SYSTEM",
        )
        session.add(transfer)
        session.commit()
        session.refresh(transfer)
        return _transfer_payload(transfer)

    @app.post("/v1/internal-transfers/{transfer_id}/verify")
    def verify_transfer(transfer_id: str, session: Session = Depends(_db)):
        transfer = session.get(m.InternalTransfer, transfer_id)
        if transfer is None:
            raise HTTPException(status_code=404, detail="internal transfer not found")
        if transfer.status not in {"recorded", "stale"}:
            raise HTTPException(status_code=409, detail="transfer is not verifiable")
        transfer.status = "verified"
        transfer.verified_by = "USR-SYSTEM"
        transfer.verified_at = datetime.now(timezone.utc)
        _audit(session, "verify_internal_transfer", "internal_transfer", transfer.id)
        session.commit()
        session.refresh(transfer)
        return _transfer_payload(transfer)

    @app.post("/v1/model-contracts", status_code=201)
    def create_model_contract(
        payload: ModelContractCreate, session: Session = Depends(_db)
    ):
        owner = session.get(m.Object, payload.owner_object_id)
        if owner is None:
            raise HTTPException(status_code=422, detail="unknown owner_object_id")
        retirement.usable(owner)
        contract_id = payload.id or "MC-" + uuid4().hex[:12]
        if session.get(m.ModelContract, contract_id) is not None:
            raise HTTPException(status_code=409, detail="contract ID already exists")
        contract = m.ModelContract(
            id=contract_id,
            owner_object_id=payload.owner_object_id,
            name=payload.name.strip(),
            status="active",
        )
        session.add(contract)
        session.flush()
        revision = m.ModelContractRevision(
            id="MCREV-" + uuid4().hex[:12],
            contract_id=contract_id,
            revision_no=1,
            inputs=payload.inputs,
            outputs=payload.outputs,
            conditions=payload.conditions,
            uncertainty=payload.uncertainty,
            solver_method=payload.solver_method,
            calibration_status=payload.calibration_status,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        contract.candidate_revision_id = revision.id
        session.commit()
        session.refresh(contract)
        session.refresh(revision)
        return _contract_payload(contract, revision)

    @app.post("/v1/model-contracts/{contract_id}/revisions", status_code=201)
    def create_model_contract_revision(
        contract_id: str,
        payload: ModelContractRevisionCreate,
        session: Session = Depends(_db),
    ):
        contract = session.get(m.ModelContract, contract_id)
        if contract is None:
            raise HTTPException(status_code=404, detail="model contract not found")
        if contract.candidate_revision_id:
            raise HTTPException(status_code=409, detail="contract already has an active candidate")
        revision = m.ModelContractRevision(
            id="MCREV-" + uuid4().hex[:12],
            contract_id=contract_id,
            parent_revision_id=contract.current_revision_id,
            revision_no=_next_contract_revision_no(session, contract_id),
            inputs=payload.inputs,
            outputs=payload.outputs,
            conditions=payload.conditions,
            uncertainty=payload.uncertainty,
            solver_method=payload.solver_method,
            calibration_status=payload.calibration_status,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        contract.candidate_revision_id = revision.id
        session.commit()
        session.refresh(revision)
        return _contract_revision_payload(revision)

    @app.post("/v1/model-contract-revisions/{revision_id}/review", status_code=201)
    def review_model_contract_revision(
        revision_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.ModelContractRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="model contract revision not found")
        contract = session.get(m.ModelContract, revision.contract_id)
        if (
            contract is None
            or contract.candidate_revision_id != revision.id
            or revision.status != "candidate"
        ):
            raise HTTPException(status_code=409, detail="revision is not the active candidate")
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="model_contract_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        if payload.decision == "accept":
            old_current = contract.current_revision_id
            if old_current and old_current != revision.id:
                previous = session.get(m.ModelContractRevision, old_current)
                if previous:
                    previous.status = "superseded"
                session.execute(
                    update(m.DeliveryEdge)
                    .where(
                        or_(
                            m.DeliveryEdge.from_contract_revision_id == old_current,
                            m.DeliveryEdge.to_contract_revision_id == old_current,
                        )
                    )
                    .values(status="stale")
                )
            revision.status = "current"
            contract.current_revision_id = revision.id
            contract.candidate_revision_id = None
        else:
            revision.status = "rejected"
            contract.candidate_revision_id = None
        _audit(
            session,
            "review_model_contract_revision",
            "model_contract_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "current_revision_id": contract.current_revision_id,
        }

    @app.get("/v1/model-contracts")
    def list_model_contracts(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.ModelContract)
        if project_id is not None:
            statement = statement.join(
                m.Object, m.Object.id == m.ModelContract.owner_object_id
            ).where(m.Object.project_id == project_id)
        contracts = session.scalars(
            statement.order_by(m.ModelContract.name)
        ).all()
        owner_ids = {contract.owner_object_id for contract in contracts}
        owners = {
            obj.id: obj
            for obj in session.scalars(
                select(m.Object).where(m.Object.id.in_(list(owner_ids)))
            ).all()
        } if owner_ids else {}
        items = []
        flagged = retirement.flagged_revisions(session)
        for contract in contracts:
            current = (
                session.get(m.ModelContractRevision, contract.current_revision_id)
                if contract.current_revision_id
                else None
            )
            owner = owners.get(contract.owner_object_id)
            items.append(
                {
                    **_contract_payload(contract, current),
                    "owner_object_name": owner.name if owner else None,
                    "requires_review": bool((owner and owner.lifecycle_status == "deprecated")
                                            or contract.current_revision_id in flagged),
                }
            )
        return {"items": items}

    @app.get("/v1/model-contracts/{contract_id}")
    def get_model_contract(contract_id: str, session: Session = Depends(_db)):
        contract = session.get(m.ModelContract, contract_id)
        if contract is None:
            raise HTTPException(status_code=404, detail="model contract not found")
        revisions = session.scalars(
            select(m.ModelContractRevision)
            .where(m.ModelContractRevision.contract_id == contract_id)
            .order_by(m.ModelContractRevision.revision_no)
        ).all()
        current = (
            session.get(m.ModelContractRevision, contract.current_revision_id)
            if contract.current_revision_id
            else None
        )
        return {
            "contract": _contract_payload(contract, current),
            "revisions": [_contract_revision_payload(item) for item in revisions],
        }

    @app.get("/v1/delivery-edges")
    def list_delivery_edges(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        edges = session.scalars(
            select(m.DeliveryEdge).order_by(m.DeliveryEdge.id)
        ).all()
        revision_ids = {
            revision_id
            for edge in edges
            for revision_id in (
                edge.from_contract_revision_id,
                edge.to_contract_revision_id,
            )
        }
        revisions = {
            revision.id: revision
            for revision in session.scalars(
                select(m.ModelContractRevision).where(
                    m.ModelContractRevision.id.in_(list(revision_ids))
                )
            ).all()
        } if revision_ids else {}
        contract_ids = {revision.contract_id for revision in revisions.values()}
        contracts = {
            contract.id: contract
            for contract in session.scalars(
                select(m.ModelContract).where(
                    m.ModelContract.id.in_(list(contract_ids))
                )
            ).all()
        } if contract_ids else {}
        object_ids = {
            contract.owner_object_id for contract in contracts.values()
        }
        objects = {
            obj.id: obj
            for obj in session.scalars(
                select(m.Object).where(m.Object.id.in_(list(object_ids)))
            ).all()
        } if object_ids else {}

        def contract_ref(revision_id: str) -> dict[str, Any] | None:
            revision = revisions.get(revision_id)
            if revision is None:
                return None
            contract = contracts.get(revision.contract_id)
            obj = objects.get(contract.owner_object_id) if contract else None
            return {
                "contract_id": contract.id if contract else None,
                "contract_name": contract.name if contract else None,
                "object_id": obj.id if obj else None,
                "object_name": obj.name if obj else None,
                "project_id": obj.project_id if obj else None,
                "revision_id": revision.id,
                "revision_no": revision.revision_no,
                "status": revision.status,
            }

        items = []
        for edge in edges:
            source = contract_ref(edge.from_contract_revision_id)
            target = contract_ref(edge.to_contract_revision_id)
            if project_id is not None and (
                source is None or source["project_id"] != project_id
            ):
                continue
            items.append(
                {
                    **_delivery_edge_payload(edge),
                    "from": source,
                    "to": target,
                }
            )
        return {"items": items}

    @app.get("/v1/delivery-chains")
    def list_delivery_chains(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        edges = list_delivery_edges(project_id=project_id, session=session)[
            "items"
        ]
        nodes: dict[str, dict[str, Any]] = {}
        adjacency: dict[str, list[str]] = {}
        incoming: dict[str, int] = {}
        for edge in edges:
            source = edge.get("from")
            target = edge.get("to")
            if not source or not target:
                continue
            source_id = source.get("contract_id")
            target_id = target.get("contract_id")
            if not source_id or not target_id:
                continue
            nodes[source_id] = source
            nodes[target_id] = target
            adjacency.setdefault(source_id, []).append(target_id)
            incoming[target_id] = incoming.get(target_id, 0) + 1
            incoming.setdefault(source_id, 0)

        chains: list[list[str]] = []

        def walk(node: str, path: list[str]) -> None:
            path = path + [node]
            next_nodes = adjacency.get(node, [])
            if not next_nodes:
                chains.append(path)
                return
            for next_node in next_nodes:
                if next_node in path:
                    chains.append(path + [next_node])
                    continue
                walk(next_node, path)

        for node, count in incoming.items():
            if count == 0:
                walk(node, [])

        return {
            "chains": [
                [
                    {
                        "contract_id": node_id,
                        "contract_name": nodes[node_id].get("contract_name"),
                        "object_id": nodes[node_id].get("object_id"),
                        "object_name": nodes[node_id].get("object_name"),
                        "revision_id": nodes[node_id].get("revision_id"),
                    }
                    for node_id in chain
                ]
                for chain in chains
            ]
        }

    @app.post("/v1/delivery-edges", status_code=201)
    def create_delivery_edge(
        payload: DeliveryEdgeCreate, session: Session = Depends(_db)
    ):
        source, _ = _current_contract_revision(
            session, payload.from_contract_revision_id
        )
        target, _ = _current_contract_revision(
            session, payload.to_contract_revision_id
        )
        if source.id == target.id:
            raise HTTPException(status_code=422, detail="delivery edge needs two revisions")
        edge_id = payload.id or "DE-" + uuid4().hex[:12]
        if session.get(m.DeliveryEdge, edge_id) is not None:
            raise HTTPException(status_code=409, detail="delivery edge ID already exists")
        edge = m.DeliveryEdge(
            id=edge_id,
            from_contract_revision_id=source.id,
            to_contract_revision_id=target.id,
            condition=payload.condition,
            status="recorded",
            created_by="USR-SYSTEM",
        )
        session.add(edge)
        session.commit()
        session.refresh(edge)
        return _delivery_edge_payload(edge)

    @app.post("/v1/delivery-edges/{edge_id}/verify")
    def verify_delivery_edge(edge_id: str, session: Session = Depends(_db)):
        edge = session.get(m.DeliveryEdge, edge_id)
        if edge is None:
            raise HTTPException(status_code=404, detail="delivery edge not found")
        if edge.status not in {"recorded", "stale"}:
            raise HTTPException(status_code=409, detail="delivery edge is not verifiable")
        edge.status = "verified"
        edge.verified_by = "USR-SYSTEM"
        edge.verified_at = datetime.now(timezone.utc)
        _audit(session, "verify_delivery_edge", "delivery_edge", edge.id)
        session.commit()
        session.refresh(edge)
        return _delivery_edge_payload(edge)

    @app.get("/v1/test-recipes")
    def list_test_recipes(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.TestRecipe)
        if project_id is not None:
            statement = statement.where(
                m.TestRecipe.project_id == project_id
            )
        recipes = session.scalars(
            statement.order_by(m.TestRecipe.name, m.TestRecipe.id)
        ).all()
        return {
            "items": [
                _test_recipe_payload(session, recipe) for recipe in recipes
            ]
        }

    @app.get("/v1/test-recipes/{recipe_id}")
    def get_test_recipe(recipe_id: str, session: Session = Depends(_db)):
        recipe = session.get(m.TestRecipe, recipe_id)
        if recipe is None:
            raise HTTPException(status_code=404, detail="test recipe not found")
        revisions = session.scalars(
            select(m.TestRecipeRevision)
            .where(m.TestRecipeRevision.recipe_id == recipe_id)
            .order_by(m.TestRecipeRevision.revision_no)
        ).all()
        return {
            "recipe": _test_recipe_payload(session, recipe),
            "revisions": [
                _test_recipe_revision_payload(revision)
                for revision in revisions
            ],
        }

    @app.post("/v1/test-recipes", status_code=201)
    def create_test_recipe(
        payload: TestRecipeCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        obj = session.get(m.Object, payload.object_id)
        if obj is None or obj.project_id != payload.project_id:
            raise HTTPException(status_code=422, detail="unknown object_id")
        if (
            payload.drawing_revision_id
            and session.get(m.DrawingRevision, payload.drawing_revision_id)
            is None
        ):
            raise HTTPException(
                status_code=422, detail="unknown drawing_revision_id"
            )
        name = payload.name.strip()
        kind = payload.kind.strip()
        if not name or not kind:
            raise HTTPException(status_code=422, detail="name and kind are required")
        recipe_id = payload.id or "RCP-" + uuid4().hex[:12]
        if session.get(m.TestRecipe, recipe_id) is not None:
            raise HTTPException(status_code=409, detail="recipe ID already exists")
        recipe = m.TestRecipe(
            id=recipe_id,
            project_id=payload.project_id,
            name=name,
            object_id=payload.object_id,
            kind=kind,
            status="active",
        )
        session.add(recipe)
        session.flush()
        session.add(
            m.TestRecipeRevision(
                id="RCPREV-" + uuid4().hex[:12],
                recipe_id=recipe_id,
                revision_no=1,
                content=payload.content,
                drawing_revision_id=payload.drawing_revision_id,
                status="candidate",
                created_by="USR-SYSTEM",
            )
        )
        _audit(session, "create_test_recipe", "test_recipe", recipe.id)
        session.commit()
        session.refresh(recipe)
        return _test_recipe_payload(session, recipe)

    @app.post("/v1/test-recipes/{recipe_id}/revisions", status_code=201)
    def create_test_recipe_revision(
        recipe_id: str,
        payload: TestRecipeRevisionCreate,
        session: Session = Depends(_db),
    ):
        recipe = session.get(m.TestRecipe, recipe_id)
        if recipe is None:
            raise HTTPException(status_code=404, detail="test recipe not found")
        candidate = session.scalar(
            select(m.TestRecipeRevision.id)
            .where(
                m.TestRecipeRevision.recipe_id == recipe_id,
                m.TestRecipeRevision.status == "candidate",
            )
            .limit(1)
        )
        if candidate is not None:
            raise HTTPException(
                status_code=409, detail="recipe already has an active candidate"
            )
        if (
            payload.drawing_revision_id
            and session.get(m.DrawingRevision, payload.drawing_revision_id)
            is None
        ):
            raise HTTPException(
                status_code=422, detail="unknown drawing_revision_id"
            )
        revision = m.TestRecipeRevision(
            id="RCPREV-" + uuid4().hex[:12],
            recipe_id=recipe_id,
            parent_revision_id=recipe.current_revision_id,
            revision_no=_next_recipe_revision_no(session, recipe_id),
            content=payload.content,
            drawing_revision_id=payload.drawing_revision_id,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        session.commit()
        session.refresh(revision)
        return _test_recipe_revision_payload(revision)

    @app.post(
        "/v1/test-recipe-revisions/{revision_id}/review", status_code=201
    )
    def review_test_recipe_revision(
        revision_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.TestRecipeRevision, revision_id)
        if revision is None:
            raise HTTPException(
                status_code=404, detail="test recipe revision not found"
            )
        if revision.status != "candidate":
            raise HTTPException(
                status_code=409, detail="recipe revision is not a candidate"
            )
        recipe = session.get(m.TestRecipe, revision.recipe_id)
        if recipe is None:
            raise HTTPException(status_code=404, detail="test recipe not found")
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="test_recipe_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        if payload.decision == "accept":
            if (
                recipe.current_revision_id
                and recipe.current_revision_id != revision.id
            ):
                previous = session.get(
                    m.TestRecipeRevision, recipe.current_revision_id
                )
                if previous:
                    previous.status = "superseded"
            revision.status = "current"
            recipe.current_revision_id = revision.id
        else:
            revision.status = "rejected"
        _audit(
            session,
            "review_test_recipe_revision",
            "test_recipe_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "recipe_current_revision_id": recipe.current_revision_id,
        }

    @app.post("/v1/design-deliveries", status_code=201)
    def create_design_delivery(
        payload: DesignDeliveryCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        obj = session.get(m.Object, payload.object_id)
        if obj is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        retirement.usable(obj)
        if payload.tool_id and session.get(m.ToolManifest, payload.tool_id) is None:
            raise HTTPException(status_code=422, detail="unknown tool_id")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name is required")
        delivery_id = payload.id or "DLV-" + uuid4().hex[:12]
        if session.get(m.DesignDelivery, delivery_id) is not None:
            raise HTTPException(status_code=409, detail="delivery ID already exists")
        delivery = m.DesignDelivery(
            id=delivery_id,
            project_id=payload.project_id,
            object_id=payload.object_id,
            tool_id=payload.tool_id,
            name=name,
            status="draft",
        )
        session.add(delivery)
        session.commit()
        session.refresh(delivery)
        return {
            "id": delivery.id,
            "project_id": delivery.project_id,
            "object_id": delivery.object_id,
            "tool_id": delivery.tool_id,
            "name": delivery.name,
            "status": delivery.status,
            "current_revision_id": delivery.current_revision_id,
            "candidate_revision_id": delivery.candidate_revision_id,
        }

    @app.get("/v1/design-deliveries")
    def list_design_deliveries(
        project_id: str, session: Session = Depends(_db)
    ):
        deliveries = session.scalars(
            select(m.DesignDelivery)
            .where(m.DesignDelivery.project_id == project_id)
            .order_by(m.DesignDelivery.id)
        ).all()
        return {
            "items": [
                {
                    "id": item.id,
                    "evidence_kind": "placeholder" if (item.id, item.current_revision_id) in demo_deliveries else "project",
                    "object_id": item.object_id,
                    "name": item.name,
                    "status": item.status,
                    "current_revision_id": item.current_revision_id,
                    "candidate_revision_id": item.candidate_revision_id,
                }
                for item in deliveries
            ]
        }

    @app.post("/v1/design-deliveries/{delivery_id}/revisions", status_code=201)
    async def upload_design_delivery_revision(
        delivery_id: str,
        external_revision: str = Form(...),
        exported_at: str = Form(""),
        responsible: str = Form(""),
        units: str = Form(""),
        topcell: str = Form(""),
        layer_table: str = Form("{}"),
        port_list: str = Form("{}"),
        diff_note: str = Form(""),
        files: list[UploadFile] = File(...),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        delivery = session.get(m.DesignDelivery, delivery_id)
        if delivery is None:
            raise HTTPException(status_code=404, detail="design delivery not found")
        if delivery.candidate_revision_id:
            raise HTTPException(status_code=409, detail="delivery already has an active candidate")
        external_revision = external_revision.strip()
        if not external_revision:
            raise HTTPException(status_code=422, detail="external_revision is required")
        if not files:
            raise HTTPException(status_code=422, detail="at least one delivery file is required")

        exported = None
        if exported_at.strip():
            try:
                exported = datetime.fromisoformat(exported_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=422, detail="exported_at must be ISO 8601"
                ) from exc
            if exported.tzinfo is None:
                exported = exported.replace(tzinfo=timezone.utc)
        layer_data = _json_form(layer_table, "layer_table")
        port_data = _json_form(port_list, "port_list")

        revision = m.DesignDeliveryRevision(
            id="DREV-" + uuid4().hex[:12],
            delivery_id=delivery_id,
            parent_revision_id=delivery.current_revision_id,
            revision_no=_next_delivery_revision_no(session, delivery_id),
            external_revision=external_revision,
            exported_at=exported,
            responsible=responsible.strip(),
            units=units.strip(),
            topcell=topcell.strip(),
            layer_table=layer_data,
            port_list=port_data,
            diff_note=diff_note.strip(),
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        session.flush()
        for handle in files:
            upload = await request.app.state.storage.save_upload(handle)
            _add_artifact(session, upload)
            role = _delivery_file_role(upload.filename)
            session.add(
                m.DeliveryFile(
                    id="DF-" + uuid4().hex[:12],
                    delivery_revision_id=revision.id,
                    artifact_sha=upload.sha256,
                    role=role,
                    filename=upload.filename,
                    media_type=upload.media_type,
                    byte_size=upload.byte_size,
                )
            )
            _link_artifact(
                session, upload, "design_delivery_revision", revision.id, role
            )
        delivery.candidate_revision_id = revision.id
        delivery.status = "in_review"
        session.commit()
        session.refresh(revision)
        return _delivery_revision_payload(session, revision)

    @app.post("/v1/design-delivery-revisions/{revision_id}/validate", status_code=201)
    def validate_design_delivery_revision(
        revision_id: str,
        payload: DeliveryValidationRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        delivery = session.get(m.DesignDelivery, revision.delivery_id)
        if (
            delivery is None
            or delivery.candidate_revision_id != revision.id
            or revision.status != "candidate"
        ):
            raise HTTPException(status_code=409, detail="revision is not the active candidate")

        required = {"source", "units", "layers", "topcell", "ports", "diff"}
        if payload.decision == "accept":
            if set(payload.checks) != required:
                raise HTTPException(
                    status_code=422,
                    detail="all six delivery checks are required for acceptance",
                )
            if payload.checks.get("source") != "pass":
                raise HTTPException(status_code=422, detail="source check must pass")
            if payload.checks.get("units") not in {"pass", "na"}:
                raise HTTPException(status_code=422, detail="units check must pass or be na")
            if payload.checks.get("diff") not in {"pass", "na"}:
                raise HTTPException(status_code=422, detail="diff check must pass or be na")

        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="design_delivery_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks=payload.checks,
            note=payload.note.strip(),
        )
        session.add(review)
        for code, result in payload.checks.items():
            session.add(
                m.CheckItem(
                    id="CHK-" + uuid4().hex[:12],
                    review_id=review.id,
                    check_code=code,
                    result=result,
                    details={},
                )
            )

        if payload.decision == "accept":
            old_current = delivery.current_revision_id
            if old_current and old_current != revision.id:
                previous = session.get(m.DesignDeliveryRevision, old_current)
                if previous:
                    previous.status = "superseded"
            revision.status = "verified"
            delivery.current_revision_id = revision.id
            delivery.candidate_revision_id = None
            delivery.status = "verified"
        else:
            revision.status = "rejected"
            delivery.candidate_revision_id = None
            delivery.status = "verified" if delivery.current_revision_id else "rejected"

        _audit(
            session,
            "validate_design_delivery",
            "design_delivery_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "delivery_status": delivery.status,
            "checks": payload.checks,
        }

    @app.get("/v1/design-delivery-revisions/{revision_id}/checks")
    def get_delivery_revision_checks(
        revision_id: str, session: Session = Depends(_db)
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(
                status_code=404, detail="delivery revision not found"
            )
        reviews = session.scalars(
            select(m.ReviewRecord)
            .where(
                m.ReviewRecord.entity_type == "design_delivery_revision",
                m.ReviewRecord.entity_id == revision_id,
            )
            .order_by(m.ReviewRecord.created_at, m.ReviewRecord.id)
        ).all()
        review_ids = [review.id for review in reviews]
        items = (
            session.scalars(
                select(m.CheckItem)
                .where(m.CheckItem.review_id.in_(review_ids))
                .order_by(m.CheckItem.check_code)
            ).all()
            if review_ids
            else []
        )
        items_by_review: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            items_by_review.setdefault(item.review_id, []).append(
                {
                    "code": item.check_code,
                    "result": item.result,
                    "details": item.details,
                }
            )
        return {
            "revision_id": revision_id,
            "reviews": [
                {
                    "id": review.id,
                    "decision": review.decision,
                    "reviewer": review.reviewer,
                    "note": review.note,
                    "checks": review.checks,
                    "items": items_by_review.get(review.id, []),
                    "created_at": review.created_at,
                }
                for review in reviews
            ],
        }

    @app.get("/v1/design-deliveries/{delivery_id}")
    def get_design_delivery(delivery_id: str, session: Session = Depends(_db)):
        delivery = session.get(m.DesignDelivery, delivery_id)
        if delivery is None:
            raise HTTPException(status_code=404, detail="design delivery not found")
        revisions = session.scalars(
            select(m.DesignDeliveryRevision)
            .where(m.DesignDeliveryRevision.delivery_id == delivery_id)
            .order_by(m.DesignDeliveryRevision.revision_no)
        ).all()
        return {
            "delivery": {
                "id": delivery.id,
                "project_id": delivery.project_id,
                "object_id": delivery.object_id,
                "tool_id": delivery.tool_id,
                "name": delivery.name,
                "status": delivery.status,
                "current_revision_id": delivery.current_revision_id,
                "candidate_revision_id": delivery.candidate_revision_id,
            },
            "revisions": [
                _delivery_revision_payload(session, revision)
                for revision in revisions
            ],
        }

    @app.get("/v1/design-delivery-revisions/{revision_id}/inspection")
    def inspect_delivery_revision(
        revision_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        return {
            "revision_id": revision.id,
            "files": _inspect_delivery_revision(request, session, revision),
        }

    @app.post("/v1/design-delivery-revisions/{revision_id}/auto-check")
    def auto_check_delivery_revision(
        revision_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        inspections = _inspect_delivery_revision(request, session, revision)
        return {
            "revision_id": revision.id,
            "checks": _auto_delivery_checks(revision, inspections),
            "files": inspections,
        }

    @app.get("/v1/design-delivery-revisions/{revision_id}/layer-check")
    def layer_check_delivery_revision(
        revision_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        inspections = _inspect_delivery_revision(request, session, revision)
        return {
            "revision_id": revision.id,
            "layer_check": _layer_check(revision, inspections),
        }

    @app.get("/v1/design-delivery-revisions/{revision_id}/port-check")
    def port_check_delivery_revision(
        revision_id: str,
        position_tolerance: float = 0.001,
        edge_tolerance: float = 0.01,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        if not math.isfinite(position_tolerance) or position_tolerance < 0:
            raise HTTPException(
                status_code=422, detail="position_tolerance must be nonnegative"
            )
        if not math.isfinite(edge_tolerance) or edge_tolerance < 0:
            raise HTTPException(
                status_code=422, detail="edge_tolerance must be nonnegative"
            )
        inspections = _inspect_delivery_revision(request, session, revision)
        layer_pair = _declared_port_layer(revision)
        shape_ports = {}
        if layer_pair and not _detected_ports(inspections, layer_pair):
            shape_ports = _shape_ports(
                request,
                session,
                revision,
                inspections,
                layer_pair,
                position_tolerance,
                edge_tolerance,
            )
        return {
            "revision_id": revision.id,
            "port_check": _port_check(
                revision,
                inspections,
                position_tolerance,
                shape_ports=shape_ports,
            ),
        }

    @app.get("/v1/design-delivery-revisions/{revision_id}/port-shapes")
    def port_shapes_delivery_revision(
        revision_id: str,
        layer: int,
        datatype: int = 0,
        edge_tolerance: float = 0.01,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        if layer < 0 or datatype < 0:
            raise HTTPException(status_code=422, detail="layer and datatype must be nonnegative")
        if not math.isfinite(edge_tolerance) or edge_tolerance < 0:
            raise HTTPException(
                status_code=422, detail="edge_tolerance must be nonnegative"
            )
        inspections = _inspect_delivery_revision(request, session, revision)
        files = []
        for item in inspections:
            if item.get("format") != "gds" or item.get("status") != "parsed":
                continue
            path = request.app.state.storage.path_for(item["sha256"])
            try:
                result = inspect_gds_port_shapes(
                    path.read_bytes(), layer, datatype, edge_tolerance
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            files.append({"filename": item["filename"], **result})
        if not files:
            raise HTTPException(status_code=422, detail="no parsed GDS file in revision")
        return {
            "revision_id": revision.id,
            "layer": [layer, datatype],
            "files": files,
        }

    @app.post("/v1/design-delivery-revisions/{revision_id}/drc-check")
    def drc_check_delivery_revision(
        revision_id: str,
        payload: DrcCheckRequest,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        revision = session.get(m.DesignDeliveryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="delivery revision not found")
        if not payload.rules:
            raise HTTPException(status_code=422, detail="at least one rule is required")
        for rule in payload.rules:
            if not math.isfinite(rule.value):
                raise HTTPException(status_code=422, detail="rule value must be finite")
        inspections = _inspect_delivery_revision(request, session, revision)
        gds_files = [
            item
            for item in inspections
            if item.get("format") == "gds" and item.get("status") == "parsed"
        ]
        if not gds_files:
            raise HTTPException(status_code=422, detail="no parsed GDS file in revision")
        rules = [rule.model_dump() for rule in payload.rules]
        results = []
        for item in gds_files:
            path = request.app.state.storage.path_for(item["sha256"])
            try:
                result = check_gds(path.read_bytes(), rules)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            results.append({"filename": item["filename"], **result})
        if any(item["status"] == "blocked" for item in results):
            status = "blocked"
        elif any(item["status"] == "fail" for item in results):
            status = "fail"
        else:
            status = "pass"
        return {
            "revision_id": revision.id,
            "status": status,
            "passed": status == "pass",
            "files": results,
        }

    @app.get("/v1/design-deliveries/{delivery_id}/diff")
    def diff_design_delivery(
        delivery_id: str,
        from_revision_id: str | None = None,
        to_revision_id: str | None = None,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        delivery = session.get(m.DesignDelivery, delivery_id)
        if delivery is None:
            raise HTTPException(status_code=404, detail="design delivery not found")
        if from_revision_id or to_revision_id:
            if not from_revision_id or not to_revision_id:
                raise HTTPException(
                    status_code=422,
                    detail="both from_revision_id and to_revision_id are required",
                )
            base = session.get(m.DesignDeliveryRevision, from_revision_id)
            target = session.get(m.DesignDeliveryRevision, to_revision_id)
        else:
            base = (
                session.get(m.DesignDeliveryRevision, delivery.current_revision_id)
                if delivery.current_revision_id
                else None
            )
            target = (
                session.get(m.DesignDeliveryRevision, delivery.candidate_revision_id)
                if delivery.candidate_revision_id
                else None
            )
            if base is None or target is None:
                raise HTTPException(
                    status_code=422,
                    detail="current and candidate revisions are required",
                )
        if (
            base is None
            or target is None
            or base.delivery_id != delivery_id
            or target.delivery_id != delivery_id
        ):
            raise HTTPException(status_code=422, detail="revision does not belong to delivery")

        base_files = _inspect_delivery_revision(request, session, base)
        target_files = _inspect_delivery_revision(request, session, target)
        return {
            "delivery_id": delivery_id,
            "from_revision_id": base.id,
            "to_revision_id": target.id,
            **_delivery_diff(base_files, target_files),
        }

    @app.get("/v1/artifacts/{sha256}/download")
    def download_artifact(
        sha256: str,
        session: Session = Depends(_db),
        request: Request = None,
        actor: Actor = Depends(get_actor),
    ):
        try:
            path = request.app.state.storage.path_for(sha256)
        except ValueError:
            raise HTTPException(status_code=404, detail="artifact not found") from None
        artifact = session.get(m.Artifact, sha256)
        if artifact is None or not path.is_file():
            raise HTTPException(status_code=404, detail="artifact not found")
        link = session.scalar(
            select(m.ArtifactLink)
            .where(m.ArtifactLink.artifact_sha == sha256)
            .order_by(m.ArtifactLink.created_at.desc())
            .limit(1)
        )
        filename = link.filename if link else f"{sha256[:16]}.bin"
        return FileResponse(
            path,
            media_type=artifact.media_type,
            filename=filename,
        )

    @app.post("/v1/tools", status_code=201)
    def create_tool(
        payload: ToolManifestCreate,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("admin")),
    ):
        name = payload.name.strip()
        version = payload.version.strip()
        if not name or not version:
            raise HTTPException(status_code=422, detail="name and version are required")
        duplicate = session.scalar(
            select(m.ToolManifest.id).where(
                m.ToolManifest.name == name,
                m.ToolManifest.version == version,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="tool name/version already exists")
        tool_id = payload.id or "TOOL-" + uuid4().hex[:12]
        if session.get(m.ToolManifest, tool_id) is not None:
            raise HTTPException(status_code=409, detail="tool ID already exists")
        tool = m.ToolManifest(
            id=tool_id,
            name=name,
            version=version,
            environment=payload.environment,
            license=payload.license,
            capabilities=payload.capabilities,
            input_schema=payload.input_schema,
            output_schema=payload.output_schema,
            error_codes=payload.error_codes,
            owner=payload.owner,
            status="active",
        )
        session.add(tool)
        session.commit()
        session.refresh(tool)
        return _tool_payload(tool)

    @app.get("/v1/tools")
    def list_tools(status: str | None = None, session: Session = Depends(_db)):
        statement = select(m.ToolManifest)
        if status is not None:
            statement = statement.where(m.ToolManifest.status == status)
        tools = session.scalars(statement.order_by(m.ToolManifest.name)).all()
        return {"items": [_tool_payload(tool) for tool in tools]}

    @app.get("/v1/tools/{tool_id}")
    def get_tool(tool_id: str, session: Session = Depends(_db)):
        tool = session.get(m.ToolManifest, tool_id)
        if tool is None:
            raise HTTPException(status_code=404, detail="tool not found")
        return _tool_payload(tool)

    @app.post("/v1/tools/study-presets")
    def register_study_presets(
        session: Session = Depends(_db), actor: Actor = Depends(require_roles("admin")),
    ):
        study_jobs.check_actor(session, actor, {"admin"})
        return {"items": [_tool_payload(tool) for tool in study_jobs.register_profiles(session, actor.principal_id)]}

    @app.post("/v1/device/study-jobs", status_code=202)
    def enqueue_study(
        payload: Archive, actor: Contributor, response: Response, session: Session = Depends(_db)
    ):
        try:
            job, created = study_jobs.enqueue(session, storage, payload, actor)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not created:
            response.status_code = 200
        response.headers["Cache-Control"] = "no-store"
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/execute-study")
    def execute_study(
        job_id: str, session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("admin", "sim_engineer")),
    ):
        job = _job_or_404(session, job_id)
        study_jobs.check_actor(session, actor, study_jobs.WORKERS)
        return _job_payload(study_jobs.execute(session, storage, job, actor.principal_id))

    @app.post("/v1/jobs", status_code=201)
    def create_job(
        payload: JobCreate,
        response: Response,
        session: Session = Depends(_db),
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        if payload.tool_id:
            tool = session.get(m.ToolManifest, payload.tool_id)
            if tool is None:
                raise HTTPException(status_code=422, detail="unknown tool_id")
            if tool.status != "active":
                raise HTTPException(status_code=409, detail="tool is disabled")
        if payload.input_baseline_id:
            baseline = session.get(m.InputBaseline, payload.input_baseline_id)
            if baseline is None:
                raise HTTPException(status_code=422, detail="unknown input_baseline_id")
            if baseline.status != "frozen":
                raise HTTPException(status_code=409, detail="input baseline is not frozen")

        key = payload.idempotency_key.strip()
        if not key:
            raise HTTPException(status_code=422, detail="idempotency_key is required")
        if key.startswith("study:"):
            raise HTTPException(422, "该幂等键前缀保留给研究归档")
        existing = session.scalar(
            select(m.Job).where(m.Job.idempotency_key == key)
        )
        if existing is not None:
            response.status_code = 200
            return _job_payload(existing)

        input_sha = (payload.input_sha256 or "").strip() or _input_sha(payload)
        if len(input_sha) != 64 or any(char not in "0123456789abcdef" for char in input_sha):
            raise HTTPException(status_code=422, detail="input_sha256 must be a SHA-256 hex string")

        job = m.Job(
            id="JOB-" + uuid4().hex[:12],
            project_id=payload.project_id,
            type=payload.type,
            tool_id=payload.tool_id,
            input_baseline_id=payload.input_baseline_id,
            input_sha256=input_sha,
            parameters=payload.parameters,
            idempotency_key=key,
            status="queued",
            requested_by="USR-SYSTEM",
        )
        session.add(job)
        _audit(session, "create_job", "job", job.id)
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.get("/v1/jobs")
    def list_jobs(
        request: Request,
        project_id: str | None = None,
        status: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = select(m.Job)
        try:
            reader = get_actor(request)
            study_jobs.check_actor(session, reader)
        except HTTPException as exc:
            if exc.status_code not in (401, 403):
                raise
            statement = statement.where(m.Job.type != study_jobs.TYPE)
        else:
            if not (reader.roles & (study_jobs.WORKERS | {"reviewer"})):
                statement = statement.where(or_(m.Job.type != study_jobs.TYPE, m.Job.requested_by == reader.principal_id))
        if project_id is not None:
            statement = statement.where(m.Job.project_id == project_id)
        if status is not None:
            statement = statement.where(m.Job.status == status)
        jobs = session.scalars(statement.order_by(m.Job.created_at.desc())).all()
        return {"items": [_job_payload(job) for job in jobs]}

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str, request: Request, session: Session = Depends(_db)):
        job = _job_or_404(session, job_id)
        study_jobs.guard(session, request, job, "read")
        return _job_payload(job)

    @app.get("/v1/jobs/{job_id}/events")
    def list_job_events(job_id: str, request: Request, session: Session = Depends(_db)):
        study_jobs.guard(session, request, _job_or_404(session, job_id), "read")
        events = session.scalars(
            select(m.AuditEvent)
            .where(
                m.AuditEvent.entity_type == "job",
                m.AuditEvent.entity_id == job_id,
            )
            .order_by(m.AuditEvent.occurred_at, m.AuditEvent.id)
        ).all()
        return {
            "items": [
                {
                    "id": event.id,
                    "occurred_at": event.occurred_at,
                    "action": event.action,
                    "actor_id": event.actor_id,
                    "result": event.result,
                    "reason": event.reason,
                    "before_revision": event.before_revision,
                    "after_revision": event.after_revision,
                    "metadata": event.metadata_,
                }
                for event in events
            ]
        }

    @app.post("/v1/jobs/{job_id}/claim")
    def claim_job(job_id: str, request: Request, session: Session = Depends(_db)):
        job = _job_or_404(session, job_id)
        actor_id = study_jobs.guard(session, request, job, "execute")
        now = datetime.now(timezone.utc)
        if not session.execute(update(m.Job).where(m.Job.id == job.id, m.Job.status == "queued")
                               .values(status="running", started_at=now, heartbeat_at=now)).rowcount:
            raise HTTPException(status_code=409, detail="only a queued job can be claimed")
        _audit(session, "claim_job", "job", job.id, actor_id=actor_id or "USR-SYSTEM")
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/heartbeat")
    def heartbeat_job(job_id: str, request: Request, session: Session = Depends(_db)):
        job = _job_or_404(session, job_id)
        study_jobs.guard(session, request, job, "execute")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job has a heartbeat")
        job.heartbeat_at = datetime.now(timezone.utc)
        session.commit()
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/complete")
    def complete_job(
        job_id: str,
        payload: JobCompleteRequest,
        session: Session = Depends(_db),
    ):
        job = _job_or_404(session, job_id)
        if job.type == study_jobs.TYPE:
            raise HTTPException(409, "研究作业必须通过服务端重算归档")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job can complete")
        if payload.log_artifact_sha:
            sha = payload.log_artifact_sha.strip()
            if len(sha) != 64 or any(char not in "0123456789abcdef" for char in sha):
                raise HTTPException(status_code=422, detail="log_artifact_sha is invalid")
            if session.get(m.Artifact, sha) is None:
                raise HTTPException(status_code=422, detail="log artifact does not exist")
            job.log_artifact_sha = sha
        job.status = "completed"
        job.finished_at = datetime.now(timezone.utc)
        _audit(session, "complete_job", "job", job.id, payload.note)
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/fail")
    def fail_job(
        job_id: str,
        payload: JobFailRequest,
        session: Session = Depends(_db),
    ):
        job = _job_or_404(session, job_id)
        if job.type == study_jobs.TYPE:
            raise HTTPException(409, "研究作业只接受执行器失败或超时恢复")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job can fail")
        job.status = "failed"
        job.error_code = payload.error_code.strip()
        job.error_message = payload.error_message.strip()
        job.finished_at = datetime.now(timezone.utc)
        _audit(session, "fail_job", "job", job.id, payload.note)
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/block")
    def block_job(
        job_id: str,
        payload: JobBlockRequest,
        session: Session = Depends(_db),
    ):
        job = _job_or_404(session, job_id)
        if job.type == study_jobs.TYPE:
            raise HTTPException(409, "研究作业由执行器判断阻塞条件")
        if job.status not in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="job cannot be blocked")
        job.status = "blocked"
        job.error_code = payload.error_code.strip()
        job.error_message = payload.error_message.strip()
        _audit(session, "block_job", "job", job.id, payload.error_message)
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request, session: Session = Depends(_db)):
        job = _job_or_404(session, job_id)
        actor_id = study_jobs.guard(session, request, job, "cancel")
        if not session.execute(update(m.Job).where(
            m.Job.id == job.id, m.Job.status.in_(("queued", "running", "blocked"))
        ).values(status="cancelled", finished_at=datetime.now(timezone.utc))).rowcount:
            raise HTTPException(status_code=409, detail="job cannot be cancelled")
        _audit(session, "cancel_job", "job", job.id, actor_id=actor_id or "USR-SYSTEM")
        session.commit()
        session.refresh(job)
        return _job_payload(job)

    @app.post("/v1/simulation-runs", status_code=201)
    def create_simulation_run(
        payload: SimulationRunCreate,
        response: Response,
        session: Session = Depends(_db),
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        obj = session.get(m.Object, payload.object_id)
        if obj is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        retirement.usable(obj)
        if payload.contract_revision_id:
            contract_revision = session.get(
                m.ModelContractRevision, payload.contract_revision_id
            )
            if contract_revision is None:
                raise HTTPException(status_code=422, detail="unknown contract_revision_id")
            if contract_revision.status != "current":
                raise HTTPException(
                    status_code=422, detail="contract revision must be current"
                )

        if payload.mode == "job":
            material = {
                "project_id": payload.project_id,
                "object_id": payload.object_id,
                "kind": payload.kind,
                "parameters": payload.parameters,
                "contract_revision_id": payload.contract_revision_id,
            }
            digest = hashlib.sha256(
                json.dumps(
                    material,
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            key = (payload.idempotency_key or "").strip() or f"sim:{digest}"
            if key.startswith("study:"):
                raise HTTPException(422, "保留的归档作业键")
            existing = session.scalar(
                select(m.Job).where(m.Job.idempotency_key == key)
            )
            if existing is not None:
                response.status_code = 200
                run_id = session.scalar(
                    select(m.SimulationRun.id).where(
                        m.SimulationRun.job_id == existing.id
                    )
                )
                return {
                    "job_id": existing.id,
                    "status": existing.status,
                    "mode": "job",
                    "simulation_run_id": run_id,
                }
            job = m.Job(
                id="JOB-" + uuid4().hex[:12],
                project_id=payload.project_id,
                type="simulation",
                input_sha256=digest,
                parameters=material,
                idempotency_key=key,
                status="queued",
                requested_by="USR-SYSTEM",
            )
            session.add(job)
            _audit(session, "create_simulation_job", "job", job.id)
            session.commit()
            session.refresh(job)
            response.status_code = 202
            return {"job_id": job.id, "status": job.status, "mode": "job"}

        run, _ = _persist_simulation(
            session,
            project_id=payload.project_id,
            object_id=payload.object_id,
            kind=payload.kind,
            parameters=payload.parameters,
            contract_revision_id=payload.contract_revision_id,
        )
        _audit(session, "create_simulation_run", "simulation_run", run.id)
        session.commit()
        session.refresh(run)
        return _simulation_payload(session, run)

    @app.get("/v1/simulation-runs")
    def list_simulation_runs(
        project_id: str | None = None,
        object_id: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = select(m.SimulationRun)
        if project_id is not None:
            statement = statement.where(m.SimulationRun.project_id == project_id)
        if object_id is not None:
            statement = statement.where(m.SimulationRun.object_id == object_id)
        runs = session.scalars(
            statement.order_by(m.SimulationRun.created_at.desc())
        ).all()
        return {
            "items": [
                {
                    "id": run.id,
                    "evidence_kind": _simulation_evidence(run),
                    "object_id": run.object_id,
                    "kind": run.kind,
                    "solver": run.solver,
                    "solver_version": run.solver_version,
                    "status": run.status,
                    "calibration_status": run.calibration_status,
                    "input_sha256": run.input_sha256,
                    "created_at": run.created_at,
                }
                for run in runs
            ]
        }

    @app.get("/v1/simulation-runs/{run_id}")
    def get_simulation_run(run_id: str, session: Session = Depends(_db)):
        run = session.get(m.SimulationRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="simulation run not found")
        return _simulation_payload(session, run)

    @app.post("/v1/benchmark-cases", status_code=201)
    def create_benchmark_case(
        payload: BenchmarkCaseCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        if session.get(m.Object, payload.object_id) is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        if payload.tool_id and session.get(m.ToolManifest, payload.tool_id) is None:
            raise HTTPException(status_code=422, detail="unknown tool_id")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name is required")
        case = m.BenchmarkCase(
            id="BMK-" + uuid4().hex[:12],
            project_id=payload.project_id,
            name=name,
            object_id=payload.object_id,
            model_kind=payload.model_kind,
            inputs=payload.inputs,
            reference_outputs=payload.reference_outputs,
            tolerance=payload.tolerance,
            tool_id=payload.tool_id,
            tool_version=payload.tool_version,
            status="draft",
        )
        session.add(case)
        _audit(session, "create_benchmark_case", "benchmark_case", case.id)
        session.commit()
        session.refresh(case)
        return _benchmark_payload(case)

    @app.get("/v1/benchmark-cases")
    def list_benchmark_cases(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.BenchmarkCase)
        if project_id is not None:
            statement = statement.where(m.BenchmarkCase.project_id == project_id)
        cases = session.scalars(statement.order_by(m.BenchmarkCase.name)).all()
        return {"items": [_benchmark_payload(case) for case in cases]}

    @app.get("/v1/benchmark-cases/{case_id}")
    def get_benchmark_case(case_id: str, session: Session = Depends(_db)):
        case = session.get(m.BenchmarkCase, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="benchmark case not found")
        return _benchmark_payload(case)

    @app.post("/v1/benchmark-cases/{case_id}/approve")
    def approve_benchmark_case(
        case_id: str,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        case = session.get(m.BenchmarkCase, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="benchmark case not found")
        if case.status != "draft":
            raise HTTPException(status_code=409, detail="benchmark case is not a draft")
        case.status = "approved"
        case.approved_by = actor.principal_id
        case.approved_at = datetime.now(timezone.utc)
        _audit(
            session,
            "approve_benchmark_case",
            "benchmark_case",
            case.id,
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(case)
        return _benchmark_payload(case)

    @app.post("/v1/benchmark-cases/{case_id}/run", status_code=201)
    def run_benchmark_case(
        case_id: str,
        payload: BenchmarkRunRequest,
        session: Session = Depends(_db),
    ):
        case = session.get(m.BenchmarkCase, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="benchmark case not found")
        if case.status != "approved":
            raise HTTPException(status_code=409, detail="benchmark case is not approved")
        if not case.reference_outputs or not case.tolerance:
            raise HTTPException(
                status_code=422,
                detail="reference_outputs and tolerance are required",
            )

        if payload.simulation_run_id:
            run = session.get(m.SimulationRun, payload.simulation_run_id)
            if run is None:
                raise HTTPException(status_code=422, detail="unknown simulation_run_id")
            if run.status != "completed":
                raise HTTPException(status_code=409, detail="simulation run is not completed")
            if run.object_id != case.object_id:
                raise HTTPException(status_code=422, detail="simulation run object mismatch")
            if run.kind != case.model_kind:
                raise HTTPException(status_code=422, detail="simulation run kind mismatch")
        else:
            run, _ = _persist_simulation(
                session,
                project_id=case.project_id,
                object_id=case.object_id,
                kind=case.model_kind,
                parameters=case.inputs,
            )

        deviations: dict[str, Any] = {}
        passed = True
        for key, reference in case.reference_outputs.items():
            actual = _benchmark_value(run.result or {}, key)
            tolerance = case.tolerance.get(key)
            if tolerance is None:
                raise HTTPException(
                    status_code=422, detail=f"missing tolerance for {key}"
                )
            deviation = (
                abs(actual - reference) / abs(reference)
                if reference != 0
                else abs(actual - reference)
            )
            deviations[key] = {
                "reference": reference,
                "actual": actual,
                "relative_deviation": deviation,
                "tolerance": tolerance,
            }
            if deviation > tolerance:
                passed = False

        result = m.BenchmarkResult(
            id="BRES-" + uuid4().hex[:12],
            case_id=case.id,
            run_id=run.id,
            deviations=deviations,
            passed=passed,
        )
        session.add(result)
        _audit(session, "run_benchmark_case", "benchmark_case", case.id)
        session.commit()
        session.refresh(result)
        return {
            "id": result.id,
            "case_id": case.id,
            "run_id": run.id,
            "passed": result.passed,
            "deviations": result.deviations,
        }

    @app.post("/v1/parameters", status_code=201)
    def create_parameter(payload: ParameterCreate, session: Session = Depends(_db)):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        symbol = payload.symbol.strip()
        canonical_name = payload.canonical_name.strip()
        if not symbol or not canonical_name:
            raise HTTPException(status_code=422, detail="symbol and canonical_name are required")
        duplicate = session.scalar(
            select(m.ParameterDictionary.id).where(
                m.ParameterDictionary.project_id == payload.project_id,
                m.ParameterDictionary.symbol == symbol,
                m.ParameterDictionary.canonical_name == canonical_name,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="parameter already exists")
        parameter_id = payload.id or "PAR-" + uuid4().hex[:12]
        if session.get(m.ParameterDictionary, parameter_id) is not None:
            raise HTTPException(status_code=409, detail="parameter ID already exists")
        parameter = m.ParameterDictionary(
            id=parameter_id,
            project_id=payload.project_id,
            symbol=symbol,
            canonical_name=canonical_name,
            dimension=payload.dimension.strip(),
            canonical_unit=payload.canonical_unit.strip(),
            definition=payload.definition,
            source_ref=payload.source_ref,
            applicable_condition=payload.applicable_condition,
            adjudication_status=payload.adjudication_status,
            adjudicated_by=(
                "USR-SYSTEM" if payload.adjudication_status == "confirmed" else None
            ),
            adjudicated_at=(
                datetime.now(timezone.utc)
                if payload.adjudication_status == "confirmed"
                else None
            ),
        )
        session.add(parameter)
        session.commit()
        session.refresh(parameter)
        return _parameter_payload(parameter)

    @app.get("/v1/parameters")
    def list_parameters(
        project_id: str | None = None,
        adjudication_status: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = select(m.ParameterDictionary)
        if project_id is not None:
            statement = statement.where(m.ParameterDictionary.project_id == project_id)
        if adjudication_status is not None:
            statement = statement.where(
                m.ParameterDictionary.adjudication_status == adjudication_status
            )
        parameters = session.scalars(
            statement.order_by(m.ParameterDictionary.symbol)
        ).all()
        return {"items": [_parameter_payload(item) for item in parameters]}

    @app.get("/v1/parameters/{parameter_id}")
    def get_parameter(parameter_id: str, session: Session = Depends(_db)):
        parameter = session.get(m.ParameterDictionary, parameter_id)
        if parameter is None:
            raise HTTPException(status_code=404, detail="parameter not found")
        return _parameter_payload(parameter)

    @app.post("/v1/parameters/{parameter_id}/adjudicate")
    def adjudicate_parameter(
        parameter_id: str,
        payload: ParameterAdjudicateRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        parameter = session.get(m.ParameterDictionary, parameter_id)
        if parameter is None:
            raise HTTPException(status_code=404, detail="parameter not found")
        parameter.adjudication_status = payload.status
        parameter.adjudicated_by = actor.principal_id
        parameter.adjudicated_at = datetime.now(timezone.utc)
        _audit(
            session,
            "adjudicate_parameter",
            "parameter",
            parameter.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(parameter)
        return _parameter_payload(parameter)

    @app.post("/v1/samples", status_code=201)
    def create_sample(payload: SampleCreate, session: Session = Depends(_db)):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        obj = session.get(m.Object, payload.object_id)
        if obj is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        if obj.level != 2:
            raise HTTPException(status_code=422, detail="sample must belong to a level-2 module")
        serial = payload.serial_number.strip()
        if not serial:
            raise HTTPException(status_code=422, detail="serial_number is required")
        duplicate = session.scalar(
            select(m.Sample.id).where(
                m.Sample.project_id == payload.project_id,
                m.Sample.serial_number == serial,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="sample serial already exists")
        sample_id = payload.id or "SMP-" + uuid4().hex[:12]
        if session.get(m.Sample, sample_id) is not None:
            raise HTTPException(status_code=409, detail="sample ID already exists")
        sample = m.Sample(
            id=sample_id,
            project_id=payload.project_id,
            object_id=payload.object_id,
            serial_number=serial,
            notes=payload.notes.strip(),
            status="active",
        )
        session.add(sample)
        session.commit()
        session.refresh(sample)
        return _sample_payload(sample)

    @app.get("/v1/samples")
    def list_samples(project_id: str | None = None, session: Session = Depends(_db)):
        statement = select(m.Sample)
        if project_id is not None:
            statement = statement.where(m.Sample.project_id == project_id)
        samples = session.scalars(statement.order_by(m.Sample.id)).all()
        return {"items": [_sample_payload(item) for item in samples]}

    @app.post("/v1/measurement-runs", status_code=201)
    async def create_measurement_run(
        file: UploadFile = File(...),
        sample_id: str = Form(...),
        object_id: str = Form(...),
        kind: str = Form(...),
        measured_at: str = Form(...),
        temperature_k: float = Form(...),
        reference_plane: str = Form(...),
        power_dbm: float | None = Form(None),
        flux_phi0: float | None = Form(None),
        drawing_revision_id: str | None = Form(None),
        simulation_run_id: str | None = Form(None),
        notes: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        sample = session.get(m.Sample, sample_id)
        if sample is None:
            raise HTTPException(status_code=422, detail="unknown sample_id")
        if not _is_descendant(session, object_id, sample.object_id):
            raise HTTPException(
                status_code=422, detail="measurement object is outside the sample module"
            )
        supported = {"spectroscopy", "s21", "rabi", "t1", "t2", "t2echo", "other"}
        if kind not in supported:
            raise HTTPException(status_code=422, detail="unsupported measurement kind")
        if not math.isfinite(temperature_k) or temperature_k <= 0:
            raise HTTPException(
                status_code=422, detail="temperature_k must be positive and finite"
            )
        if power_dbm is not None and not math.isfinite(power_dbm):
            raise HTTPException(status_code=422, detail="power_dbm must be finite")
        if flux_phi0 is not None and not math.isfinite(flux_phi0):
            raise HTTPException(status_code=422, detail="flux_phi0 must be finite")
        plane = reference_plane.strip()
        if not plane:
            raise HTTPException(status_code=422, detail="reference_plane is required")
        timestamp = _parse_datetime(measured_at, "measured_at")
        if drawing_revision_id:
            revision = session.get(m.DrawingRevision, drawing_revision_id)
            if revision is None or revision.status != "verified":
                raise HTTPException(
                    status_code=422, detail="drawing revision must be verified"
                )
        if simulation_run_id:
            run = session.get(m.SimulationRun, simulation_run_id)
            if run is None or run.status != "completed" or run.object_id != object_id:
                raise HTTPException(
                    status_code=422,
                    detail="simulation run must match object and be completed",
                )

        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        measurement_id = "MEA-" + uuid4().hex[:12]
        measurement = m.MeasurementRun(
            id=measurement_id,
            sample_id=sample_id,
            object_id=object_id,
            kind=kind,
            measured_at=timestamp,
            temperature_k=temperature_k,
            power_dbm=power_dbm,
            reference_plane=plane,
            raw_artifact_sha=upload.sha256,
            filename=upload.filename,
            drawing_revision_id=drawing_revision_id or None,
            simulation_run_id=simulation_run_id or None,
            notes=notes.strip(),
            status="recorded",
            created_by="USR-SYSTEM",
        )
        session.add(measurement)
        if flux_phi0 is not None:
            session.add(
                m.MeasurementCondition(
                    id="COND-" + uuid4().hex[:12],
                    measurement_id=measurement_id,
                    name="flux_phi0",
                    value=flux_phi0,
                    unit="Phi0",
                )
            )
        _link_artifact(session, upload, "measurement_run", measurement.id, "raw")
        _audit(session, "create_measurement_run", "measurement_run", measurement.id)
        session.commit()
        session.refresh(measurement)
        return _measurement_payload(measurement, session)

    @app.get("/v1/measurement-runs")
    def list_measurement_runs(
        sample_id: str | None = None,
        object_id: str | None = None,
        project_id: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = select(m.MeasurementRun)
        if project_id is not None:
            statement = statement.join(m.Sample, m.MeasurementRun.sample_id == m.Sample.id).where(
                m.Sample.project_id == project_id
            )
        if sample_id is not None:
            statement = statement.where(m.MeasurementRun.sample_id == sample_id)
        if object_id is not None:
            statement = statement.where(m.MeasurementRun.object_id == object_id)
        measurements = session.scalars(
            statement.order_by(m.MeasurementRun.measured_at.desc())
        ).all()
        return {
            "items": [_measurement_payload(item, session) for item in measurements]
        }

    @app.get("/v1/measurement-runs/{measurement_id}")
    def get_measurement_run(measurement_id: str, session: Session = Depends(_db)):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        return _measurement_payload(measurement, session)

    @app.get("/v1/measurement-runs/{measurement_id}/conditions")
    def list_measurement_conditions(
        measurement_id: str, session: Session = Depends(_db)
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        conditions = session.scalars(
            select(m.MeasurementCondition)
            .where(m.MeasurementCondition.measurement_id == measurement_id)
            .order_by(m.MeasurementCondition.name)
        ).all()
        return {
            "items": [
                {
                    "name": item.name,
                    "value": item.value,
                    "unit": item.unit,
                    "source": item.source,
                    "note": item.note,
                }
                for item in conditions
            ]
        }

    @app.post("/v1/measurement-runs/{measurement_id}/conditions", status_code=201)
    def upsert_measurement_condition(
        measurement_id: str,
        payload: MeasurementConditionCreate,
        session: Session = Depends(_db),
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="condition name is required")
        if not math.isfinite(payload.value):
            raise HTTPException(status_code=422, detail="condition value must be finite")
        condition = session.scalar(
            select(m.MeasurementCondition)
            .where(
                m.MeasurementCondition.measurement_id == measurement_id,
                m.MeasurementCondition.name == name,
            )
            .limit(1)
        )
        if condition is None:
            condition = m.MeasurementCondition(
                id="COND-" + uuid4().hex[:12],
                measurement_id=measurement_id,
                name=name,
            )
            session.add(condition)
        condition.value = payload.value
        condition.unit = payload.unit
        condition.source = payload.source
        condition.note = payload.note
        _audit(
            session,
            "upsert_measurement_condition",
            "measurement_run",
            measurement_id,
            name,
        )
        session.commit()
        return {
            "name": condition.name,
            "value": condition.value,
            "unit": condition.unit,
            "source": condition.source,
            "note": condition.note,
        }

    @app.delete("/v1/measurement-runs/{measurement_id}/conditions/{name}")
    def delete_measurement_condition(
        measurement_id: str, name: str, session: Session = Depends(_db)
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        condition = session.scalar(
            select(m.MeasurementCondition)
            .where(
                m.MeasurementCondition.measurement_id == measurement_id,
                m.MeasurementCondition.name == name,
            )
            .limit(1)
        )
        if condition is None:
            raise HTTPException(status_code=404, detail="condition not found")
        session.delete(condition)
        _audit(
            session,
            "delete_measurement_condition",
            "measurement_run",
            measurement_id,
            name,
        )
        session.commit()
        return {"deleted": name}

    @app.get("/v1/measurement-runs/{measurement_id}/fits")
    def list_fits(measurement_id: str, session: Session = Depends(_db)):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        fits = session.scalars(
            select(m.FitResult)
            .where(m.FitResult.measurement_id == measurement_id)
            .order_by(m.FitResult.created_at, m.FitResult.id)
        ).all()
        return {"items": [_fit_payload(fit) for fit in fits]}

    @app.post("/v1/measurement-runs/{measurement_id}/fits", status_code=201)
    def create_fit(
        measurement_id: str, payload: FitCreate, session: Session = Depends(_db)
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        if payload.artifact_sha and session.get(m.Artifact, payload.artifact_sha) is None:
            raise HTTPException(status_code=422, detail="unknown artifact_sha")
        if payload.parent_fit_id:
            parent = session.get(m.FitResult, payload.parent_fit_id)
            if parent is None or parent.measurement_id != measurement_id:
                raise HTTPException(status_code=422, detail="parent fit does not match measurement")
        fit = m.FitResult(
            id="FIT-" + uuid4().hex[:12],
            measurement_id=measurement_id,
            parent_fit_id=payload.parent_fit_id,
            model_kind=payload.model_kind.strip(),
            parameters=payload.parameters,
            units=payload.units,
            uncertainty=payload.uncertainty,
            artifact_sha=payload.artifact_sha,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(fit)
        _audit(session, "create_fit", "fit_result", fit.id)
        session.commit()
        session.refresh(fit)
        return _fit_payload(fit)

    @app.post("/v1/fit-results/{fit_id}/review", status_code=201)
    def review_fit(
        fit_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        fit = session.get(m.FitResult, fit_id)
        if fit is None:
            raise HTTPException(status_code=404, detail="fit result not found")
        if fit.status != "candidate":
            raise HTTPException(status_code=409, detail="fit result is not a candidate")
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="fit_result",
            entity_id=fit.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        fit.status = "verified" if payload.decision == "accept" else "rejected"
        _audit(
            session,
            "review_fit",
            "fit_result",
            fit.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "fit_id": fit.id,
            "decision": review.decision,
            "fit_status": fit.status,
        }

    @app.get("/v1/calibration-records")
    def list_calibrations(
        parameter_id: str | None = None,
        target_object_id: str | None = None,
        status: str | None = None,
        session: Session = Depends(_db),
    ):
        statement = select(m.CalibrationRecord)
        if parameter_id is not None:
            statement = statement.where(
                m.CalibrationRecord.parameter_id == parameter_id
            )
        if target_object_id is not None:
            statement = statement.where(
                m.CalibrationRecord.target_object_id == target_object_id
            )
        if status is not None:
            statement = statement.where(m.CalibrationRecord.status == status)
        records = session.scalars(
            statement.order_by(
                m.CalibrationRecord.created_at.desc(),
                m.CalibrationRecord.id,
            )
        ).all()
        return {"items": [_calibration_payload(record) for record in records]}

    @app.post("/v1/calibration-records", status_code=201)
    def create_calibration(
        payload: CalibrationCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Object, payload.target_object_id) is None:
            raise HTTPException(status_code=422, detail="unknown target_object_id")
        if session.get(m.ParameterDictionary, payload.parameter_id) is None:
            raise HTTPException(status_code=422, detail="unknown parameter_id")
        if payload.fit_id:
            fit = session.get(m.FitResult, payload.fit_id)
            if fit is None:
                raise HTTPException(status_code=422, detail="unknown fit_id")
            if fit.status != "verified":
                raise HTTPException(status_code=422, detail="fit result must be verified")
        if not math.isfinite(payload.new_value):
            raise HTTPException(status_code=422, detail="new_value must be finite")
        if payload.previous_value is not None and not math.isfinite(payload.previous_value):
            raise HTTPException(status_code=422, detail="previous_value must be finite")
        record = m.CalibrationRecord(
            id="CAL-" + uuid4().hex[:12],
            target_object_id=payload.target_object_id,
            parameter_id=payload.parameter_id,
            fit_id=payload.fit_id,
            previous_value=payload.previous_value,
            new_value=payload.new_value,
            unit=payload.unit.strip(),
            condition=payload.condition,
            status="draft",
        )
        session.add(record)
        _audit(session, "create_calibration", "calibration_record", record.id)
        session.commit()
        session.refresh(record)
        return _calibration_payload(record)

    @app.post("/v1/calibration-records/{calibration_id}/approve")
    def approve_calibration(
        calibration_id: str,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        record = session.get(m.CalibrationRecord, calibration_id)
        if record is None:
            raise HTTPException(status_code=404, detail="calibration record not found")
        if record.status != "draft":
            raise HTTPException(status_code=409, detail="calibration record is not a draft")
        record.status = "approved"
        record.approved_by = actor.principal_id
        record.approved_at = datetime.now(timezone.utc)
        _audit(
            session,
            "approve_calibration",
            "calibration_record",
            record.id,
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(record)
        return _calibration_payload(record)

    @app.get("/v1/measurement-runs/{measurement_id}/comparison")
    def measurement_comparison(
        measurement_id: str,
        temperature_tolerance_k: float = 0.01,
        power_tolerance_db: float = 1.0,
        flux_tolerance_phi0: float = 0.001,
        session: Session = Depends(_db),
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        if (
            not math.isfinite(temperature_tolerance_k)
            or temperature_tolerance_k < 0
            or not math.isfinite(power_tolerance_db)
            or power_tolerance_db < 0
            or not math.isfinite(flux_tolerance_phi0)
            or flux_tolerance_phi0 < 0
        ):
            raise HTTPException(status_code=422, detail="tolerances must be nonnegative")
        return _comparison_payload(
            session,
            measurement,
            ComparisonMapping(),
            temperature_tolerance_k,
            power_tolerance_db,
            flux_tolerance_phi0,
        )

    @app.post("/v1/measurement-runs/{measurement_id}/comparison")
    def map_measurement_comparison(
        measurement_id: str,
        mapping: ComparisonMapping,
        temperature_tolerance_k: float = 0.01,
        power_tolerance_db: float = 1.0,
        flux_tolerance_phi0: float = 0.001,
        session: Session = Depends(_db),
    ):
        measurement = session.get(m.MeasurementRun, measurement_id)
        if measurement is None:
            raise HTTPException(status_code=404, detail="measurement not found")
        if (
            not math.isfinite(mapping.temperature_offset_k)
            or not math.isfinite(mapping.power_offset_db)
            or not math.isfinite(mapping.flux_offset_phi0)
        ):
            raise HTTPException(status_code=422, detail="mapping offsets must be finite")
        if (
            not math.isfinite(temperature_tolerance_k)
            or temperature_tolerance_k < 0
            or not math.isfinite(power_tolerance_db)
            or power_tolerance_db < 0
            or not math.isfinite(flux_tolerance_phi0)
            or flux_tolerance_phi0 < 0
        ):
            raise HTTPException(status_code=422, detail="tolerances must be nonnegative")
        return _comparison_payload(
            session,
            measurement,
            mapping,
            temperature_tolerance_k,
            power_tolerance_db,
            flux_tolerance_phi0,
        )

    def _saved_digest_matches(sha: str | None) -> bool:
        if not sha:
            return False
        try:
            with storage.path_for(sha).open("rb") as source:
                return hashlib.file_digest(source, "sha256").hexdigest() == sha
        except (OSError, ValueError):
            return False

    def _run_evidence_summary(session: Session, project_id: str | None) -> dict[str, Any]:
        # Publication coverage uses signed manifests only. Ordinary runs stay separate.
        from . import study_release
        published = study_release.history(session, storage, published=True) if project_id in (
            None, study_release.PROJECT) else []
        covered = sum(not i["problem"] for i in published)
        runs = select(m.SimulationRun).where(m.SimulationRun.status == "completed")
        if project_id is not None:
            runs = runs.where(m.SimulationRun.project_id == project_id)
        snapshots = set(session.execute(
            select(m.RunInputSnapshot.run_id, m.RunInputSnapshot.sha256)
            .where(m.RunInputSnapshot.run_id.in_(runs.with_only_columns(m.SimulationRun.id)))
        ).tuples())
        issues, total, excluded = [], 0, 0
        for run in session.scalars(runs.order_by(m.SimulationRun.id)):
            if _simulation_evidence(run) == "placeholder":
                excluded += 1
                continue
            total += 1
            missing = []
            if (run.id, run.input_sha256) not in snapshots:
                missing.append("input_snapshot")
            if not run.solver or not run.solver_version:
                missing.append("solver_version")
            if not run.result:
                missing.append("result")
            if missing:
                issues.append({"run_id": run.id, "missing": missing})
        return {"status": "observed" if published else "runs_only", "total": total, "excluded": excluded,
                "missing": len(issues), "issues": issues, "publication_total": len(published),
                "publication_covered": covered, "publication_coverage": covered/len(published) if published else None,
                "publication_issues": [{"id": i["id"],"reason": i["problem"]} for i in published if i["problem"]]}

    @app.get("/v1/provenance/coverage")
    def provenance_coverage(
        project_id: str | None = None,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer", "admin")),
    ):
        statement = select(m.DrawingRelease).where(
            m.DrawingRelease.status == "published"
        )
        if project_id is not None:
            statement = statement.join(
                m.Drawing, m.Drawing.id == m.DrawingRelease.drawing_id
            ).where(m.Drawing.project_id == project_id)
        releases = session.scalars(
            statement.order_by(m.DrawingRelease.id)
        ).all()
        items, excluded = [], []
        missing_count = 0
        for release in releases:
            revision = session.get(m.DrawingRevision, release.source_revision_id)
            kind = _drawing_evidence(revision)
            if release.pdf_artifact_sha == DUMMY_SHA:
                kind = "placeholder"
            elif demo_label(release.pdf_filename or ""):
                kind = "synthetic"
            if kind in ("placeholder", "synthetic"):
                excluded.append({"release_id": release.id, "evidence_kind": kind})
                continue
            missing = _release_provenance_missing(session, release)
            if not release.approved_by or not release.approved_at:
                missing.append("approval")
            if not revision or revision.drawing_id != release.drawing_id or not _saved_digest_matches(revision.artifact_sha):
                missing.append("source_file")
            if not _saved_digest_matches(release.pdf_artifact_sha):
                missing.append("pdf_file")
            baseline = session.get(m.InputBaseline, release.input_baseline_id)
            drawing = session.get(m.Drawing, release.drawing_id)
            if not baseline or not drawing or drawing.project_id != baseline.project_id or not session.scalar(
                select(m.BaselineItem.id).where(
                    m.BaselineItem.baseline_id == release.input_baseline_id,
                    m.BaselineItem.entity_type == "drawing",
                    m.BaselineItem.entity_id == release.drawing_id,
                    m.BaselineItem.revision_id == release.source_revision_id,
                )
            ):
                missing.append("baseline_source")
            complete = not missing
            if not complete:
                missing_count += 1
            items.append(
                {
                    "release_id": release.id,
                    "drawing_id": release.drawing_id,
                    "evidence_kind": kind,
                    "complete": complete,
                    "missing": missing,
                }
            )
        total = len(items)
        covered = total - missing_count
        return {
            "project_id": project_id,
            "total": total,
            "covered": covered,
            "missing": missing_count,
            "scope": "published_drawing_releases",
            "status": "observed" if total else "no_publications",
            "coverage": (covered / total) if total else None,
            "items": items,
            "excluded": excluded,
            "simulation_runs": _run_evidence_summary(session, project_id),
        }

    @app.get("/v1/provenance/{entity_type}/{entity_id}")
    def get_provenance(
        entity_type: str, entity_id: str, session: Session = Depends(_db)
    ):
        edges = session.scalars(
            select(m.ProvenanceEdge)
            .where(
                m.ProvenanceEdge.output_type == entity_type,
                m.ProvenanceEdge.output_id == entity_id,
            )
            .order_by(m.ProvenanceEdge.created_at)
        ).all()
        if entity_type == "drawing_release":
            release = session.get(m.DrawingRelease, entity_id)
            if release is None:
                raise HTTPException(status_code=404, detail="drawing release not found")
            missing = _release_provenance_missing(session, release)
            complete = not missing
        else:
            missing = []
            complete = bool(edges)
        return {
            "output": {"type": entity_type, "id": entity_id},
            "complete": complete,
            "missing": missing,
            "edges": [
                {
                    "id": edge.id,
                    "input_type": edge.input_type,
                    "input_id": edge.input_id,
                    "input_revision": edge.input_revision,
                    "artifact_sha": edge.artifact_sha,
                    "relation": edge.relation,
                    "tool_version": edge.tool_version,
                }
                for edge in edges
            ],
        }

    @app.post("/v1/jobs/{job_id}/execute-simulation")
    def execute_simulation_job(job_id: str, session: Session = Depends(_db)):
        job = _job_or_404(session, job_id)
        if job.type != "simulation":
            raise HTTPException(status_code=409, detail="job is not a simulation job")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job can execute")
        params = job.parameters or {}
        try:
            run, _ = _persist_simulation(
                session,
                project_id=params["project_id"],
                object_id=params["object_id"],
                kind=params["kind"],
                parameters=params.get("parameters", {}),
                contract_revision_id=params.get("contract_revision_id"),
                job_id=job.id,
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=422, detail=f"job parameters missing: {exc}"
            ) from exc
        job.status = "completed"
        job.finished_at = datetime.now(timezone.utc)
        _audit(session, "execute_simulation_job", "job", job.id)
        session.commit()
        session.refresh(job)
        session.refresh(run)
        return {
            "job": _job_payload(job),
            "simulation_run": _simulation_payload(session, run),
        }

    @app.post("/v1/drawing-releases/{release_id}/cad-jobs", status_code=202)
    def create_cad_job(
        release_id: str,
        response: Response,
        session: Session = Depends(_db),
    ):
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status not in {"draft", "signed"}:
            raise HTTPException(status_code=409, detail="release cannot accept a CAD job")
        drawing = session.get(m.Drawing, release.drawing_id)
        if drawing is None:
            raise HTTPException(status_code=404, detail="drawing not found")
        parameters = {
            "release_id": release.id,
            "drawing_revision_id": release.source_revision_id,
            "output_format": "pdf",
        }
        digest = hashlib.sha256(
            json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        key = f"cad:{release.id}:{release.source_revision_id}"
        existing = session.scalar(select(m.Job).where(m.Job.idempotency_key == key))
        if existing is not None:
            release.job_id = existing.id
            session.commit()
            response.status_code = 200
            return _job_payload(existing)
        job = m.Job(
            id="JOB-" + uuid4().hex[:12],
            project_id=drawing.project_id,
            type="cad_pdf",
            tool_id=study_jobs.cad_route(session, drawing.project_id, release.tool_id),
            input_baseline_id=release.input_baseline_id,
            input_sha256=digest,
            parameters=parameters,
            idempotency_key=key,
            status="queued",
            requested_by="USR-SYSTEM",
        )
        session.add(job)
        release.job_id = job.id
        _audit(session, "create_cad_job", "job", job.id)
        session.commit()
        session.refresh(job)
        response.status_code = 202
        return _job_payload(job)

    @app.post("/v1/jobs/{job_id}/complete-cad")
    async def complete_cad_job(
        job_id: str,
        file: UploadFile = File(...),
        log_artifact_sha: str | None = Form(None),
        note: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        job = _job_or_404(session, job_id)
        if job.type != "cad_pdf":
            raise HTTPException(status_code=409, detail="job is not a CAD job")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job can complete")
        params = job.parameters or {}
        release_id = params.get("release_id")
        if not release_id:
            raise HTTPException(status_code=422, detail="job has no release_id")
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status not in {"draft", "signed"}:
            raise HTTPException(status_code=409, detail="release cannot accept a PDF")

        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        release.pdf_artifact_sha = upload.sha256
        release.pdf_filename = upload.filename
        release.job_id = job.id
        _link_artifact(session, upload, "drawing_release", release.id, "pdf")
        _add_release_provenance(session, release)

        if log_artifact_sha:
            sha = log_artifact_sha.strip()
            if len(sha) != 64 or any(char not in "0123456789abcdef" for char in sha):
                raise HTTPException(status_code=422, detail="log_artifact_sha is invalid")
            if session.get(m.Artifact, sha) is None:
                raise HTTPException(status_code=422, detail="log artifact does not exist")
            job.log_artifact_sha = sha
        job.status = "completed"
        job.finished_at = datetime.now(timezone.utc)
        _audit(session, "complete_cad_job", "job", job.id, note)
        session.commit()
        session.refresh(job)
        session.refresh(release)
        return {
            "job": _job_payload(job),
            "release": _release_payload(release),
        }

    @app.post("/v1/jobs/recover-stale")
    def recover_stale_jobs(
        stale_seconds: int = 300,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("admin")),
    ):
        if stale_seconds < 1:
            raise HTTPException(status_code=422, detail="stale_seconds must be positive")
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=stale_seconds)
        running = session.scalars(
            select(m.Job).where(m.Job.status == "running")
        ).all()
        recovered: list[str] = []
        for job in running:
            heartbeat = job.heartbeat_at or job.started_at
            if heartbeat is None:
                stale = True
            else:
                if heartbeat.tzinfo is None:
                    heartbeat = heartbeat.replace(tzinfo=timezone.utc)
                stale = heartbeat < cutoff
            if not stale:
                continue
            if not session.execute(update(m.Job).where(
                m.Job.id == job.id, m.Job.status == "running", m.Job.heartbeat_at == job.heartbeat_at
            ).values(status="failed", error_code="WORKER_LOST", error_message="heartbeat timeout",
                     finished_at=now)).rowcount:
                continue
            _audit(
                session,
                "recover_stale_job",
                "job",
                job.id,
                "heartbeat timeout",
                actor_id=actor.principal_id,
            )
            recovered.append(job.id)
        session.commit()
        return {"recovered": recovered, "count": len(recovered)}

    @app.post("/v1/jobs/{job_id}/retry", status_code=201)
    def retry_job(
        job_id: str,
        response: Response,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("admin", "reviewer")),
    ):
        job = _job_or_404(session, job_id)
        if job.status not in {"failed", "blocked"}:
            raise HTTPException(
                status_code=409, detail="only a failed or blocked job can be retried"
            )
        key = (job.idempotency_key[:110] + ":retry:" + uuid4().hex[:8])[:128]
        if job.type == study_jobs.TYPE:
            study_jobs.check_actor(session, actor, {"reviewer", "admin"})
            key = study_jobs.retry_key(job)
            prior = session.scalar(select(m.Job).where(m.Job.idempotency_key == key, m.Job.type == job.type))
            if prior:
                response.status_code = 200
                return _job_payload(prior)
        replacement = m.Job(
            id="JOB-" + uuid4().hex[:12],
            project_id=job.project_id,
            type=job.type,
            tool_id=job.tool_id,
            input_baseline_id=job.input_baseline_id,
            input_sha256=job.input_sha256,
            parameters={**job.parameters, "phase": "pending"} if job.type == study_jobs.TYPE else job.parameters,
            idempotency_key=key,
            status="queued",
            requested_by=job.requested_by if job.type == study_jobs.TYPE else actor.principal_id,
        )
        session.add(replacement)
        _audit(
            session,
            "retry_job",
            "job",
            replacement.id,
            f"retry of {job.id}",
            actor_id=actor.principal_id,
        )
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            prior = session.scalar(select(m.Job).where(m.Job.idempotency_key == key, m.Job.type == study_jobs.TYPE))
            if job.type != study_jobs.TYPE or not prior:
                raise
            response.status_code = 200
            return _job_payload(prior)
        session.refresh(replacement)
        return _job_payload(replacement)

    @app.get("/v1/cad/adapter")
    def cad_adapter_status():
        return cad_adapter_payload()

    @app.post("/v1/jobs/{job_id}/execute-cad")
    def execute_cad_job(
        job_id: str,
        session: Session = Depends(_db),
        request: Request = None,
    ):
        job = _job_or_404(session, job_id)
        if job.type != "cad_pdf":
            raise HTTPException(status_code=409, detail="job is not a CAD job")
        if job.status != "running":
            raise HTTPException(status_code=409, detail="only a running job can execute")
        adapter = get_cad_adapter()
        status = adapter.status()
        route_error = study_jobs.cad_profile_error(session, job)
        if route_error or not status.available:
            job.status = "blocked"
            job.error_code = "CAD_ADAPTER_UNAVAILABLE"
            job.error_message = route_error or status.reason or "CAD adapter unavailable"
            _audit(session, "block_cad_job", "job", job.id, job.error_message)
            session.commit()
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "CAD_ADAPTER_UNAVAILABLE",
                    "message": job.error_message,
                    "adapter": cad_adapter_payload(),
                },
            )

        params = job.parameters or {}
        release_id = params.get("release_id")
        if not release_id:
            raise HTTPException(status_code=422, detail="job has no release_id")
        release = session.get(m.DrawingRelease, release_id)
        if release is None:
            raise HTTPException(status_code=404, detail="drawing release not found")
        if release.status not in {"draft", "signed"}:
            raise HTTPException(status_code=409, detail="release cannot accept a PDF")
        revision = session.get(m.DrawingRevision, release.source_revision_id)
        if revision is None:
            raise HTTPException(status_code=409, detail="source revision not found")
        source_path = request.app.state.storage.path_for(revision.artifact_sha)
        if not source_path.is_file():
            raise HTTPException(status_code=409, detail="source artifact file is missing")

        handle, output_name = tempfile.mkstemp(suffix=".pdf")
        os.close(handle)
        output_path = Path(output_name)
        try:
            try:
                execution = adapter.render_pdf(source_path, output_path)
            except CadAdapterUnavailable as exc:
                job.status = "blocked"
                job.error_code = "CAD_ADAPTER_UNAVAILABLE"
                job.error_message = str(exc)
                _audit(session, "block_cad_job", "job", job.id, job.error_message)
                session.commit()
                raise HTTPException(
                    status_code=409,
                    detail={"code": "CAD_ADAPTER_UNAVAILABLE", "message": str(exc)},
                ) from exc
            except CadExecutionError as exc:
                job.status = "failed"
                job.error_code = "CAD_EXECUTION_FAILED"
                job.error_message = str(exc)
                job.finished_at = datetime.now(timezone.utc)
                _audit(session, "fail_cad_job", "job", job.id, str(exc))
                session.commit()
                raise HTTPException(
                    status_code=502,
                    detail={
                        "code": "CAD_EXECUTION_FAILED",
                        "message": str(exc),
                        "stdout": exc.stdout[-2000:],
                        "stderr": exc.stderr[-2000:],
                    },
                ) from exc

            data = output_path.read_bytes()
            upload = request.app.state.storage.save_bytes(
                data,
                f"{Path(revision.filename).stem or 'drawing'}.pdf",
                "application/pdf",
            )
            _add_artifact(session, upload)
            release.pdf_artifact_sha = upload.sha256
            release.pdf_filename = upload.filename
            release.job_id = job.id
            _link_artifact(session, upload, "drawing_release", release.id, "pdf")
            _add_release_provenance(session, release)
            job.status = "completed"
            job.error_code = None
            job.error_message = None
            job.finished_at = datetime.now(timezone.utc)
            _audit(session, "execute_cad_job", "job", job.id)
            session.commit()
            session.refresh(job)
            session.refresh(release)
            return {
                "job": _job_payload(job),
                "release": _release_payload(release),
                "execution": execution,
            }
        finally:
            output_path.unlink(missing_ok=True)

    @app.post("/v1/requirements", status_code=201)
    def create_requirement(
        payload: RequirementCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        if payload.owner_object_id and session.get(m.Object, payload.owner_object_id) is None:
            raise HTTPException(status_code=422, detail="unknown owner_object_id")
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="title is required")
        requirement_id = payload.id or "REQ-" + uuid4().hex[:12]
        if session.get(m.Requirement, requirement_id) is not None:
            raise HTTPException(status_code=409, detail="requirement ID already exists")
        requirement = m.Requirement(
            id=requirement_id,
            project_id=payload.project_id,
            owner_object_id=payload.owner_object_id,
            title=title,
            source_ref=payload.source_ref,
            status="draft",
        )
        session.add(requirement)
        session.commit()
        session.refresh(requirement)
        return _requirement_payload(requirement, None)

    @app.get("/v1/requirements")
    def list_requirements(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.Requirement)
        if project_id is not None:
            statement = statement.where(m.Requirement.project_id == project_id)
        requirements = session.scalars(statement.order_by(m.Requirement.id)).all()
        items = []
        for requirement in requirements:
            revision = (
                session.get(m.RequirementRevision, requirement.current_revision_id)
                if requirement.current_revision_id
                else None
            )
            items.append(_requirement_payload(requirement, revision))
        return {"items": items}

    @app.get("/v1/requirements/{requirement_id}")
    def get_requirement(requirement_id: str, session: Session = Depends(_db)):
        requirement = session.get(m.Requirement, requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="requirement not found")
        revisions = session.scalars(
            select(m.RequirementRevision)
            .where(m.RequirementRevision.requirement_id == requirement_id)
            .order_by(m.RequirementRevision.revision_no)
        ).all()
        allocations = session.scalars(
            select(m.RequirementAllocation)
            .where(
                m.RequirementAllocation.requirement_revision_id.in_(
                    [revision.id for revision in revisions]
                )
            )
            .order_by(m.RequirementAllocation.created_at)
        ).all() if revisions else []
        current = (
            session.get(m.RequirementRevision, requirement.current_revision_id)
            if requirement.current_revision_id
            else None
        )
        return {
            "requirement": _requirement_payload(requirement, current),
            "revisions": [
                _requirement_revision_payload(revision) for revision in revisions
            ],
            "allocations": [
                _allocation_payload(allocation) for allocation in allocations
            ],
        }

    @app.post("/v1/requirements/{requirement_id}/revisions", status_code=201)
    def create_requirement_revision(
        requirement_id: str,
        payload: RequirementRevisionCreate,
        session: Session = Depends(_db),
    ):
        requirement = session.get(m.Requirement, requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="requirement not found")
        candidate = session.scalar(
            select(m.RequirementRevision.id)
            .where(
                m.RequirementRevision.requirement_id == requirement_id,
                m.RequirementRevision.status == "candidate",
            )
            .limit(1)
        )
        if candidate is not None:
            raise HTTPException(status_code=409, detail="requirement already has a candidate")
        values = [payload.target_value, payload.target_min, payload.target_max]
        if all(value is None for value in values):
            raise HTTPException(status_code=422, detail="a target value or range is required")
        if any(value is not None and not math.isfinite(value) for value in values):
            raise HTTPException(status_code=422, detail="target values must be finite")
        if (
            payload.target_min is not None
            and payload.target_max is not None
            and payload.target_min > payload.target_max
        ):
            raise HTTPException(status_code=422, detail="target_min exceeds target_max")
        unit = payload.unit.strip()
        if not unit:
            raise HTTPException(status_code=422, detail="unit is required")
        revision = m.RequirementRevision(
            id="RREV-" + uuid4().hex[:12],
            requirement_id=requirement_id,
            parent_revision_id=requirement.current_revision_id,
            revision_no=_next_requirement_revision_no(session, requirement_id),
            target_value=payload.target_value,
            target_min=payload.target_min,
            target_max=payload.target_max,
            unit=unit,
            condition=payload.condition,
            acceptance_rule=payload.acceptance_rule,
            source_page=payload.source_page,
            status="candidate",
            created_by="USR-SYSTEM",
        )
        session.add(revision)
        session.commit()
        session.refresh(revision)
        return _requirement_revision_payload(revision)

    @app.post("/v1/requirement-revisions/{revision_id}/review", status_code=201)
    def review_requirement_revision(
        revision_id: str,
        payload: SimpleReviewRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        revision = session.get(m.RequirementRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="requirement revision not found")
        if revision.status != "candidate":
            raise HTTPException(status_code=409, detail="revision is not a candidate")
        requirement = session.get(m.Requirement, revision.requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="requirement not found")
        reviewer = _reviewer(session, payload.reviewer, actor)
        review = m.ReviewRecord(
            id="RVW-" + uuid4().hex[:12],
            entity_type="requirement_revision",
            entity_id=revision.id,
            decision=payload.decision,
            reviewer=reviewer,
            checks={},
            note=payload.note.strip(),
        )
        session.add(review)
        if payload.decision == "accept":
            if requirement.current_revision_id:
                previous = session.get(
                    m.RequirementRevision, requirement.current_revision_id
                )
                if previous:
                    previous.status = "superseded"
            revision.status = "current"
            requirement.current_revision_id = revision.id
            requirement.status = "active"
        else:
            revision.status = "rejected"
            if requirement.current_revision_id is None:
                requirement.status = "draft"
        _audit(
            session,
            "review_requirement_revision",
            "requirement_revision",
            revision.id,
            payload.note,
            actor_id=actor.principal_id,
        )
        session.commit()
        return {
            "id": review.id,
            "revision_id": revision.id,
            "decision": review.decision,
            "revision_status": revision.status,
            "requirement_status": requirement.status,
        }

    @app.post(
        "/v1/requirement-revisions/{revision_id}/allocations",
        status_code=201,
    )
    def create_requirement_allocation(
        revision_id: str,
        payload: AllocationCreate,
        session: Session = Depends(_db),
    ):
        revision = session.get(m.RequirementRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="requirement revision not found")
        if revision.status != "current":
            raise HTTPException(status_code=409, detail="requirement revision is not current")
        if session.get(m.Object, payload.object_id) is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        duplicate = session.scalar(
            select(m.RequirementAllocation.id).where(
                m.RequirementAllocation.requirement_revision_id == revision.id,
                m.RequirementAllocation.object_id == payload.object_id,
                m.RequirementAllocation.allocation_type
                == payload.allocation_type,
                m.RequirementAllocation.status == "active",
            )
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=409, detail="allocation already exists"
            )
        allocation_id = payload.id or "RA-" + uuid4().hex[:12]
        if session.get(m.RequirementAllocation, allocation_id) is not None:
            raise HTTPException(status_code=409, detail="allocation ID already exists")
        allocation = m.RequirementAllocation(
            id=allocation_id,
            requirement_revision_id=revision.id,
            object_id=payload.object_id,
            allocation_type=payload.allocation_type,
            condition=payload.condition,
            status="active",
        )
        session.add(allocation)
        requirement = session.get(m.Requirement, revision.requirement_id)
        target = session.get(m.Object, payload.object_id)
        session.add(
            m.DependencyEdge(
                id="DEP-REQ-" + uuid4().hex[:12],
                project_id=requirement.project_id if requirement else "",
                source_type="requirement",
                source_id=revision.requirement_id,
                source_revision=revision.id,
                target_type="object",
                target_id=payload.object_id,
                target_revision=target.current_revision_id if target else None,
                edge_type="requirement_allocation",
                field_scope="target",
                condition=payload.condition,
                status="active",
                created_by="USR-SYSTEM",
            )
        )
        _audit(
            session,
            "create_requirement_allocation",
            "requirement_allocation",
            allocation.id,
        )
        session.commit()
        session.refresh(allocation)
        return _allocation_payload(allocation)

    @app.post("/v1/configurations", status_code=201)
    def create_configuration(
        payload: ConfigurationCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name is required")
        duplicate = session.scalar(
            select(m.Configuration.id).where(
                m.Configuration.project_id == payload.project_id,
                m.Configuration.name == name,
                m.Configuration.state == payload.state,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="configuration already exists")
        configuration_id = payload.id or "CFG-" + uuid4().hex[:12]
        if session.get(m.Configuration, configuration_id) is not None:
            raise HTTPException(status_code=409, detail="configuration ID already exists")
        configuration = m.Configuration(
            id=configuration_id,
            project_id=payload.project_id,
            name=name,
            state=payload.state,
            status="active",
        )
        session.add(configuration)
        session.commit()
        session.refresh(configuration)
        return _configuration_payload(configuration)

    @app.get("/v1/configurations")
    def list_configurations(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.Configuration)
        if project_id is not None:
            statement = statement.where(m.Configuration.project_id == project_id)
        configurations = session.scalars(
            statement.order_by(m.Configuration.name, m.Configuration.state)
        ).all()
        return {"items": [_configuration_payload(item) for item in configurations]}

    @app.get("/v1/objects/{object_id}/retirement-impact", dependencies=[Depends(get_actor)])
    def retirement_impact(object_id: str, session: Session = Depends(_db)):
        return retirement.impact(session, object_id)

    @app.post("/v1/objects/{object_id}/retire", status_code=201)
    def retire_object(object_id: str, payload: retirement.Replace, session: Session = Depends(_db),
                      actor: Actor = Depends(require_roles("reviewer", "admin"))):
        return retirement.retire(session, object_id, payload, actor)

    @app.get("/v1/configurations/{configuration_id}/replacement", dependencies=[Depends(get_actor)])
    def configuration_replacement(configuration_id: str, session: Session = Depends(_db)):
        if session.get(m.Configuration, configuration_id) is None:
            raise HTTPException(404, "configuration not found")
        return {"items": retirement.history(session, configuration_id)}

    @app.post("/v1/bom-items", status_code=201)
    def create_bom_item(payload: BomItemCreate, session: Session = Depends(_db)):
        configuration = session.get(m.Configuration, payload.configuration_id, with_for_update=True)
        if configuration is None:
            raise HTTPException(status_code=422, detail="unknown configuration_id")
        retirement.editable(configuration)
        if session.get_bind().dialect.name == "sqlite":
            # SQLite does not implement SELECT FOR UPDATE. Serialize against
            # retirement before checking the parent/child lifecycle.
            if session.execute(update(m.Configuration).where(
                m.Configuration.id == configuration.id, m.Configuration.status == "active"
            ).values(status="active")).rowcount != 1:
                raise HTTPException(409, "配置已冻结，请刷新")
        parent = session.get(m.Object, payload.parent_object_id, with_for_update=True)
        child = session.get(m.Object, payload.child_object_id, with_for_update=True)
        if parent is None or child is None:
            raise HTTPException(status_code=422, detail="unknown parent or child object")
        retirement.usable(parent)
        retirement.usable(child)
        if payload.parent_object_id == payload.child_object_id:
            raise HTTPException(status_code=422, detail="parent and child must differ")
        if (
            parent.project_id != configuration.project_id
            or child.project_id != configuration.project_id
        ):
            raise HTTPException(
                status_code=422,
                detail="parent and child must belong to the configuration project",
            )
        if not math.isfinite(payload.quantity) or payload.quantity < 0:
            raise HTTPException(status_code=422, detail="quantity must be finite and nonnegative")
        unit = payload.unit.strip()
        if not unit:
            raise HTTPException(status_code=422, detail="unit is required")
        serial_number = (payload.serial_number or "").strip() or None
        duplicate = select(m.BomItem.id).where(
            m.BomItem.configuration_id == configuration.id,
            m.BomItem.parent_object_id == parent.id,
            m.BomItem.child_object_id == child.id,
            m.BomItem.status == "active",
        )
        if serial_number is None:
            duplicate = duplicate.where(m.BomItem.serial_number.is_(None))
        else:
            duplicate = duplicate.where(m.BomItem.serial_number == serial_number)
        if session.scalar(duplicate.limit(1)) is not None:
            raise HTTPException(status_code=409, detail="BOM item already exists")
        edges = session.execute(
            select(m.BomItem.parent_object_id, m.BomItem.child_object_id).where(
                m.BomItem.configuration_id == configuration.id,
                m.BomItem.status == "active",
            )
        ).all()
        adjacency: dict[str, list[str]] = {}
        for parent_id, child_id in edges:
            adjacency.setdefault(parent_id, []).append(child_id)
        pending = [child.id]
        visited = {child.id}
        while pending:
            node = pending.pop()
            if node == parent.id:
                raise HTTPException(status_code=422, detail="BOM would create a cycle")
            for next_id in adjacency.get(node, []):
                if next_id not in visited:
                    visited.add(next_id)
                    pending.append(next_id)
        item_id = payload.id or "BOM-" + uuid4().hex[:12]
        if session.get(m.BomItem, item_id) is not None:
            raise HTTPException(status_code=409, detail="BOM item ID already exists")
        item = m.BomItem(
            id=item_id,
            configuration_id=configuration.id,
            parent_object_id=parent.id,
            child_object_id=child.id,
            quantity=payload.quantity,
            unit=unit,
            serial_number=serial_number,
            status="active",
        )
        session.add(item)
        session.commit()
        session.refresh(item)
        return _bom_payload(item)

    @app.get("/v1/bom-items")
    def list_bom_items(
        configuration_id: str, session: Session = Depends(_db)
    ):
        items = session.scalars(
            select(m.BomItem)
            .where(m.BomItem.configuration_id == configuration_id)
            .order_by(m.BomItem.id)
        ).all()
        return {"items": [_bom_payload(item) for item in items]}

    @app.post("/v1/object-definitions", status_code=201)
    def create_object_definition(
        payload: ObjectDefinitionCreate, session: Session = Depends(_db)
    ):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        name = payload.name.strip()
        kind = payload.kind.strip()
        if not name or not kind:
            raise HTTPException(status_code=422, detail="name and kind are required")
        definition_id = payload.id or "DEF-" + uuid4().hex[:12]
        if session.get(m.ObjectDefinition, definition_id) is not None:
            raise HTTPException(status_code=409, detail="definition ID already exists")
        definition = m.ObjectDefinition(
            id=definition_id,
            project_id=payload.project_id,
            name=name,
            kind=kind,
            attributes=payload.attributes,
            status="active",
        )
        session.add(definition)
        session.commit()
        session.refresh(definition)
        return {
            "id": definition.id,
            "project_id": definition.project_id,
            "name": definition.name,
            "kind": definition.kind,
            "attributes": definition.attributes,
            "status": definition.status,
        }

    @app.get("/v1/object-definitions")
    def list_object_definitions(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.ObjectDefinition)
        if project_id is not None:
            statement = statement.where(
                m.ObjectDefinition.project_id == project_id
            )
        definitions = session.scalars(
            statement.order_by(m.ObjectDefinition.name)
        ).all()
        return {
            "items": [
                {
                    "id": item.id,
                    "project_id": item.project_id,
                    "name": item.name,
                    "kind": item.kind,
                    "attributes": item.attributes,
                    "status": item.status,
                }
                for item in definitions
            ]
        }

    @app.get("/v1/object-definitions/{definition_id}")
    def get_object_definition(
        definition_id: str, session: Session = Depends(_db)
    ):
        definition = session.get(m.ObjectDefinition, definition_id)
        if definition is None:
            raise HTTPException(status_code=404, detail="object definition not found")
        instances = session.scalars(
            select(m.Object)
            .where(m.Object.definition_id == definition_id)
            .order_by(m.Object.id)
        ).all()
        return {
            "definition": {
                "id": definition.id,
                "project_id": definition.project_id,
                "name": definition.name,
                "kind": definition.kind,
                "attributes": definition.attributes,
                "status": definition.status,
            },
            "instances": [
                {
                    "id": item.id,
                    "name": item.name,
                    "level": item.level,
                    "parent_id": item.parent_id,
                }
                for item in instances
            ],
        }

    @app.get("/v1/objects/{object_id}/trace")
    def object_trace(object_id: str, session: Session = Depends(_db)):
        obj = session.get(m.Object, object_id)
        if obj is None:
            raise HTTPException(status_code=404, detail="object not found")

        ancestors = []
        current = obj
        seen: set[str] = set()
        while current.parent_id and current.parent_id not in seen:
            seen.add(current.parent_id)
            parent = session.get(m.Object, current.parent_id)
            if parent is None:
                break
            ancestors.append(
                {
                    "id": parent.id,
                    "name": parent.name,
                    "level": parent.level,
                    "kind": parent.kind,
                }
            )
            current = parent
        ancestors.reverse()

        children = session.scalars(
            select(m.Object).where(m.Object.parent_id == object_id)
        ).all()

        ports = session.scalars(
            select(m.Port).where(m.Port.object_id == object_id)
        ).all()
        port_payload = []
        for port in ports:
            revision = (
                session.get(m.PortRevision, port.current_revision_id)
                if port.current_revision_id
                else None
            )
            port_payload.append(
                {
                    "id": port.id,
                    "name": port.name,
                    "current_revision_id": port.current_revision_id,
                    "candidate_revision_id": port.candidate_revision_id,
                    "direction": revision.direction if revision else None,
                    "medium": revision.medium if revision else None,
                    "unit": revision.unit if revision else None,
                    "reference_plane": revision.reference_plane if revision else None,
                }
            )

        contracts = session.scalars(
            select(m.ModelContract).where(m.ModelContract.owner_object_id == object_id)
        ).all()
        contract_payload = []
        for contract in contracts:
            revision = (
                session.get(m.ModelContractRevision, contract.current_revision_id)
                if contract.current_revision_id
                else None
            )
            contract_payload.append(
                {
                    "id": contract.id,
                    "name": contract.name,
                    "current_revision_id": contract.current_revision_id,
                    "calibration_status": revision.calibration_status if revision else None,
                    "outputs": revision.outputs if revision else [],
                }
            )

        drawings = session.scalars(
            select(m.Drawing).where(m.Drawing.object_id == object_id)
        ).all()
        drawing_payload = [
            {
                "id": drawing.id,
                "number": drawing.number,
                "title": drawing.title,
                "kind": drawing.kind,
                "status": drawing.status,
                "current_revision_id": drawing.current_revision_id,
                "candidate_revision_id": drawing.candidate_revision_id,
            }
            for drawing in drawings
        ]

        simulations = session.scalars(
            select(m.SimulationRun).where(m.SimulationRun.object_id == object_id)
        ).all()
        simulation_payload = [
            {
                "id": run.id,
                "evidence_kind": _simulation_evidence(run),
                "kind": run.kind,
                "status": run.status,
                "solver": run.solver,
                "solver_version": run.solver_version,
                "calibration_status": run.calibration_status,
                "input_sha256": run.input_sha256,
            }
            for run in simulations
        ]

        measurements = session.scalars(
            select(m.MeasurementRun).where(m.MeasurementRun.object_id == object_id)
        ).all()
        measurement_payload = [
            _measurement_payload(measurement, session)
            for measurement in measurements
        ]

        dependencies = session.scalars(
            select(m.DependencyEdge).where(
                (
                    (m.DependencyEdge.source_type == "object")
                    & (m.DependencyEdge.source_id == object_id)
                )
                | (
                    (m.DependencyEdge.target_type == "object")
                    & (m.DependencyEdge.target_id == object_id)
                )
            )
        ).all()
        dependency_payload = [
            {
                "id": edge.id,
                "source_type": edge.source_type,
                "source_id": edge.source_id,
                "target_type": edge.target_type,
                "target_id": edge.target_id,
                "edge_type": edge.edge_type,
                "field_scope": edge.field_scope,
                "status": edge.status,
            }
            for edge in dependencies
        ]

        missing = []
        for drawing in drawings:
            if drawing.current_revision_id:
                revision = session.get(m.DrawingRevision, drawing.current_revision_id)
                if revision is None or session.get(m.Artifact, revision.artifact_sha) is None:
                    missing.append(f"drawing:{drawing.id}")
        for measurement in measurements:
            if session.get(m.Artifact, measurement.raw_artifact_sha) is None:
                missing.append(f"measurement:{measurement.id}")

        return {
            "object": {
                "id": obj.id,
                "name": obj.name,
                "level": obj.level,
                "kind": obj.kind,
                "definition_id": obj.definition_id,
                "configuration_id": obj.configuration_id,
                "lifecycle_status": obj.lifecycle_status,
                "parent_id": obj.parent_id,
                "current_revision_id": obj.current_revision_id,
            },
            "ancestors": ancestors,
            "children": [
                {"id": child.id, "name": child.name, "level": child.level}
                for child in children
            ],
            "ports": port_payload,
            "model_contracts": contract_payload,
            "drawings": drawing_payload,
            "simulations": simulation_payload,
            "measurements": measurement_payload,
            "dependencies": dependency_payload,
            "provenance": {"complete": not missing, "missing": missing},
        }

    @app.post("/v1/change-requests", response_model=ChangeOut, status_code=201)
    def create_change(payload: ChangeCreate, session: Session = Depends(_db)):
        if session.get(m.Project, payload.project_id) is None:
            raise HTTPException(status_code=422, detail="unknown project_id")
        change = m.ChangeRequest(
            id="CHG-" + uuid4().hex[:12],
            project_id=payload.project_id,
            change_type=payload.change_type,
            entity_type=payload.entity_type,
            entity_id=payload.entity_id,
            base_revision_id=payload.base_revision_id,
            scope=payload.scope,
            reason=payload.reason,
            affected_refs=payload.affected_refs,
            status="draft",
            created_by="USR-SYSTEM",
        )
        session.add(change)
        try:
            session.commit()
        except Exception as exc:  # active change uniqueness and FK errors
            session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.refresh(change)
        return ChangeOut.model_validate(change)

    @app.get("/v1/change-requests", response_model=ChangeListOut)
    def list_changes(
        project_id: str | None = None, session: Session = Depends(_db)
    ):
        statement = select(m.ChangeRequest)
        if project_id is not None:
            statement = statement.where(m.ChangeRequest.project_id == project_id)
        changes = session.scalars(
            statement.order_by(m.ChangeRequest.created_at.desc(), m.ChangeRequest.id)
        ).all()
        return ChangeListOut(
            items=[ChangeOut.model_validate(change) for change in changes]
        )

    @app.get("/v1/change-requests/{change_id}", response_model=ChangeOut)
    def get_change(change_id: str, session: Session = Depends(_db)):
        change = session.get(m.ChangeRequest, change_id)
        if change is None:
            raise HTTPException(status_code=404, detail="change request not found")
        return ChangeOut.model_validate(change)

    @app.post(
        "/v1/change-requests/{change_id}/impact",
        response_model=ImpactAssessmentOut,
        status_code=201,
    )
    def run_impact(
        change_id: str, payload: ImpactRequest, session: Session = Depends(_db)
    ):
        change = session.get(m.ChangeRequest, change_id)
        if change is None:
            raise HTTPException(status_code=404, detail="change request not found")
        try:
            assessment = calculate_impact(session, change_id, payload.field_diff)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _assessment_out(session, assessment)

    @app.get(
        "/v1/impact-assessments",
        response_model=ImpactAssessmentListOut,
    )
    def list_impact_assessments(
        change_id: str, session: Session = Depends(_db)
    ):
        assessments = session.scalars(
            select(m.ImpactAssessment)
            .where(m.ImpactAssessment.change_id == change_id)
            .order_by(m.ImpactAssessment.created_at.desc(), m.ImpactAssessment.id)
        ).all()
        return ImpactAssessmentListOut(
            items=[
                _assessment_out(session, assessment)
                for assessment in assessments
            ]
        )

    @app.get(
        "/v1/impact-assessments/{assessment_id}",
        response_model=ImpactAssessmentOut,
    )
    def get_impact(assessment_id: str, session: Session = Depends(_db)):
        assessment = session.get(m.ImpactAssessment, assessment_id)
        if assessment is None:
            raise HTTPException(status_code=404, detail="impact assessment not found")
        return _assessment_out(session, assessment)

    @app.post(
        "/v1/impact-assessments/{assessment_id}/confirm",
        response_model=ImpactAssessmentOut,
    )
    def confirm_impact(
        assessment_id: str,
        payload: ImpactConfirmRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer")),
    ):
        assessment = session.get(m.ImpactAssessment, assessment_id)
        if assessment is None:
            raise HTTPException(status_code=404, detail="impact assessment not found")
        if assessment.status != "calculated":
            raise HTTPException(
                status_code=409, detail="only a calculated assessment can be confirmed"
            )

        assessment.status = "confirmed"
        assessment.confirmed_by = actor.principal_id
        assessment.confirmed_at = datetime.now(timezone.utc)
        for item in load_impact_items(session, assessment.id):
            item.confirmed = True
            item.confirmation_note = payload.note

        session.add(
            m.AuditEvent(
                id="EVT-" + uuid4().hex[:12],
                actor_id=actor.principal_id,
                actor_role="reviewer",
                action="confirm_impact",
                entity_type="impact_assessment",
                entity_id=assessment.id,
                result="success",
                reason=payload.note,
            )
        )
        session.commit()
        session.refresh(assessment)
        return _assessment_out(session, assessment)

    @app.post(
        "/v1/impact-items/{item_id}/override",
        response_model=ImpactItemOut,
    )
    def override_impact_item(
        item_id: str,
        payload: ImpactOverrideRequest,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer", "admin")),
    ):
        item = session.get(m.ImpactItem, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="impact item not found")
        assessment = session.get(m.ImpactAssessment, item.assessment_id)
        if assessment is None:
            raise HTTPException(status_code=404, detail="impact assessment not found")
        if assessment.status not in {"calculated", "confirmed"}:
            raise HTTPException(
                status_code=409,
                detail="only calculated or confirmed assessments can be overridden",
            )
        previous = item.classification
        if item.original_classification is None:
            item.original_classification = previous
        item.classification = payload.classification
        item.overridden_by = actor.principal_id
        item.overridden_at = datetime.now(timezone.utc)
        item.override_note = payload.note.strip()
        _audit(
            session,
            "override_impact_item",
            "impact_item",
            item.id,
            f"{previous}->{payload.classification}: {payload.note.strip()}",
            actor_id=actor.principal_id,
        )
        session.commit()
        session.refresh(item)
        return ImpactItemOut.model_validate(item)

    @app.get("/v1/audit-events")
    def list_audit_events(
        entity_type: str | None = None,
        entity_id: str | None = None,
        action: str | None = None,
        actor_id: str | None = None,
        limit: int = 100,
        session: Session = Depends(_db),
        actor: Actor = Depends(require_roles("reviewer", "admin")),
    ):
        limit = max(1, min(limit, 500))
        statement = select(m.AuditEvent)
        if entity_type is not None:
            statement = statement.where(m.AuditEvent.entity_type == entity_type)
        if entity_id is not None:
            statement = statement.where(m.AuditEvent.entity_id == entity_id)
        if action is not None:
            statement = statement.where(m.AuditEvent.action == action)
        if actor_id is not None:
            statement = statement.where(m.AuditEvent.actor_id == actor_id)
        events = session.scalars(
            statement.order_by(
                m.AuditEvent.occurred_at.desc(), m.AuditEvent.id.desc()
            ).limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": event.id,
                    "occurred_at": event.occurred_at,
                    "actor_id": event.actor_id,
                    "actor_role": event.actor_role,
                    "action": event.action,
                    "entity_type": event.entity_type,
                    "entity_id": event.entity_id,
                    "result": event.result,
                    "reason": event.reason,
                    "metadata": event.metadata_,
                }
                for event in events
            ]
        }

    return app
