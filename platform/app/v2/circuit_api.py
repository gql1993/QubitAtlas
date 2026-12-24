"""Revision-bound review of a drawing, an actual CAD preview or a workstation return."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from pydantic import Field, StrictBool, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import circuit_archive as archive, circuit_bridge, circuit_model, draft_topology, drawing_entities
from . import drawing_analysis as analysis, drawing_drafts as drafts, drawing_edits as edits, models as m
from .device_solver import digest
from .drawing_drafts import Target, User
from .object_dossier import _check_read_access

router = APIRouter(prefix="/v1/drawing-edits", tags=["Drawing circuit models"])
_LIMIT = 96 * 1024**2
_LOCK = Lock()


class Review(analysis.Analysis):
    preview_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")


class Solve(analysis.Analysis):
    review_id: str = Field(pattern="^[0-9a-f]{32}$")
    reviewed: StrictBool
    selection: dict = Field(max_length=5)


class Checked(Solve):
    model_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class FileModel(Checked):
    target_object_id: str | None = Field(default=None, min_length=1, max_length=80)


def register(app):
    app.state.circuit_reviews = OrderedDict()
    app.include_router(router)


def _cache(request, actor, token, value=None):
    """Temporary graph evidence belongs to a single principal and is limited by bytes and time."""
    cache = request.app.state.circuit_reviews
    key = actor.principal_id, token
    if value:
        size = len(archive.encode(value[0])) + sum(map(len, value[1].values()))
        if size > _LIMIT:
            raise HTTPException(413, "回传资料过大，请按电路分图复核")
    with _LOCK:
        now = monotonic()
        while cache and next(iter(cache.values()))[0] <= now:
            cache.popitem(last=False)
        if value:
            cache[key] = (now+drafts.TTL, size, value)
            while len(cache) > 24 or sum(x[1] for x in cache.values()) > _LIMIT:
                cache.popitem(last=False)
        if key not in cache:
            raise HTTPException(410, "本次电路复核已过期，请重新选取原图或回传文件")
        return cache[key][2]


def _graph(data, kind="dxf", page=1):
    return draft_topology.analyze(data, kind, page)


def _targets(request, rec):
    """A drawing owner and an explicitly selected simulation object may differ."""
    with request.app.state.sessions() as db:
        owner = db.get(m.Object, rec["object_id"])
        obj = m.Object
        rows = db.scalars(select(obj).where(
            obj.configuration_id == owner.configuration_id, obj.project_id == owner.project_id,
            obj.current_revision_id.is_not(None), obj.lifecycle_status.in_(("draft", "active")))
            .order_by((obj.id == owner.id).desc(), obj.level, obj.id).limit(1000))
        return [dict(id=o.id, revision_id=o.current_revision_id, name=o.name) for o in rows]


def _review(request, actor, ctx, revision, mode, graph, files, *, before=None, preview_id=None,
            candidate=None, station=None, intent=None, warnings=()):
    ready = not station or station["simulation_ready"]
    discovery = circuit_model.discover(graph) if ready else dict(candidates=[], warnings=[
        "工作站投影未完整覆盖源图或修改目标，仅可对照，未启用建模。"])
    token = uuid4().hex
    targets = _targets(request, ctx["record"])
    if not targets or targets[0]["id"] != ctx["record"]["object_id"] or targets[0]["revision_id"] != revision:
        raise HTTPException(409, "图纸所属对象修订已变化，请重新复核")
    result = dict(analysis._evidence(ctx, graph), review_id=token, mode=mode, object_revision_id=revision,
                  targets=targets,
                  preview_id=preview_id, station_report=station, intent=intent, before=before,
                  diff=circuit_bridge.compare(before, graph) if before else None, discovery=discovery,
                  candidate_sha256=candidate, vector_sha256=graph["sha256"],
                  warnings=list(warnings)+["仅作局部模型研究，未校准。归档不会替换原图、设计参数或已发布模型。"])
    _cache(request, actor, token, (result, files))
    return result


@router.post("/circuit-review")
def review(body: Review, request: Request, response: Response, actor: User):
    ctx, raw, _, rev = analysis._resolve(body, request, actor, response, {"dwg", "pdf", "dxf"}, write=True)
    rec = ctx["record"]
    files = {}
    if body.preview_id:
        meta, attachments = drafts._read_preview(request, actor, body.preview_id)
        edit = meta.get("edit") or {}
        if (meta.get("engine") != "cad_entity" or edit.get("source") != ctx["source"]
                or edit.get("before_sha256") != rec["sha256"] or edit.get("fingerprint") != ctx["fingerprint"]
                or meta.get("object_id") != rec["object_id"] or meta["object_revision_id"] != rev
                or analysis._restriction(rec)):
            raise HTTPException(409, "修改预览与当前图纸修订、页码或对象不一致")
    with analysis._work():
        vector = drawing_entities.to_dxf(raw) if rec["format"] == "dwg" else raw
        if rec["format"] == "dwg":
            files["source.dxf"] = vector
        graph = _graph(vector, "pdf" if rec["format"] == "pdf" else "dxf", body.page)
        if not body.preview_id:
            return _review(request, actor, ctx, rev, "source", graph, files)
        primary = meta["primary"]
        cad = attachments[primary][0]
        if sha256(cad).hexdigest() != meta["sha256"] or meta["sha256"] != edit["after_sha256"]:
            raise HTTPException(409, "修改文件与回读摘要不符")
        # Reopen the primary bytes, not an earlier interchange copy.
        new = drawing_entities.to_dxf(cad) if primary == "dwg" else cad
        files["candidate."+primary] = cad
        files["candidate.dxf"] = new
        files["edit.json"] = attachments["json"][0]
        if sha256(files["edit.json"]).hexdigest() != meta["report_sha256"]:
            raise HTTPException(409, "改图记录摘要不符")
        return _review(request, actor, ctx, rev, "preview", _graph(new), files, before=graph,
                       preview_id=body.preview_id, candidate=meta["sha256"], intent=edit["intent"],
                       warnings=edit["feedback"]["report"].get("warnings", []))


def _read(upload, suffix, limit):
    if not (upload.filename or "").lower().endswith(suffix):
        raise HTTPException(422, "回传附件格式错误，应为 " + suffix)
    if upload.size and upload.size > limit:
        raise HTTPException(413, "工作站附件超出大小限制")
    raw = upload.file.read(limit+1)
    if not raw or len(raw) > limit:
        raise HTTPException(413, "附件为空或超出大小限制")
    return raw


@router.post("/station-return")
def station_return(request: Request, response: Response, actor: User,
                   task: UploadFile, review: UploadFile, candidate: UploadFile,
                   project_id: str = Form(...), revision_id: str = Form(...),
                   fingerprint: str = Form(...), page: int = Form(...)):
    from .station_review import validate_review
    try:
        body = analysis.Analysis(project_id=project_id, revision_id=revision_id, fingerprint=fingerprint, page=page)
    except ValidationError as exc:
        raise HTTPException(422, "需要有效的项目、修订、页码与原图指纹") from exc
    ctx, raw, _, rev = analysis._resolve(body, request, actor, response, {"dwg"}, write=True)
    if reason := analysis._restriction(ctx["record"]):
        raise HTTPException(422, reason)
    with analysis._work():
        files = {"task.json":_read(task, ".json", 16384), "review.json":_read(review, ".json", 16*1024**2),
                 "candidate.dwg":_read(candidate, ".dwg", 64*1024**2)}
        parsed = validate_review(raw, files["candidate.dwg"], files["task.json"], files["review.json"])
        rep = parsed["report"]
        files.update({"source.dxf":parsed["before_dxf"], "candidate.dxf":parsed["after_dxf"]})
        for key, name in (("source.dxf","before_dxf"), ("candidate.dxf","after_dxf"),
                          ("task.json","task"), ("review.json","review"), ("candidate.dwg","candidate")):
            if sha256(files[key]).hexdigest() != rep[name+"_sha256"]:
                raise HTTPException(409, "回传文件与验证结果不一致")
        return _review(request, actor, ctx, rev, "station", _graph(files["candidate.dxf"]), files,
                       before=_graph(files["source.dxf"]), station=rep, candidate=rep["candidate_sha256"],
                       intent=rep["task"], warnings=rep["warnings"])


def _solve(body, request, actor, response):
    checked, files = _cache(request, actor, body.review_id)
    ctx, _, _, rev = analysis._resolve(body, request, actor, response, {"pdf","dwg","dxf"}, write=True)
    if (checked["source"] != edits._ref(ctx["record"]) or rev != checked["object_revision_id"]
            or checked["fingerprint"] != body.fingerprint):
        raise HTTPException(409, "本次复核与当前对象、图纸或页码不一致")
    if not body.reviewed or not checked["discovery"]["candidates"]:
        raise HTTPException(422, "请先核对允许建模的支路、端口及参数来源")
    with analysis._work():
        model = circuit_model.simulate(checked["result"], body.selection)
        model_sha = digest(dict(source=checked["source"], object_revision_id=rev, mode=checked["mode"],
                                candidate_sha256=checked["candidate_sha256"], model=model))
        if isinstance(body, Checked) and model_sha != body.model_sha256:
            raise HTTPException(409, "模型或参数与已预览结果不一致，请重新仿真")
        return dict(checked, selection=model["selection"], model=model, model_sha256=model_sha), files


@router.post("/circuit-simulate")
def simulate(body: Solve, request: Request, response: Response, actor: User):
    result, _ = _solve(body, request, actor, response)
    # The project picker belongs to the review UI, not the portable simulation report.
    result.pop("targets", None)
    result.pop("preview_id", None)
    return result


@router.post("/circuit-dxf")
def equivalent(body: Checked, request: Request, response: Response, actor: User):
    result, _ = _solve(body, request, actor, response)
    with analysis._work():
        raw = circuit_bridge.equivalent(result["result"], result["model"], body.model_sha256)
    scope = "coupled" if result["model"]["candidate"]["kind"] == "coupled" else "isolated"
    return Response(raw, media_type="image/vnd.dxf", headers={
        "Content-Disposition": f'attachment; filename="QA-{scope}-{body.model_sha256[:12]}.dxf"',
        "Cache-Control":"no-store", "X-DXF-SHA256":sha256(raw).hexdigest()})


@router.post("/circuit-archive")
def save(body: FileModel, request: Request, response: Response, actor: User):
    result, files = _solve(body, request, actor, response)
    target = Target(project_id=body.project_id, object_id=result["source"]["object_id"])
    store = request.app.state.storage
    with request.app.state.sessions() as db:
        try:
            rev, roles = drafts._access(db, target, actor, lock=True)
            if not rev or rev != result["object_revision_id"]:
                raise HTTPException(409, "工程对象已变化或缺少有效修订，请重新复核")
            chosen = body.target_object_id or target.object_id
            pinned = next((t for t in result["targets"] if t["id"] == chosen), None)
            if not pinned:
                raise HTTPException(422, "仿真归属对象必须来自同一项目和配置的可用修订")
            obj = db.get(m.Object, chosen, with_for_update=True)
            if (not obj or obj.configuration_id != db.get(m.Object, target.object_id).configuration_id
                    or obj.project_id != body.project_id or obj.current_revision_id != pinned["revision_id"]
                    or obj.name != pinned["name"] or obj.lifecycle_status not in ("draft", "active")):
                raise HTTPException(409, "仿真归属对象已变化或冻结，请重新复核")
            result["model_target"] = pinned
            if not roles.intersection({"admin", "architect", "chip_designer", "sim_engineer"}):
                raise HTTPException(403, "当前身份可以复核，但没有保存仿真运行的权限")
            edits.check_origin(db, store, actor, dict(inputs=[result["source"]], fingerprint=body.fingerprint,
                                                     source=analysis._source(body).model_dump()))
            receipt = archive.archive(db, store, actor, roles, body.project_id, result, files)
            db.commit()
            return receipt
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "归档发生冲突，请核对仿真历史后重试") from exc
        except OSError as exc:
            db.rollback()
            raise HTTPException(503, "无法保存电路模型附件，未登记仿真") from exc


@router.get("/circuit-archives")
def history(project_id: str, revision_id: str, page: int, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as db:
        _check_read_access(db, actor, project_id)
        row = db.scalar(select(m.Drawing).join(m.DrawingRevision, m.Drawing.id == m.DrawingRevision.drawing_id)
                        .where(m.DrawingRevision.id == revision_id, m.Drawing.project_id == project_id))
        if not row:
            raise HTTPException(404, "本项目没有指定图纸修订")
        run = m.SimulationRun
        rows = db.scalars(select(run).where(
            run.project_id == project_id, run.kind == archive.KIND,
            run.status == "completed", run.result["source_revision_id"].as_string() == revision_id,
            run.result["page"].as_integer() == page).order_by(run.created_at.desc()).limit(100))
        return {"items":[dict(id=r.id, object_id=r.object_id, created_at=r.created_at,
                              sha256=r.result["artifact_sha256"], kind=r.result["kind"],
                              title=r.result["title"], mode=r.result["mode"], origin=r.result["origin"],
                              boundary=r.result.get("boundary"))
                         for r in rows]}


@router.get("/circuit-archives/{run_id}")
def download(run_id: str, project_id: str, request: Request, actor: User):
    with request.app.state.sessions() as db:
        _check_read_access(db, actor, project_id)
        content = archive.read(db, request.app.state.storage, project_id, run_id)
    return Response(content, media_type="application/json", headers={
        "Cache-Control":"no-store", "Content-Disposition":f'attachment; filename="{run_id}.json"'})


@router.get("/circuit-archives/{run_id}/vector")
def download_vector(run_id: str, project_id: str, request: Request, actor: User):
    from .draft_recognition import _read as read_artifact
    store = request.app.state.storage
    with request.app.state.sessions() as db:
        _check_read_access(db, actor, project_id)
        doc = json.loads(archive.read(db, store, project_id, run_id))
        key = doc["vector_sha256"]
        if key != doc["result"]["sha256"] or key not in {
                doc["source"]["sha256"], doc["files"].get("source.dxf"), doc["files"].get("candidate.dxf")}:
            raise HTTPException(409, "电路模型与矢量底图的关联失效")
        _, raw = read_artifact(store, db.get(m.Artifact, key))
    pdf = doc["result"]["kind"] == "pdf"
    name = f'{run_id}.{"pdf" if pdf else "dxf"}'
    return Response(raw, media_type="application/pdf" if pdf else "image/vnd.dxf", headers={
        "Cache-Control":"no-store", "Content-Disposition":f'attachment; filename="{name}"'})
