"""SQ-01 device workbench. All writes are explicit and share the V0.2 database."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import device_chain as chain, device_layout as layout, device_parameters as params, models as m
from .auth import Actor, get_actor, require_roles
from .device_concept import read_download
from . import design_study, device_spectroscopy, device_trace, field_study
from . import field_review_api, readiness_study, study_archive, study_release


router = APIRouter(prefix="/v1/device", tags=["Device"], dependencies=[Depends(get_actor)])
router.include_router(field_review_api.router)


def _db(request: Request, response: Response, actor: Actor = Depends(get_actor)):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as session:
        try:
            study_release.access(session, actor)
            yield session
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except IntegrityError as exc:
            raise HTTPException(409, "输入记录或版本冲突，请刷新后重试") from exc


Db = Annotated[Session, Depends(_db)]
Designer = Annotated[Actor, Depends(require_roles("admin", "architect", "chip_designer"))]
Contributor = Annotated[Actor, Depends(require_roles(
    "admin", "architect", "chip_designer", "test_engineer", "sim_engineer"
))]
Reviewer = Annotated[Actor, Depends(require_roles("admin", "reviewer"))]


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    project_id: Literal["PRJ-SQ01"]


class Binding(ProjectInput):
    object_id: str = Field(max_length=80)
    file_id: str = Field(max_length=80)
    cell: str = Field(min_length=1, max_length=512)
    layer: StrictInt = Field(ge=0, le=65535)
    datatype: StrictInt = Field(ge=0, le=65535)


class Value(ProjectInput):
    key: str = Field(max_length=40)
    value: str | StrictFloat | StrictInt
    unit: str = Field(max_length=20)
    source_kind: Literal["assumption", "layout", "drawing", "measurement"]
    source_ref: str = Field(min_length=1, max_length=1200)
    source_id: str | None = Field(default=None, max_length=80)
    page: StrictInt | None = Field(default=None, gt=0)


class Review(ProjectInput):
    status: Literal["confirmed", "rejected"]
    note: str = Field(min_length=1, max_length=1200)
    replaces: str | None = Field(None, min_length=1, max_length=80)


class Run(ProjectInput):
    mode: Literal["demo", "preview", "save"]
    value_ids: dict[str, str] = Field(default_factory=dict, max_length=6)


def _writer(session, actor):
    """Bearer tokens can identify service principals without a local login."""
    principal = session.get(m.Principal, actor.principal_id)
    if principal is not None and principal.status != "active":
        raise HTTPException(403, "账号已停用")
    if principal is None:
        session.add(m.Principal(
            id=actor.principal_id, username="device/" + actor.principal_id,
            display_name=actor.principal_id, source="local",
        ))
        session.flush()


def _commit(session, actor, action, entity_type, entity_id, reason=""):
    session.add(m.AuditEvent(
        id="EVT-" + uuid4().hex, actor_id=actor.principal_id,
        actor_role="system" if not actor.authenticated else ",".join(sorted(actor.roles))[:80],
        action=action, entity_type=entity_type, entity_id=entity_id,
        result="success", reason=reason,
    ))
    session.commit()


@router.get("")
def overview(request: Request, project_id: str, session: Db):
    data = chain.overview(session, request.app.state.storage, project_id)
    return {**data, "design_defaults": design_study.defaults(data), "field_defaults": field_study.defaults()}


@router.post("/field")
def extract_field(payload: field_study.FieldRequest, request: Request, session: Db):
    """Read-only geometry → quasi-electrostatic extraction → spectrum."""
    return field_study.run(session, request.app.state.storage, payload)


class StudyRef(ProjectInput):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Archive(StudyRef):
    request: field_study.FieldRequest | design_study.Study


class Recalculate(StudyRef):
    circuit: field_study.Circuit


@router.post("/studies/{study_id}/circuit")
def recalculate(study_id: str, payload: Recalculate, request: Request, session: Db):
    import json
    store = request.app.state.storage
    run = study_archive._run(session, study_id, study_archive.FIELD)
    snap = study_archive.current(session, store, run)
    if snap["report_sha256"] != payload.sha256:
        raise ValueError("所选场报告摘要不符")
    source = json.loads(study_archive.read(session, store, run.id))
    new = field_study.preview_circuit(source, payload.circuit)
    return {"parent":study_id, "sha256":new["sha256"], "request":new["request"],
            "energy":new["energy"], "delta_f_mhz":new["mesh"]["delta_f_mhz"],
            "warnings":new["warnings"], "reused":["field","matrix_ff","coarse_matrix_ff"]}


class ReleaseAction(StudyRef):
    note: str = Field(min_length=1, max_length=1200, pattern=r"\S")


class SubmitRelease(ReleaseAction):
    study_id: str = Field(max_length=80)
    drawing_release_id: str = Field(max_length=80)


@router.get("/study-releases")
def releases(request: Request, project_id: Literal["PRJ-SQ01"], session: Db):
    return {"items":study_release.history(session, request.app.state.storage)}


@router.post("/study-releases", status_code=201)
def submit_release(payload: SubmitRelease, request: Request, session: Db, actor: Contributor):
    study_release.access(session, actor, {"admin", "architect", "chip_designer", "sim_engineer"})
    result = study_release.submit(session, request.app.state.storage, payload.study_id,
        payload.drawing_release_id, actor.principal_id, payload.note.strip(), payload.sha256)
    _commit(session, actor, "submit_field_manifest", study_release.KIND, result["id"], payload.note)
    return result


@router.post("/study-releases/{identifier}/{action}")
def decide_release(identifier: str, action: Literal["publish", "withdraw", "return"],
                   payload: ReleaseAction, request: Request, session: Db, actor: Reviewer):
    study_release.access(session, actor, {"admin","reviewer"})
    result = study_release.decide(session, request.app.state.storage, identifier,
        actor.principal_id, action, payload.note.strip(), payload.sha256)
    _commit(session, actor, action+"_field_manifest", study_release.KIND, identifier, payload.note)
    return result


@router.get("/study-releases/{identifier}/package")
def release_package(identifier: str, request: Request, project_id: Literal["PRJ-SQ01"],
                    session: Db, actor: Actor = Depends(get_actor)):
    import tempfile
    from fastapi.responses import StreamingResponse
    from starlette.background import BackgroundTask
    study_release.access(session, actor, actor.roles)
    target = tempfile.TemporaryFile()
    try:
        study_release.export(session, request.app.state.storage, identifier, target)
        target.seek(0)
        return StreamingResponse(iter(lambda:target.read(1024*1024),b""), media_type="application/zip",
            background=BackgroundTask(target.close), headers={"Cache-Control":"no-store",
            "Content-Disposition":f'attachment; filename="{identifier}.zip"'})
    except Exception:
        target.close()
        raise


@router.get("/readiness")
def readiness(request: Request, project_id: Literal["PRJ-SQ01"], session: Db):
    return readiness_study.report(session, request.app.state.storage, project_id)


@router.post("/studies")
def archive_report(payload: Archive, request: Request, session: Db, actor: Contributor):
    _writer(session, actor)
    identifier, created = study_archive.archive(
        session, request.app.state.storage, payload.request, payload.sha256, actor.principal_id)
    if created:
        _commit(session, actor, "archive_device_report", "simulation_run", identifier, payload.sha256)
    return {"id": identifier, "created": created, "sha256": payload.sha256}


@router.post("/studies/{study_id}/withdraw")
def withdraw_field(study_id: str, payload: ReleaseAction, session: Db, actor: Reviewer):
    _writer(session, actor)
    identifier = study_archive.withdraw(session, study_id, payload.sha256, actor.principal_id, payload.note.strip())
    _commit(session, actor, "withdraw_field_value", "parameter_value", identifier, payload.note)
    return {"id":identifier, "active":False}


@router.get("/studies")
def studies(request: Request, project_id: Literal["PRJ-SQ01"], session: Db, actor: Actor = Depends(get_actor)):
    return {"items": study_archive.history(session, request.app.state.storage),
            "principal": actor.principal_id,
            "reviewer": bool(actor.authenticated and actor.roles.intersection({"admin","reviewer"}))}


@router.get("/studies/diff")
def study_diff(request: Request, project_id: Literal["PRJ-SQ01"], before: str, after: str, session: Db):
    return study_archive.diff(session, request.app.state.storage, before, after)


@router.get("/studies/{study_id}")
def study_report(study_id: str, request: Request, project_id: Literal["PRJ-SQ01"], session: Db):
    raw = study_archive.read(session, request.app.state.storage, study_id)
    return Response(content=raw, media_type="application/json", headers={"Cache-Control":"no-store"})


@router.post("/studies/{study_id}/adopt", status_code=201)
def adopt_field(study_id: str, payload: StudyRef, request: Request, session: Db, actor: Contributor):
    _writer(session, actor)
    item = study_archive.adopt(session, request.app.state.storage, study_id, payload.sha256, actor.principal_id)
    _commit(session, actor, "register_extracted_capacitance", "parameter_value", item["id"], study_id)
    return item


@router.post("/design")
def explore(payload: design_study.Study, request: Request, session: Db):
    """Read-only operating point, sweeps, local sensitivity and constrained candidates."""
    return design_study.run(session, request.app.state.storage, payload)


@router.get("/trace")
def trace(request: Request, project_id: Literal["PRJ-SQ01"], object_id: str, session: Db):
    ctx = chain.overview(session, request.app.state.storage, project_id)
    return device_trace.report(ctx, object_id)


@router.post("/spectroscopy", status_code=201)
def spectroscopy(request: Request, session: Db,
                 project_id: Literal["PRJ-SQ01"] = Form(...),
                 sample_id: str = Form(..., min_length=1, max_length=80),
                 run_id: str = Form(..., min_length=1, max_length=80),
                 file: UploadFile = File(...),
                 actor: Actor = Depends(require_roles("test_engineer", "admin"))):
    sweep = device_spectroscopy.parse_sweep(file.file.read(device_spectroscopy.MAX_BYTES + 1), file.filename)
    _writer(session, actor)
    result = device_spectroscopy.ingest(
        session, request.app.state.storage, project_id, sample_id, run_id, sweep, actor.principal_id,
    )
    _commit(session, actor, "link_q1_spectroscopy", "measurement_run", result["measurement_id"],
            run_id + " " + result["raw_sha256"])
    return result


@router.get("/comparison")
def compare_f01(request: Request, project_id: Literal["PRJ-SQ01"], run_id: str, measurement_id: str,
                fit_id: str, session: Db):
    from .device_compare import compare

    return compare(session, request.app.state.storage, project_id, run_id, measurement_id, fit_id)


@router.get("/concept/{key}")
def download_concept(request: Request, project_id: Literal["PRJ-SQ01"], key: str):
    try:
        filename, mime, data = read_download(request.app.state.storage, key)
    except FileNotFoundError as exc:
        raise HTTPException(404, "没有该草案文件") from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "草案文件校验失败，请重新生成") from exc
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
    })


@router.get("/layout-preview")
def preview(request: Request, session: Db, project_id: Literal["PRJ-SQ01"],
            file_id: str, cell: str, layer: int, datatype: int):
    return layout.preview(session, request.app.state.storage, project_id, file_id, cell, layer, datatype)


@router.post("/bindings", status_code=201)
def bind(payload: Binding, request: Request, session: Db, actor: Designer):
    if payload.object_id not in chain.OBJECTS:
        raise ValueError("请选择 SQ-01 器件")
    _writer(session, actor)
    item = layout.bind(session, request.app.state.storage, **payload.model_dump(), actor_id=actor.principal_id)
    _commit(session, actor, "bind_layout", "object", payload.object_id, item["edge_id"])
    return item


@router.delete("/bindings/{object_id}")
def unbind(object_id: str, project_id: Literal["PRJ-SQ01"], session: Db, actor: Designer):
    if object_id not in chain.OBJECTS:
        raise ValueError("请选择 SQ-01 器件")
    _writer(session, actor)
    count = layout.unbind(session, project_id, object_id)
    if count:
        _commit(session, actor, "unbind_layout", "object", object_id)
    return {"retired": count}


@router.post("/parameters", status_code=201)
def add_value(payload: Value, request: Request, session: Db, actor: Contributor):
    _writer(session, actor)
    item = params.add_value(session, request.app.state.storage, **payload.model_dump(), actor_id=actor.principal_id)
    _commit(session, actor, "create_device_value", "parameter_value", item["id"], payload.source_kind)
    return item


@router.post("/parameters/{value_id}/review")
def review(value_id: str, payload: Review, request: Request, session: Db, actor: Reviewer):
    _writer(session, actor)
    result = params.review_value(session, request.app.state.storage, value_id=value_id,
                                 **payload.model_dump(), actor_id=actor.principal_id)
    _commit(session, actor, "review_device_value", "parameter_value", value_id, payload.status + " " + payload.note)
    return result


@router.post("/simulate")
def simulate(payload: Run, request: Request, session: Db, actor: Actor = Depends(get_actor)):
    if payload.mode == "save":
        if not actor.roles.intersection({"admin", "architect", "sim_engineer", "chip_designer"}):
            raise HTTPException(403, "缺少仿真保存权限")
        _writer(session, actor)
    result = chain.simulate(session, request.app.state.storage, **payload.model_dump(), actor_id=actor.principal_id)
    if payload.mode == "save":
        _commit(session, actor, "simulate_device", "simulation_run", result["id"], result["input_sha256"])
    return result


@router.get("/runs/{run_id}")
def run_detail(project_id: str, run_id: str, request: Request, session: Db):
    ctx = chain.context(session, request.app.state.storage, project_id)
    records = chain.history(session, ctx, run_id)
    if not records:
        raise HTTPException(404, "找不到该器件仿真记录")
    return records[0]
