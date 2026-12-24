"""AI-assisted CAD previews. Only an explicitly selected, server-rendered preview can be filed."""
from __future__ import annotations

import base64
from collections import OrderedDict
from hashlib import sha256
from importlib.metadata import version
import io
import math
import os
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4
from zipfile import ZipFile

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import cad_trials, draft_assist, draft_cad, models as m
from .auth import Actor, get_actor
from .device_api import _writer
from .object_dossier import _check_read_access
from .preview import render_dxf_svg

router = APIRouter(prefix="/v1/drawing-drafts", tags=["Drawing drafts"])
User = Annotated[Actor, Depends(get_actor)]
KINDS = {"chain": "measurement_diagram", "timing": "test_timing", "plate": "package", "layout": "chip_layout"}
EDITORS = {"architect", "chip_designer", "admin", "test_engineer", "sim_engineer"}
TTL = 1800
_CACHE_LOCK = Lock()
ACTION = "drawing.cad_draft"
SOURCE = "QA-CAD-DRAFT/1"
EDIT_SOURCE = "QA-CAD-EDIT/1"
_DIGEST = {"dxf": "sha256", "zip": "package_sha256", "json": "report_sha256", "dwg": "sha256"}
_ROLE = {"dxf": "source", "zip": "cad_bundle", "json": "feedback_report", "dwg":"source"}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Spec(Body):
    kind: Literal["chain", "timing", "plate", "layout"]
    title: str = Field(min_length=1, max_length=40)
    nodes: list[Annotated[str, Field(min_length=1, max_length=20)]] = Field(max_length=8)
    parameters: dict[str, Annotated[float, Field(strict=True)]] = Field(max_length=4)


class Target(Body):
    project_id: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=80)


class Preview(Target):
    number: str = Field(default="", max_length=24)
    spec: Spec | None = None
    prompt: str = Field(default="", max_length=1000)
    use_model: bool = Field(default=False, strict=True)


class Save(Target):
    preview_id: str = Field(pattern="^[0-9a-f]{32}$")


def _validate(spec: Spec, target: Target, number: str):
    for value in (spec.title, *spec.nodes, target.object_id, number):
        if not value.isprintable() or "%%" in value or "%<" in value or "\\" in value:
            raise ValueError("标题、节点、对象编号和图号须为可打印文本，不能含 CAD 控制符")
    p = spec.parameters
    required = {"timing": {"pulse_ns", "delay_ns", "readout_ns"},
                "plate": {"width_mm", "height_mm", "hole_mm", "edge_mm"},
                "chain": set(), "layout": {"gap_um"}}
    if set(p) != required[spec.kind] or (spec.kind != "chain" and spec.nodes):
        raise ValueError("参数与图纸类型不匹配，请核对字段和单位")
    if spec.kind == "chain" and len(spec.nodes) < 2:
        raise ValueError("测量链路须有 2 至 8 个节点")
    if spec.kind == "timing" and any(not ((k == "delay_ns" and v == 0) or 0.01 <= v <= 1e6)
                                     for k, v in p.items()):
        raise ValueError("时长应在 0.01 至 1,000,000 ns 之间，延迟也可以是 0")
    if spec.kind == "plate":
        if not all(math.isfinite(v) and 0.01 <= v <= 1000 for v in p.values()):
            raise ValueError("底板尺寸应在 0.01 至 1000 mm 之间")
        if p["hole_mm"] >= 2*p["edge_mm"] or 2*p["edge_mm"]+p["hole_mm"] >= min(p["width_mm"], p["height_mm"]):
            raise ValueError("孔位越界或相互接触。请检查孔径、孔中心距边和板宽")
    if spec.kind == "layout":
        if target.project_id != "PRJ-SQ01" or target.object_id not in {"OBJ-Q1", "OBJ-R1", "OBJ-CHIP"}:
            raise ValueError("A01 只适用于 SQ-01 的 Q1、R1 或芯片对象，请先更换所属对象")
        gap = p["gap_um"]
        if not gap.is_integer() or not 50 <= gap <= 250 or gap == 130:
            raise ValueError("试改间隙须为 50 至 250 µm 整数，且应不同于 A01 的 130 µm")


def _access(db, target, actor, *, lock=False):
    if lock and db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    # Acquire locks in project, configuration, object order.
    project = db.get(m.Project, target.project_id, with_for_update=lock)
    cfg_id = db.scalar(select(m.Object.configuration_id).where(
        m.Object.id == target.object_id, m.Object.project_id == target.project_id))
    if not project or not cfg_id:
        raise HTTPException(404, "项目中没有该工程对象")
    cfg = db.get(m.Configuration, cfg_id, with_for_update=lock)
    obj = db.get(m.Object, target.object_id, with_for_update=lock)
    if not obj or obj.project_id != target.project_id:
        raise HTTPException(404, "项目中没有该工程对象")
    _check_read_access(db, actor, obj.project_id)
    roles = actor.roles & EDITORS
    assignments = db.scalars(select(m.RoleAssignment).where(m.RoleAssignment.principal_id == actor.principal_id)).all()
    if assignments:
        roles = roles.intersection(a.role_id for a in assignments if a.revoked_at is None
                                   and (a.scope == "global" or a.project_id == obj.project_id))
    if not roles:
        raise HTTPException(403, "当前身份没有该项目的绘图权限")
    if (project.status != "active" or not cfg or cfg.status != "active" or cfg.project_id != obj.project_id
            or cfg.id != obj.configuration_id or obj.lifecycle_status not in ("active", "draft")):
        raise HTTPException(409, "项目、配置或工程对象已冻结或不可编辑")
    return obj.current_revision_id, roles


def _layout(store, gap, *, preview=True):
    with cad_trials._LOCK:
        try:
            report, archive = cad_trials._trial_bundle(store, gap)
            with ZipFile(io.BytesIO(archive)) as z:
                dxf = z.read(report["trial"] + ".dxf")
            svg = render_dxf_svg(dxf) if preview else None
        except (AssertionError, OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, "A01 试改未通过跨格式核验，未生成图纸") from exc
    checks = [f"KLayout 实测轮廓间距 {report['gap_checked_nm']} nm",
              "仅 " + "、".join(report["changed_layers"]) + " 图层轮廓改变", "端口、尺寸和图块保留"]
    return dict(dxf=dxf, preview=svg, mime="image/svg+xml", package=archive, checks=checks,
                reference_sha256=report["manifest_sha256"],
                tools=report["tools"])


def _cache(request, actor, identifier, insert=None, *, plans=False):
    """Bounded like cad_trials. Eviction never leaves a drawing record in the ledger."""
    with _CACHE_LOCK:
        cache = request.app.state.edit_plans if plans else request.app.state.draft_previews
        now = monotonic()
        while cache and next(iter(cache.values()))[0] <= now:
            cache.popitem(last=False)
        key = actor.principal_id, identifier
        if insert is not None:
            cache[key] = (now + TTL, insert)
            while len(cache) > 32:
                cache.popitem(last=False)
        if key not in cache:
            raise HTTPException(410, "修改方案已失效，请重新解析" if plans else "草图已失效，请重新生成预览")
        return cache[key][1]


@router.get("/capabilities")
def capabilities(response: Response, actor: User):
    from . import draft_klayout

    response.headers["Cache-Control"] = "no-store"
    return {**draft_assist.capabilities(), "cad": "ezdxf " + version("ezdxf"),
            "preview_copy": os.getenv("QUBITATLAS_PREVIEW_COPY") == "1",
            "ttl_minutes": TTL // 60, "klayout_app": draft_klayout.available(), "drawing_edits": True}


@router.post("/preview")
def preview(body: Preview, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as db:
        revision, roles = _access(db, body, actor)
    # Never hold a transaction open over inference or CAD work. Treat AI output as untrusted data.
    if not body.prompt and (not body.spec or body.use_model):
        raise HTTPException(422, "请描述绘图需求或选择一个参数模板")
    identifier = uuid4().hex
    number = body.number or "DRAFT-" + identifier[:8].upper()
    engine, notes, spec = "parameters", [], body.spec
    try:
        if body.prompt:
            result = draft_assist.assist(body.prompt, spec.model_dump() if spec else None, body.use_model)
            engine, notes, spec = result["engine"], result["notes"], Spec.model_validate(result["spec"])
        _validate(spec, body, number)
    except ValidationError as exc:
        raise HTTPException(422, "返回的绘图方案不完整，或节点、名称超长，请简化要求") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if spec.kind == "layout":
        if not roles - {"test_engineer"}:
            raise HTTPException(403, "A01 试改需要芯片设计、架构、仿真或管理权限")
        rendered = _layout(request.app.state.storage, int(spec.parameters["gap_um"]))
        notes = [*notes, "A01 补绘版图仅试改间隙。图名和图号用于台账，模型空间保持 1:1。"]
    else:
        try:
            rendered = draft_cad.render_draft(dict(**spec.model_dump(), object_id=body.object_id, number=number))
        except (ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(422, "CAD 绘制或回读失败，请核对尺寸、文字和本机图框") from exc
    meta = dict(project_id=body.project_id, object_id=body.object_id, object_revision_id=revision,
                spec=spec.model_dump(), engine=engine, number=number,
                tools=rendered.get("tools", {"ezdxf": version("ezdxf")}), checks=rendered["checks"],
                sha256=sha256(rendered["dxf"]).hexdigest(), reference_sha256=rendered.get("reference_sha256"),
                model=draft_assist.capabilities()["model_name"] if body.use_model else None)
    files = {"dxf": (rendered["dxf"], "image/vnd.dxf")}
    if "package" in rendered:
        meta["package_sha256"] = sha256(rendered["package"]).hexdigest()
        files["zip"] = (rendered["package"], "application/zip")
    _cache(request, actor, identifier, (meta, files))
    return {**meta, "preview_id": identifier, "files": list(files), "notes": notes,
            "image": "data:" + rendered["mime"] + ";base64," + base64.b64encode(rendered["preview"]).decode()}


def _read_preview(request, actor, preview_id):
    meta, files = _cache(request, actor, preview_id)
    with request.app.state.sessions() as db:
        revision, roles = _access(db, Target(project_id=meta["project_id"], object_id=meta["object_id"]), actor)
        if (meta["spec"]["kind"] == "layout" or meta.get("drawing_kind") == "chip_layout") and not roles - {"test_engineer"}:
            raise HTTPException(403, "当前身份没有版图试改权限")
        if revision != meta["object_revision_id"]:
            raise HTTPException(409, "对象修订已变化，请重新生成预览")
        if meta.get("edit"):
            from .drawing_edits import check_origin
            check_origin(db, request.app.state.storage, actor, meta["edit"])
    return meta, files


@router.get("/resume/{preview_id}")
def resume(preview_id: str, project_id: str, request: Request, response: Response, actor: User):
    """Resume an assistant handoff using the exact DXF, without executing the prompt again."""
    response.headers["Cache-Control"] = "no-store"
    meta, files = _read_preview(request, actor, preview_id)
    if meta["project_id"] != project_id:
        raise HTTPException(409, "请在草图所属项目中打开此链接")
    if meta.get("edit"):
        raise HTTPException(409, "原图修改请在识图改图工作台复核")
    try:
        image = render_dxf_svg(files["dxf"][0])
    except ValueError as exc:
        raise HTTPException(409, "无法回读该草图，请重新绘制") from exc
    return {**meta, "preview_id": preview_id, "files": list(files),
            "notes": ["来自临时预览链接，请核对图名、所属对象、单位和参数。"],
            "image": "data:image/svg+xml;base64," + base64.b64encode(image).decode()}


@router.get("/{preview_id}/files/{ext}")
def download(preview_id: str, ext: Literal["dxf", "zip", "json", "dwg"], request: Request, actor: User):
    meta, files = _read_preview(request, actor, preview_id)
    if ext not in files:
        raise HTTPException(404, "该图没有此附件")
    raw, mime = files[ext]
    return Response(raw, media_type=mime, headers={"Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="QA-DRAFT-{meta["sha256"][:12]}.{ext}"'})


def _candidate(db, store, actor, roles, body, meta, files, did, rid):
    """Register a checked draft and its source files inside the caller's transaction."""
    spec = meta["spec"]
    revision = meta["object_revision_id"]
    _writer(db, actor)
    db.add(m.Drawing(id=did, project_id=body.project_id, object_id=body.object_id,
          title=spec["title"], number=meta["number"], kind=meta.get("drawing_kind") or KINDS[spec["kind"]],
          tool_route="qubitatlas_cad", status="submitted", candidate_revision_id=rid))
    db.flush()
    links = {}
    primary = meta.get("primary", "dxf")
    for ext, (raw, mime) in files.items():
        up = store.save_bytes(raw, f'QA-DRAFT-{meta["sha256"][:12]}.{ext}', mime)
        # Existing content-addressed files are never overwritten by save_bytes.
        # Only link the candidate after checking the actual persisted content.
        exchange = primary == "dwg" and ext == "dxf"
        expected = meta["exchange_sha256" if exchange else _DIGEST[ext]]
        path = store.path_for(up.sha256)
        if up.sha256 != expected or path.stat().st_size != len(raw) or sha256(path.read_bytes()).hexdigest() != expected:
            raise HTTPException(409, "归档文件与预览摘要不一致，请核对资料库")
        if db.get(m.Artifact, up.sha256) is None:
            db.add(m.Artifact(sha256=up.sha256, byte_size=up.byte_size, media_type=mime))
        links[ext] = m.ArtifactLink(id="AL-"+uuid4().hex, artifact_sha=up.sha256, filename=up.filename,
            owner_type="drawing_revision", owner_id=rid, created_by=actor.principal_id,
            role="dxf_exchange" if exchange else _ROLE[ext])
    db.flush()
    edit = meta.get("edit")
    source = EDIT_SOURCE if edit and edit["intent"]["mode"] in ("pulse", "entity") else SOURCE
    db.add(m.DrawingRevision(id=rid, drawing_id=did, revision_no=1, source_revision=source,
           artifact_sha=meta["sha256"], filename=links[primary].filename, status="candidate",
           notes="CAD 辅助绘制，待工程核验，禁止据此投产", created_by=actor.principal_id))
    db.add_all(links.values())
    tool = meta["tools"]["engine"] if primary == "dwg" else "ezdxf " + meta["tools"]["ezdxf"]
    if edit:
        for origin in edit["inputs"]:
            db.add(m.ProvenanceEdge(id="PE-"+uuid4().hex, output_type="drawing_revision", output_id=rid,
                   input_type="drawing_revision", input_id=origin["revision_id"], relation="derived_from",
                   artifact_sha=origin["sha256"], tool_version=tool))

    db.add(m.ProvenanceEdge(id="PE-"+uuid4().hex, output_type="drawing_revision", output_id=rid,
           input_type="object", input_id=body.object_id, input_revision=revision, relation="produced_from",
           artifact_sha=meta["sha256"], tool_version=tool))
    db.add(m.AuditEvent(id="EVT-"+uuid4().hex, actor_id=actor.principal_id,
           actor_role=sorted(roles)[0] if actor.authenticated else "system", action=ACTION,
           entity_type="drawing_revision", entity_id=rid, result="success", metadata_=meta))


@router.post("/save", status_code=201)
def save(body: Save, request: Request, actor: User):
    meta, files = _cache(request, actor, body.preview_id)
    if (meta["project_id"], meta["object_id"]) != (body.project_id, body.object_id):
        raise HTTPException(409, "所属对象不一致，请重新生成预览")
    spec = meta["spec"]
    did, rid = "DWG-" + body.preview_id, "REV-" + uuid4().hex
    with request.app.state.sessions() as db:
        try:
            revision, roles = _access(db, body, actor, lock=True)
            if (spec["kind"] == "layout" or meta.get("drawing_kind") == "chip_layout") and not roles - {"test_engineer"}:
                raise HTTPException(403, "当前身份没有版图试改权限")
            if revision != meta["object_revision_id"]:
                raise HTTPException(409, "对象修订已变化，请重新生成预览")
            if meta.get("edit"):
                from .drawing_edits import check_origin
                check_origin(db, request.app.state.storage, actor, meta["edit"])
            _candidate(db, request.app.state.storage, actor, roles, body, meta, files, did, rid)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "图号已存在或本预览已保存，请核对台账") from exc
        except OSError as exc:
            db.rollback()
            raise HTTPException(503, "暂时无法写入或读取图纸资料库，未登记候选修订") from exc
    return {"id": did, "revision_id": rid, "sha256": meta["sha256"], "status": "candidate"}


@router.get("/revisions/{revision_id}")
def recipe(revision_id: str, project_id: str, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.sessions() as db:
        _check_read_access(db, actor, project_id)
        meta = db.scalar(select(m.AuditEvent.metadata_).join(m.DrawingRevision,
            m.DrawingRevision.id == m.AuditEvent.entity_id).join(m.Drawing,
            m.Drawing.id == m.DrawingRevision.drawing_id).where(m.Drawing.project_id == project_id,
            m.AuditEvent.action == ACTION, m.AuditEvent.entity_id == revision_id))
        if not meta:
            raise HTTPException(404, "该修订没有 CAD 绘图参数")
        package = db.scalar(select(m.ArtifactLink.artifact_sha).where(m.ArtifactLink.owner_id == revision_id,
            m.ArtifactLink.owner_type == "drawing_revision", m.ArtifactLink.role == "cad_bundle"))
        if meta.get("edit"):
            report = db.scalar(select(m.ArtifactLink.artifact_sha).where(m.ArtifactLink.owner_id == revision_id,
                m.ArtifactLink.owner_type == "drawing_revision", m.ArtifactLink.role == "feedback_report"))
            exchange = db.scalar(select(m.ArtifactLink.artifact_sha).where(m.ArtifactLink.owner_id == revision_id,
                m.ArtifactLink.owner_type == "drawing_revision", m.ArtifactLink.role == "dxf_exchange"))
            if (not report or report != meta.get("report_sha256") or package != meta.get("package_sha256")
                    or exchange != meta.get("exchange_sha256")):
                raise HTTPException(409, "派生附件与改图记录不一致，请核对资料库")
        return {**meta, "package_sha256": package}


def register_drafts(app):
    from . import circuit_api
    from .drawing_edits import router as edit_router
    from .drawing_markups import router as markup_router
    from .drawing_analysis import router as analysis_router
    app.state.edit_plans = OrderedDict()
    app.state.draft_previews = OrderedDict()
    app.include_router(router)
    app.include_router(edit_router)
    app.include_router(markup_router)
    app.include_router(analysis_router)
    circuit_api.register(app)
