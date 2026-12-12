"""HTTP API for engineering structure and immutable drawing delivery."""

from __future__ import annotations

import os
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .db import make_session_factory, route_for_kind
from .interfaces import router as interfaces_router
from .compute import run_rabi, run_transmon
from .models import (
    Artifact,
    Drawing,
    DrawingChange,
    DrawingRevision,
    ModelDelivery,
    Measurement,
    ObjectNode,
    PortConnection,
    RevisionReview,
    Sample,
    SimulationRun,
)
from .pdf_export import build_release_summary_pdf, render_dxf_draft_pdf
from .schemas import (
    ChangeCreate,
    ChangeOut,
    ConnectionOut,
    DeliveryOut,
    DrawingCreate,
    DrawingOut,
    MeasurementOut,
    NodeCreate,
    NodeOut,
    RevisionOut,
    ReviewCreate,
    ReviewOut,
    SampleCreate,
    SampleOut,
    SimulationCreate,
    SimulationOut,
)
from .storage import ArtifactStore, StoredUpload


PACKAGE_DIR = Path(__file__).resolve().parents[1]


def _db(request: Request):
    with request.app.state.sessions() as session:
        yield session


def _drawing_or_404(session: Session, drawing_id: str) -> Drawing:
    drawing = session.get(Drawing, drawing_id)
    if drawing is None:
        raise HTTPException(status_code=404, detail="drawing not found")
    return drawing


def _add_artifact(session: Session, upload: StoredUpload) -> None:
    if session.get(Artifact, upload.sha256) is None:
        session.add(
            Artifact(
                sha256=upload.sha256,
                filename=upload.filename,
                media_type=upload.media_type,
                byte_size=upload.byte_size,
            )
        )


def _new_revision(
    session: Session,
    drawing: Drawing,
    upload: StoredUpload,
    source_revision: str,
    notes: str,
    change: DrawingChange | None,
) -> DrawingRevision:
    source_revision = source_revision.strip()
    if not source_revision:
        raise HTTPException(status_code=422, detail="source_revision is required")
    _add_artifact(session, upload)
    revision = DrawingRevision(
        id="REV-" + uuid4().hex[:12],
        drawing_id=drawing.id,
        parent_revision_id=(
            change.base_revision_id if change else
            drawing.candidate_revision or drawing.current_revision
        ),
        change_id=change.id if change else None,
        source_revision=source_revision,
        artifact_sha=upload.sha256,
        filename=upload.filename,
        notes=notes.strip(),
        status="candidate_unverified",
    )
    session.add(revision)
    drawing.candidate_revision = revision.id
    drawing.status = "candidate_review"
    if change is not None:
        change.status = "candidate_review"
    session.commit()
    session.refresh(revision)
    return revision


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    selected = data_dir or os.getenv("PLATFORM_DATA_DIR")
    data_path = Path(selected) if selected else PACKAGE_DIR / "data"
    data_path = data_path.resolve()
    sessions = make_session_factory(data_path)
    storage = ArtifactStore(data_path)

    app = FastAPI(
        title="QubitAtlas · 超导量子工程设计与仿真平台",
        version="0.1.0",
    )
    app.state.sessions = sessions
    app.state.storage = storage
    app.state.data_dir = data_path
    app.include_router(interfaces_router)

    static_path = PACKAGE_DIR / "static"
    static_path.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_path), name="static")

    @app.get("/")
    def index():
        index_path = static_path / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=503, detail="web UI is not built yet")
        return FileResponse(index_path)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/structure")
    def structure(session: Session = Depends(_db)):
        nodes = session.scalars(
            select(ObjectNode).order_by(ObjectNode.level, ObjectNode.id)
        ).all()
        connections = session.scalars(
            select(PortConnection).order_by(PortConnection.id)
        ).all()
        deliveries = session.scalars(
            select(ModelDelivery).order_by(ModelDelivery.id)
        ).all()
        return {
            "nodes": [NodeOut.model_validate(item) for item in nodes],
            "connections": [
                ConnectionOut.model_validate(item) for item in connections
            ],
            "deliveries": [DeliveryOut.model_validate(item) for item in deliveries],
        }

    @app.get("/api/objects/{object_id}")
    def object_detail(object_id: str, session: Session = Depends(_db)):
        node = session.get(ObjectNode, object_id)
        if node is None:
            raise HTTPException(status_code=404, detail="object not found")
        children = session.scalars(
            select(ObjectNode).where(ObjectNode.parent_id == object_id)
            .order_by(ObjectNode.name)
        ).all()
        connections = session.scalars(
            select(PortConnection).where(
                or_(
                    PortConnection.from_object_id == object_id,
                    PortConnection.to_object_id == object_id,
                )
            )
        ).all()
        deliveries = session.scalars(
            select(ModelDelivery).where(
                or_(
                    ModelDelivery.from_object_id == object_id,
                    ModelDelivery.to_object_id == object_id,
                )
            )
        ).all()
        return {
            "object": NodeOut.model_validate(node),
            "children": [NodeOut.model_validate(item) for item in children],
            "connections": [
                ConnectionOut.model_validate(item) for item in connections
            ],
            "deliveries": [DeliveryOut.model_validate(item) for item in deliveries],
        }

    @app.post("/api/objects", response_model=NodeOut, status_code=201)
    def create_object(payload: NodeCreate, session: Session = Depends(_db)):
        if session.get(ObjectNode, payload.id):
            raise HTTPException(status_code=409, detail="object ID already exists")
        parent = session.get(ObjectNode, payload.parent_id)
        if parent is None or parent.level >= 5:
            raise HTTPException(status_code=422, detail="parent must exist above the element level")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name is required")
        kinds = ["整机", "分系统", "模块", "器件", "组件", "元件"]
        node = ObjectNode(
            id=payload.id, parent_id=parent.id, level=parent.level + 1,
            kind=kinds[parent.level + 1], name=name, status="草稿",
            summary=payload.summary.strip(),
        )
        session.add(node)
        session.commit()
        session.refresh(node)
        return NodeOut.model_validate(node)

    @app.get("/api/drawings")
    def drawings(session: Session = Depends(_db)):
        items = session.scalars(
            select(Drawing).order_by(Drawing.created_at, Drawing.id)
        ).all()
        return {"items": [DrawingOut.model_validate(item) for item in items]}

    @app.post("/api/drawings", response_model=DrawingOut, status_code=201)
    def create_drawing(payload: DrawingCreate, session: Session = Depends(_db)):
        if session.get(ObjectNode, payload.object_id) is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="title is required")
        drawing_id = "DRW-" + uuid4().hex[:12]
        number = (payload.number or "").strip() or "DRAFT-" + drawing_id[4:12].upper()
        if session.scalar(select(Drawing.id).where(Drawing.number == number)):
            raise HTTPException(status_code=409, detail="drawing number already exists")
        drawing = Drawing(
            id=drawing_id,
            number=number,
            title=title,
            kind=payload.kind,
            object_id=payload.object_id,
            source_hint="awaiting native file delivery",
            status="draft",
            tool_route=route_for_kind(payload.kind),
        )
        session.add(drawing)
        session.commit()
        session.refresh(drawing)
        return DrawingOut.model_validate(drawing)

    @app.get("/api/drawings/{drawing_id}")
    def drawing_detail(drawing_id: str, session: Session = Depends(_db)):
        drawing = _drawing_or_404(session, drawing_id)
        revisions = session.scalars(
            select(DrawingRevision)
            .where(DrawingRevision.drawing_id == drawing_id)
            .order_by(DrawingRevision.created_at, DrawingRevision.id)
        ).all()
        changes = session.scalars(
            select(DrawingChange)
            .where(DrawingChange.drawing_id == drawing_id)
            .order_by(DrawingChange.created_at, DrawingChange.id)
        ).all()
        reviews = session.scalars(
            select(RevisionReview)
            .where(RevisionReview.revision_id.in_([item.id for item in revisions]))
            .order_by(RevisionReview.created_at, RevisionReview.id)
        ).all() if revisions else []
        return {
            "drawing": DrawingOut.model_validate(drawing),
            "revisions": [RevisionOut.model_validate(item) for item in revisions],
            "changes": [ChangeOut.model_validate(item) for item in changes],
            "reviews": [ReviewOut.model_validate(item) for item in reviews],
        }

    @app.post(
        "/api/drawings/{drawing_id}/revisions/{revision_id}/review",
        response_model=ReviewOut,
        status_code=201,
    )
    def review_revision(
        drawing_id: str, revision_id: str, payload: ReviewCreate,
        session: Session = Depends(_db),
    ):
        drawing = _drawing_or_404(session, drawing_id)
        revision = session.get(DrawingRevision, revision_id)
        if revision is None or revision.drawing_id != drawing_id:
            raise HTTPException(status_code=404, detail="revision not found for drawing")
        if drawing.candidate_revision != revision_id or revision.status != "candidate_unverified":
            raise HTTPException(status_code=409, detail="revision is not the active candidate")
        reviewer = payload.reviewer.strip()
        if not reviewer:
            raise HTTPException(status_code=422, detail="reviewer is required")
        required = {"source", "units", "geometry", "interfaces"}
        if payload.decision == "accept" and (
            set(payload.checks) != required or not all(payload.checks.values())
        ):
            raise HTTPException(status_code=422, detail="all four review checks must be confirmed")
        review = RevisionReview(
            id="RVW-" + uuid4().hex[:12], revision_id=revision_id,
            decision=payload.decision, reviewer=reviewer,
            checks=payload.checks, note=payload.note.strip(),
        )
        session.add(review)
        drawing.candidate_revision = None
        if payload.decision == "accept":
            revision.status = "reviewed"
            drawing.current_revision = revision.id
            drawing.status = "reviewed"
        else:
            revision.status = "rejected"
            drawing.status = "reviewed" if drawing.current_revision else "source_unverified"
        if revision.change_id:
            change = session.get(DrawingChange, revision.change_id)
            if change:
                change.status = "reviewed" if payload.decision == "accept" else "rejected"
        session.commit()
        session.refresh(review)
        return ReviewOut.model_validate(review)

    @app.post(
        "/api/drawings/{drawing_id}/changes",
        response_model=ChangeOut,
        status_code=201,
    )
    def create_change(
        drawing_id: str, payload: ChangeCreate, session: Session = Depends(_db)
    ):
        drawing = _drawing_or_404(session, drawing_id)
        if drawing.candidate_revision:
            raise HTTPException(status_code=409, detail="review the active candidate before a new change")
        active = session.scalar(
            select(DrawingChange.id).where(
                DrawingChange.drawing_id == drawing_id,
                DrawingChange.status.in_(
                    ["awaiting_delivery", "candidate_review"]
                ),
            ).limit(1)
        )
        if active is not None:
            raise HTTPException(
                status_code=409, detail="drawing already has an active change"
            )
        scope, reason = payload.scope.strip(), payload.reason.strip()
        if not scope or not reason:
            raise HTTPException(status_code=422, detail="scope and reason are required")
        change = DrawingChange(
            id="CHG-" + uuid4().hex[:12],
            drawing_id=drawing_id,
            base_revision_id=drawing.current_revision or drawing.candidate_revision,
            scope=scope,
            reason=reason,
            route=drawing.tool_route,
            status="awaiting_delivery",
        )
        session.add(change)
        session.commit()
        session.refresh(change)
        return ChangeOut.model_validate(change)

    @app.post(
        "/api/drawings/{drawing_id}/revisions",
        response_model=RevisionOut,
        status_code=201,
    )
    async def upload_initial_revision(
        drawing_id: str,
        file: UploadFile = File(...),
        source_revision: str = Form(...),
        notes: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        drawing = _drawing_or_404(session, drawing_id)
        if drawing.current_revision:
            raise HTTPException(status_code=409, detail="use a change delivery for a reviewed drawing")
        if drawing.candidate_revision:
            raise HTTPException(status_code=409, detail="review the active candidate before another upload")
        active = session.scalar(
            select(DrawingChange.id).where(
                DrawingChange.drawing_id == drawing_id,
                DrawingChange.status.in_(["awaiting_delivery", "candidate_review"]),
            ).limit(1)
        )
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail="upload this change through its delivery endpoint",
            )
        if not source_revision.strip():
            raise HTTPException(status_code=422, detail="source_revision is required")
        upload = await request.app.state.storage.save_upload(file)
        return RevisionOut.model_validate(
            _new_revision(session, drawing, upload, source_revision, notes, None)
        )

    @app.post(
        "/api/changes/{change_id}/deliveries",
        response_model=RevisionOut,
        status_code=201,
    )
    async def upload_change_delivery(
        change_id: str,
        file: UploadFile = File(...),
        source_revision: str = Form(...),
        notes: str = Form(""),
        session: Session = Depends(_db),
        request: Request = None,
    ):
        change = session.get(DrawingChange, change_id)
        if change is None:
            raise HTTPException(status_code=404, detail="change not found")
        if change.status != "awaiting_delivery":
            raise HTTPException(
                status_code=409, detail="change already has a candidate delivery"
            )
        drawing = _drawing_or_404(session, change.drawing_id)
        if not source_revision.strip():
            raise HTTPException(status_code=422, detail="source_revision is required")
        upload = await request.app.state.storage.save_upload(file)
        return RevisionOut.model_validate(
            _new_revision(session, drawing, upload, source_revision, notes, change)
        )

    @app.get("/api/artifacts/{sha256}/download")
    def download_artifact(sha256: str, session: Session = Depends(_db), request: Request = None):
        try:
            path = request.app.state.storage.path_for(sha256)
        except ValueError:
            raise HTTPException(status_code=404, detail="artifact not found") from None
        artifact = session.get(Artifact, sha256)
        if artifact is None or not path.is_file():
            raise HTTPException(status_code=404, detail="artifact not found")
        return FileResponse(
            path, media_type="application/octet-stream", filename=artifact.filename,
        )

    @app.post("/api/drawings/{drawing_id}/summary-pdf")
    def drawing_summary_pdf(drawing_id: str, session: Session = Depends(_db)):
        drawing = _drawing_or_404(session, drawing_id)
        revision = session.get(
            DrawingRevision, drawing.candidate_revision or drawing.current_revision
        ) if (drawing.candidate_revision or drawing.current_revision) else None
        node = session.get(ObjectNode, drawing.object_id)
        payload = {
            "drawing_number": drawing.number,
            "title": drawing.title,
            "object_id": drawing.object_id,
            "object_name": node.name if node else None,
            "kind": drawing.kind,
            "tool_route": drawing.tool_route,
            "source_filename": revision.filename if revision else None,
            "source_revision": revision.source_revision if revision else None,
            "candidate_revision": drawing.candidate_revision,
            "sha256": revision.artifact_sha if revision else None,
            "validation_status": revision.status if revision else drawing.status,
            "change_id": revision.change_id if revision else None,
        }
        try:
            pdf = build_release_summary_pdf(payload)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(content=pdf, media_type="application/pdf")

    @app.post("/api/drawings/{drawing_id}/dxf-draft-pdf")
    def dxf_draft_pdf(drawing_id: str, session: Session = Depends(_db), request: Request = None):
        drawing = _drawing_or_404(session, drawing_id)
        revision_id = drawing.candidate_revision or drawing.current_revision
        revision = session.get(DrawingRevision, revision_id) if revision_id else None
        if revision is None or not revision.filename.lower().endswith(".dxf"):
            raise HTTPException(status_code=409, detail="no DXF source revision is available")
        source = request.app.state.storage.path_for(revision.artifact_sha)
        if not source.is_file():
            raise HTTPException(status_code=404, detail="source artifact not found")
        if source.stat().st_size > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="DXF exceeds the 20 MiB draft-render limit")
        try:
            pdf = render_dxf_draft_pdf(source.read_bytes())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(content=pdf, media_type="application/pdf")

    @app.get("/api/simulations")
    def simulations(session: Session = Depends(_db)):
        runs = session.scalars(
            select(SimulationRun).order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        ).all()
        return {"items": [SimulationOut.model_validate(run) for run in runs]}

    @app.get("/api/samples")
    def samples(session: Session = Depends(_db)):
        items = session.scalars(select(Sample).order_by(Sample.created_at, Sample.id)).all()
        return {"items": [SampleOut.model_validate(item) for item in items]}

    @app.post("/api/samples", response_model=SampleOut, status_code=201)
    def create_sample(payload: SampleCreate, session: Session = Depends(_db)):
        if session.get(Sample, payload.id):
            raise HTTPException(status_code=409, detail="sample ID already exists")
        node = session.get(ObjectNode, payload.object_id)
        if node is None or node.level != 2:
            raise HTTPException(status_code=422, detail="sample must belong to a level-2 module")
        serial = payload.serial_number.strip()
        if not serial:
            raise HTTPException(status_code=422, detail="serial_number is required")
        sample = Sample(
            id=payload.id, object_id=node.id, serial_number=serial,
            notes=payload.notes.strip(),
        )
        session.add(sample)
        session.commit()
        session.refresh(sample)
        return SampleOut.model_validate(sample)

    @app.get("/api/measurements")
    def measurements(sample_id: str | None = None, session: Session = Depends(_db)):
        query = select(Measurement).order_by(Measurement.created_at.desc(), Measurement.id.desc())
        if sample_id:
            query = query.where(Measurement.sample_id == sample_id)
        items = session.scalars(query).all()
        return {"items": [MeasurementOut.model_validate(item) for item in items]}

    @app.post("/api/measurements", response_model=MeasurementOut, status_code=201)
    async def create_measurement(
        request: Request,
        file: UploadFile = File(...),
        sample_id: str = Form(...), object_id: str = Form(...),
        kind: str = Form(...), measured_at: str = Form(...),
        temperature_k: float = Form(...), power_dbm: float | None = Form(None),
        reference_plane: str = Form(...),
        drawing_revision_id: str | None = Form(None),
        simulation_run_id: str | None = Form(None), notes: str = Form(""),
        session: Session = Depends(_db),
    ):
        sample = session.get(Sample, sample_id)
        node = session.get(ObjectNode, object_id)
        if sample is None or node is None:
            raise HTTPException(status_code=422, detail="unknown sample or object")
        ancestor = node
        while ancestor and ancestor.id != sample.object_id:
            ancestor = session.get(ObjectNode, ancestor.parent_id) if ancestor.parent_id else None
        if ancestor is None:
            raise HTTPException(status_code=422, detail="measurement object is outside sample module")
        if kind not in {"spectroscopy", "s21", "rabi", "t1", "t2", "other"}:
            raise HTTPException(status_code=422, detail="unsupported measurement kind")
        if not math.isfinite(temperature_k) or temperature_k <= 0:
            raise HTTPException(status_code=422, detail="temperature_k must be positive and finite")
        if power_dbm is not None and not math.isfinite(power_dbm):
            raise HTTPException(status_code=422, detail="power_dbm must be finite")
        plane = reference_plane.strip()
        if not plane:
            raise HTTPException(status_code=422, detail="reference_plane is required")
        try:
            timestamp = datetime.fromisoformat(measured_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="measured_at must be ISO 8601") from exc
        if timestamp.tzinfo is None:
            raise HTTPException(status_code=422, detail="measured_at must include timezone")
        if drawing_revision_id:
            revision = session.get(DrawingRevision, drawing_revision_id)
            if revision is None or revision.status != "reviewed":
                raise HTTPException(status_code=422, detail="drawing revision must be reviewed")
        if simulation_run_id:
            run = session.get(SimulationRun, simulation_run_id)
            if run is None or run.object_id != object_id or run.status != "completed":
                raise HTTPException(status_code=422, detail="simulation run must match object and be completed")
        upload = await request.app.state.storage.save_upload(file)
        _add_artifact(session, upload)
        record = Measurement(
            id="MEA-" + uuid4().hex[:12], sample_id=sample_id, object_id=object_id,
            kind=kind,
            measured_at=timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            temperature_k=temperature_k,
            power_dbm=power_dbm, reference_plane=plane,
            artifact_sha=upload.sha256, filename=upload.filename,
            drawing_revision_id=drawing_revision_id or None,
            simulation_run_id=simulation_run_id or None,
            notes=notes.strip(),
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return MeasurementOut.model_validate(record)

    @app.get("/api/simulations/{run_id}", response_model=SimulationOut)
    def simulation_detail(run_id: str, session: Session = Depends(_db)):
        run = session.get(SimulationRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="simulation not found")
        return SimulationOut.model_validate(run)

    @app.post("/api/simulations", response_model=SimulationOut, status_code=201)
    def create_simulation(payload: SimulationCreate, session: Session = Depends(_db)):
        if payload.object_id != "q1":
            raise HTTPException(status_code=422, detail="this MVP supports the Q1 model only")
        if session.get(ObjectNode, payload.object_id) is None:
            raise HTTPException(status_code=422, detail="unknown object_id")
        solver = run_transmon if payload.kind == "transmon" else run_rabi
        try:
            result = solver(payload.parameters)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ImportError as exc:
            raise HTTPException(status_code=503, detail=f"solver unavailable: {exc}") from exc
        snapshot = {
            "kind": payload.kind,
            "object_id": payload.object_id,
            "inputs": result["inputs"],
            "solver": result["solver"],
            "solver_version": result["solver_version"],
        }
        digest = hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        run = SimulationRun(
            id="SIM-" + uuid4().hex[:12],
            object_id=payload.object_id,
            kind=payload.kind,
            parameters=result["inputs"],
            input_sha256=digest,
            status="completed",
            result=result,
            completed_at=datetime.now(timezone.utc),
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        return SimulationOut.model_validate(run)

    return app


app = create_app()
