"""Read an active drawing, preview a bounded plan, then check the actual edited CAD bytes."""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from threading import BoundedSemaphore
import base64
import io
import json
import math

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, StrictBool, StrictFloat, StrictInt
from sqlalchemy import select

from . import cad_trials, draft_feedback, draft_goals, draft_intent, draft_recognition, draft_timing
from . import drawing_drafts as drafts, models as m
from .cad_exchange import compare_dxf
from .device_solver import digest
from .drawing_drafts import Body, Target, User
from .object_dossier import _check_read_access
from .preview import render_dxf_svg

router = APIRouter(prefix="/v1/drawing-edits", tags=["CAD design verification"])


class Source(Body):
    project_id: str = Field(min_length=1, max_length=80)
    revision_id: str | None = Field(default=None, min_length=1, max_length=80)
    page: StrictInt = Field(default=1, ge=1, le=10000)


class Plan(Source):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    prompt: str = Field(min_length=1, max_length=500)
    use_model: StrictBool = False


class Execute(Body):
    project_id: str = Field(min_length=1, max_length=80)
    plan_id: str = Field(pattern="^[a-f0-9]{32}$")
    grid: StrictInt = 512
    drive_mhz: StrictFloat = Field(default=30., gt=0, le=1000)
    detuning_mhz: StrictFloat = Field(default=0., ge=-1000, le=1000)
    number: str = Field(default="", max_length=24)


def _sha(raw):
    return sha256(raw).hexdigest()


def _image(svg):
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")


def _ref(r):
    return {key:r[key] for key in ("drawing_id","revision_id","object_id","sha256","number",
                                   "page","filename","status")}


def _bundle(raw, source, manifest, base_gds, gap, project_id):
    try:
        with ZipFile(io.BytesIO(raw)) as z:
            info = json.loads(z.read("report.json"))
            name = info["trial"]
            gds = z.read(name+".gds")
            if not (info["manifest_sha256"] == manifest and info["project_id"] == project_id
                    and info["parameter"] == "r1_q1_gap_um"
                    and info["reference_gds_sha256"] == _sha(base_gds)
                    and info["gap_checked_nm"] == gap*1000 and info["changed_layers"] == ["D904_R1"]
                    and z.read(name+".dxf") == source and info["sha256"][name+".gds"] == _sha(gds)
                    and all(_sha(z.read(k)) == v for k,v in info["sha256"].items())):
                raise ValueError
            return gds
    except (BadZipFile, ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        raise HTTPException(409, "GDS 与候选图、基线或核对记录不一致，不能比较") from exc


def _generated_meta(db, record):
    """Check that the selected generated DXF still belongs to this object revision."""
    revision = record["revision_id"]
    rev = db.get(m.DrawingRevision, revision)
    events = db.scalars(select(m.AuditEvent.metadata_).where(m.AuditEvent.entity_type == "drawing_revision",
        m.AuditEvent.entity_id == revision, m.AuditEvent.action == drafts.ACTION, m.AuditEvent.result == "success",
        m.AuditEvent.actor_id == rev.created_by).limit(2)).all()
    meta = events[0] if len(events) == 1 else None
    obj = db.get(m.Object, record["object_id"])
    if (not isinstance(meta, dict) or not obj or meta.get("sha256") != record["sha256"]
            or meta.get("project_id") != record["project_id"] or meta.get("object_id") != obj.id
            or not obj.current_revision_id or obj.current_revision_id != meta.get("object_revision_id")
            or meta.get("number") != record["number"]):
        raise HTTPException(409, "图纸与生成记录或当前对象修订不匹配，请更换底图")
    return meta


def _saved_layout(db, store, record, original, manifest, base):
    """Accept only matching server-produced CAD archives attached to this exact revision."""
    revision = record["revision_id"]
    meta = _generated_meta(db, record)
    package = db.scalar(select(m.ArtifactLink.artifact_sha).where(m.ArtifactLink.owner_type == "drawing_revision",
        m.ArtifactLink.owner_id == revision, m.ArtifactLink.role == "cad_bundle"))
    if not package or package != meta.get("package_sha256") or meta.get("reference_sha256") != manifest:
        raise HTTPException(409, "缺少与底图对应的 GDS 图包或补绘依据已变化")
    try:
        spec = drafts.Spec.model_validate(meta.get("spec"))
        target = Target(project_id=record["project_id"], object_id=record["object_id"])
        if spec.kind != "layout" or spec.title != record["title"]:
            raise ValueError
        drafts._validate(spec, target, record["number"])
    except ValueError as exc:
        raise HTTPException(409, "依据版图的尺寸记录无效") from exc
    gap = int(spec.parameters["gap_um"])
    _, archive = draft_recognition._read(store, db.get(m.Artifact, package))
    stream = _bundle(archive, original, manifest, base, gap, record["project_id"])
    return gap, stream, package


def _resolve(db, store, actor, source):
    """All browser-supplied identifiers are re-resolved in the authorized project."""
    project = source.project_id
    _check_read_access(db, actor, project)
    result = dict(source=source.model_dump(), inputs=[], mode="read_only", alerts=[], record=None,
                  object_id=None, object_revision_id=None, revision_id=source.revision_id)
    data = {}
    rec = None
    if source.revision_id:
        rec = draft_recognition.recognize(db, store, project, source.revision_id, source.page)
        result.update(record=rec, inputs=[_ref(rec)], alerts=list(rec["alerts"]))
        result["semantics_sha256"] = digest(rec["semantics"])
        if rec["format"] == "dwg":
            result["preview_sha256"] = rec["structure"].get("preview_sha256")
    elif source.page != 1:
        raise HTTPException(422, "A01 底稿没有指定的图册页码")
    sheet = (rec or {}).get("sheet") or {}
    if sheet.get("page") == 4 and rec["format"] in ("pdf","dwg"):
        # Keep the original document as evidence. Only its digest-matched companion is editable.
        companion = next((r for r in sheet["related"] if r["number"] == "SQ01-RABI-TIMING"),None)
        if companion:
            rec = draft_recognition.recognize(db, store, project, companion["revision_id"])
            result["inputs"].append(_ref(rec))
            result["alerts"].append("按已校验的第 4 页关联到独立 Rabi DXF。只修改 DXF 副本。")
    if rec and rec["format"] == "dxf":
        _, raw = draft_recognition._read(store, db.get(m.Artifact, rec["sha256"]))
        timing = rec["timing"]
        if timing:
            data["dxf"] = raw
            result.update(timing=timing, basis=rec["filename"])
            result["alerts"].extend(timing["notes"])
            if timing["kind"] == "rabi" and timing["editable"]:
                if db.get(m.DrawingRevision, rec["revision_id"]).source_revision == drafts.EDIT_SOURCE:
                    _generated_meta(db, rec)
                result.update(mode="pulse", value=timing["pulse_ns"], limits=timing["editable_range_ns"],
                              object_id=rec["object_id"], fixed=f"保持读出起点 {timing['read_start_ns']:g} ns、XY 峰值和其余波形")
        elif rec.get("spec"):
            data["dxf"] = raw
            result.update(mode="template", basis=rec["filename"], object_id=rec["object_id"],
                          template_sha256=digest(rec["spec"]),
                          fixed="沿用原图的模板类型和所属工程对象，保留未指定参数")
    mapped = rec and rec["a01_reference"] and source.page in (3,10,11)
    generated = rec and rec["format"] == "dxf" and not data and db.get(
        m.DrawingRevision, rec["revision_id"]).source_revision == drafts.SOURCE and db.get(
        m.Drawing, rec["drawing_id"]).kind == "chip_layout"
    if not rec or mapped or generated:
        if project != "PRJ-SQ01":
            raise HTTPException(422, "A01 补绘底稿仅适用于 SQ-01 项目")
        _, manifest = cad_trials._baseline(store)
        base = cad_trials._input(store, "gds")
        if generated:
            gap, stream, package = _saved_layout(db, store, rec, raw, manifest, base)
            result["package_sha256"] = package
        else:
            gap, raw, stream = 130, cad_trials._input(store, "dxf"), base
        data.update(dxf=raw, gds=stream, base=base)
        result.update(mode="layout", basis=rec["filename"] if generated else "SQ01-A01-PLAN.dxf",
                      object_id=rec["object_id"] if generated else "OBJ-Q1",
                      value=gap, limits=[50,250], fixed="仅改 D904_R1 轮廓，保留端口、图块和尺寸",
                      manifest_sha256=manifest, gds_sha256=_sha(stream))
        result["alerts"].append("A01 为概念补绘。图册仅提供器件关系，间隙来自 CAD 底稿。")
    if result["mode"] != "read_only":
        target = Target(project_id=project,object_id=result["object_id"])
        revision, roles = drafts._access(db, target, actor)
        if result["mode"] == "layout" and not roles - {"test_engineer"}:
            raise HTTPException(403,"当前身份没有版图试改权限")
        result.update(object_revision_id=revision, dxf_sha256=_sha(data["dxf"]))
    else:
        result["alerts"].append("未启用参数化改绘。可用的图元操作以单独检查结果为准。"
                                if rec["format"] in ("dwg", "dxf") and not rec.get("timing")
                                else "该修订可识别和圈注，未启用自动改绘。")
    result["fingerprint"] = digest({k:v for k,v in result.items() if k not in {"record","alerts"}})
    return result, data


def _load(request, actor, source, fingerprint=None):
    with request.app.state.sessions() as db:
        context, data = _resolve(db, request.app.state.storage, actor, source)
    if fingerprint and context["fingerprint"] != fingerprint:
        raise HTTPException(409, "底图、关联修订或设计条件已变化，请重新识别")
    return context, data


@router.post("/recognize")
def recognize(body: Source, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    context, data = _load(request, actor, body)
    if data.get("dxf"):
        try:
            context["image"] = _image(render_dxf_svg(data["dxf"]))
        except ValueError as exc:
            raise HTTPException(422, "DXF 暂时无法预览，请核对图元和草图版本") from exc
    return context


@router.post("/plan")
def plan(body: Plan, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    source = Source(project_id=body.project_id,revision_id=body.revision_id,page=body.page)
    context, _ = _load(request, actor, source, body.fingerprint)
    if context["mode"] == "read_only":
        raise HTTPException(422, "没有可安全修改的 CAD 底稿")
    try:
        if context["mode"] == "template":
            from . import draft_template_edit
            intent = draft_template_edit.intent(body.prompt, context, body.use_model)
        else:
            intent = draft_intent.resolve(body.prompt, context, body.use_model)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    identifier = uuid4().hex
    material = {"source":source.model_dump(), "intent":intent, "fingerprint":body.fingerprint}
    drafts._cache(request, actor, identifier, material, plans=True)
    return {**material, "plan_id":identifier}


_SEARCH_SLOTS = BoundedSemaphore(2)


class Optimize(Plan):
    lower: StrictFloat
    upper: StrictFloat
    budget: StrictInt = Field(default=4, ge=2, le=6)
    grid: StrictInt = 512
    drive_mhz: StrictFloat = Field(default=30., gt=0, le=1000)
    detuning_mhz: StrictFloat = Field(default=0., ge=-1000, le=1000)


def _settings(mode, body):
    if mode == "pulse":
        return dict(drive_mhz=body.drive_mhz, detuning_mhz=body.detuning_mhz)
    if body.grid not in (512,768):
        raise ValueError("请选择 512 或 768 双网格。")
    return dict(grid=body.grid)


@router.post("/optimize")
def optimize(body: Optimize, request: Request, response: Response, actor: User):
    """Bounded inverse search. Only server-evaluated rows receive executable plan IDs."""
    response.headers["Cache-Control"] = "no-store"
    source = Source(project_id=body.project_id,revision_id=body.revision_id,page=body.page)
    ctx, data = _load(request, actor, source, body.fingerprint)
    mode = ctx["mode"]
    if mode not in ("pulse","layout"):
        raise HTTPException(422,"当前图纸仅供核对，尚无可验证的反推参数。")
    a,b = ctx["limits"]
    if not a <= body.lower < body.upper <= b:
        raise HTTPException(422,f"搜索上下限必须递增且在 {a:g} 至 {b:g} 范围内。")
    bounds = [body.lower,body.upper]
    if mode == "layout" and any(not v.is_integer() for v in bounds):
        raise HTTPException(422,"间隙搜索须为整数微米。")
    if mode == "pulse" and any(round(v,3) != v for v in bounds):
        raise HTTPException(422,"脉宽搜索上下限最多保留三位小数。")
    if not _SEARCH_SLOTS.acquire(blocking=False):
        raise HTTPException(429,"已有两项图纸搜索正在运行，请稍后重试。")
    try:
        settings = _settings(mode,body)
        goal = draft_goals.parse(body.prompt,mode,body.use_model)
        if mode == "pulse":
            result = draft_goals.pulse_search(ctx["value"],bounds,goal,**settings)
        else:
            def evaluate(gap):
                return _layout(request.app.state.storage,body.project_id,ctx,data,gap,body,trial=True)[1]
            result = draft_goals.layout_search(ctx["value"],bounds,goal,body.budget,evaluate)
        study = {**result, "goal":goal, "bounds":bounds, "settings":settings, "mode":mode,
                 "source_fingerprint":body.fingerprint, "budget":body.budget if mode=="layout" else None}
        study["sha256"] = digest(study)
        plans = []
        for row in result["candidates"]:
            target = row["parameter"]
            if not body.lower <= target <= body.upper:
                raise ValueError("试算点超出搜索范围。")
            prompt = (f"把 XY 脉宽改成 {target:.3f} ns" if mode=="pulse"
                      else f"把 R1 与 Q1 的间隙改成 {target:g} µm")
            intent = draft_intent.resolve(prompt,ctx)
            if intent["target"] != target:
                raise ValueError("候选与 CAD 的参数精度不一致。")
            intent.update(engine="inverse_design", model=goal["model"])
            material = dict(source=source.model_dump(),intent=intent,fingerprint=body.fingerprint,study=study)
            identifier = uuid4().hex
            drafts._cache(request,actor,identifier,material,plans=True)
            plans.append({"plan_id":identifier, "intent":intent})
        return {"study":study,"plans":plans}
    except (RuntimeError, ValueError, ArithmeticError, OSError) as exc:
        raise HTTPException(422,f"未能完成目标反推。{exc}") from exc
    finally:
        _SEARCH_SLOTS.release()


def _check_selected(study, target, feedback):
    """Simulation must be rerun using the generated CAD, not copied from the shortlist."""
    row = next((v for v in study["candidates"] if v["parameter"] == target),None)
    key = study["goal"]["metric"]
    after = feedback["after"]
    if not row or not math.isclose(after[key],row["value"],abs_tol=1e-8,rel_tol=1e-9):
        raise HTTPException(409,"回读后的仿真与试算点不一致，请重新反推。")
    if study["mode"] == "layout":
        coarse = (after["mesh"]["coarse"] or {}).get(key)
        if (after["mask_sha256"] != row["mask_sha256"] or feedback["status"] != row["status"]
                or (coarse is None) != (row["coarse"] is None)
                or coarse is not None and not math.isclose(coarse,row["coarse"],abs_tol=1e-8,rel_tol=1e-9)):
            raise HTTPException(409,"版图采样或粗网格结果不一致，请重新反推。")
    return {"parameter":target, "value":after[key], "error":after[key]-study["goal"]["target"],
            "chosen_by_search":target == study["selected"],"trial_rechecked":True}


def _with_native_package(package, native):
    """Keep the original GDS, DXF and layer styles and pin the native review to the same manifest."""
    buf = io.BytesIO()
    with ZipFile(io.BytesIO(package)) as old, ZipFile(buf,"w",ZIP_DEFLATED) as new:
        info = json.loads(old.read("report.json"))
        for name in info["sha256"]:
            new.writestr(name,old.read(name))
        info["sha256"]["KLayout-review.zip"] = _sha(native)
        new.writestr("KLayout-review.zip",native)
        new.writestr("report.json",json.dumps(info,indent=2,ensure_ascii=False).encode())
    return buf.getvalue()


@router.get("/{preview_id}/native")
def native_download(preview_id: str, request: Request, actor: User):
    package = drafts.download(preview_id,"zip",request,actor)
    with ZipFile(io.BytesIO(package.body)) as z:
        if "KLayout-review.zip" not in z.namelist():
            raise HTTPException(404,"该图未生成原生复核包。")
        native = z.read("KLayout-review.zip")
        if _sha(native) != json.loads(z.read("report.json"))["sha256"]["KLayout-review.zip"]:
            raise HTTPException(409,"原生复核包摘要不一致。")
    return Response(native, media_type="application/zip",headers={"Cache-Control":"no-store",
        "Content-Disposition":f'attachment; filename="KLayout-{_sha(native)[:12]}.zip"'})


def _layout(store, project, context, data, target, body, *, trial=False):
    gap = int(target)
    render = drafts._layout(store, gap, preview=not trial)
    stream = _bundle(render["package"],render["dxf"],context["manifest_sha256"],data["base"],gap,project)
    diff = compare_dxf(data["dxf"],render["dxf"])
    changed = [item for item in diff["layers"] if not item["match"]]
    if (diff["status"] != "changed" or [c["layer"] for c in changed] != ["D904_R1"]
            or not all(diff[k] for k in ("ports_preserved","blocks_preserved","dimensions_preserved"))):
        raise HTTPException(409,"相对所选底图出现计划外的图层、端口或结构差异")
    report = draft_feedback.compare_layout(data["gds"],stream,context["value"],gap,body.grid)
    if trial:
        return render, report, [], {}
    from .draft_native import review_layout
    native, summary = review_layout(data["gds"],stream,int(context["value"]),gap)
    if (summary["sha256"] != _sha(native) or summary["after_gds_sha256"] != report["after"]["gds_sha256"]
            or not math.isclose(summary["xor_um2"],changed[0]["xor_um2"],abs_tol=.001,rel_tol=1e-8)):
        raise ValueError("KLayout 差异面积与 DXF 回读不一致。")
    render["package"] = _with_native_package(render["package"],native)
    render["checks"].append("KLayout 原生 OASIS 回读及差异面积一致")
    changes = [f"R1–Q1 间隙 {context['value']} → {gap} µm",
               f"D904_R1 对称差面积 {changed[0]['xor_um2']:g} µm²，其他图层一致"]
    return render, report, changes, {"layers":changed, "gap_checked_nm":gap*1000, "native":summary,
        "sections": [_gap_section(data["gds"],context["value"]), _gap_section(stream,gap)]}


def _gap_section(raw, expected):
    """Clip real metal, not the DXF stroke width, to an identical window in both variants."""
    from klayout import db
    layout = db.Layout()
    layout.read_bytes(raw)
    top = layout.top_cell()
    scale = layout.dbu
    x0, y0, x1, y1 = 5380, 6460, 7120, 7180
    crop = db.Box(*(round(v/scale) for v in (x0,y0,x1,y1)))
    section = {"width":x1-x0,"height":y1-y0,"unit":"µm","origin_um":[x0,y0]}
    edges = []
    for label,layer in (("r1",904),("q1",905)):
        metal = (db.Region(top.begin_shapes_rec(layout.find_layer(layer,0))) & db.Region(crop)).merged()
        if metal.is_empty():
            raise ValueError("间隙复核区域缺少目标导体")
        edges.append(metal.bbox().bottom if label=="r1" else metal.bbox().top)
        section[label] = [[[round(p.x*scale-x0,3),round(y1-p.y*scale,3)]
                           for p in poly.each_point_hull()] for poly in metal.each()]
    gap = round((edges[0]-edges[1])*scale,3)
    if gap != expected:
        raise ValueError("局部窗口与轮廓间距核对不符")
    section.update(gap_um=gap, edge_y=[round(y1-y*scale,3) for y in edges])
    return section


def _pulse(data, target, body):
    render = draft_timing.edit(data["dxf"],target)
    before, after = render["before"], render["after"]
    report = draft_feedback.compare_pulse(before["pulse_ns"],after["pulse_ns"],body.drive_mhz,body.detuning_mhz)
    if any(abs(r["normalized_area"] - report["solver"]["normalized_area"]) > 1e-6 for r in [before,after]):
        raise HTTPException(409, "回读包络与求解器假设不一致")
    return render, report, render["changes"], {"before":before,"after":after}


@router.post("/execute")
def execute(body: Execute, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    plan = drafts._cache(request, actor, body.plan_id, plans=True)
    source = Source.model_validate(plan["source"])
    if source.project_id != body.project_id:
        raise HTTPException(409, "项目与改图方案不一致")
    context, data = _load(request, actor, source, plan["fingerprint"])
    intent, identifier = plan["intent"], uuid4().hex
    number = body.number or "EDIT-" + identifier[:8].upper()
    if not number.isprintable() or any(v in number for v in ("\\", "%%", "%<")):
        raise HTTPException(422,"请使用普通文本图号")
    target = intent["target"]
    try:
        if plan.get("study") and plan["study"]["settings"] != _settings(context["mode"],body):
            raise HTTPException(409,"仿真输入与目标反推时不一致，请重新搜索。")
        if context["mode"] == "layout":
            if body.grid not in (512,768):
                raise ValueError("双网格验证请选择 512 或 768")
            render, feedback, changes, readback = _layout(request.app.state.storage,body.project_id,context,data,target,body)
            spec = dict(kind="layout",title=f"A01 读出间隙试改 · {target:g} µm",nodes=[],parameters={"gap_um":target})
        elif context["mode"] == "pulse":
            render, feedback, changes, readback = _pulse(data,target,body)
            spec = dict(kind="timing",title=f"Rabi 原图试改 · XY {target:g} ns",nodes=[],parameters={"pulse_ns":target})
        elif context["mode"] == "template":
            from . import draft_template_edit
            render, feedback, changes, readback, spec = draft_template_edit.apply(context, intent, number)
        else:
            raise ValueError("当前底稿只读")
    except (RuntimeError, ValueError, OverflowError, OSError) as exc:
        raise HTTPException(422,f"CAD 或仿真核对未完成。{exc}") from exc
    if plan.get("study"):
        readback["selection"] = _check_selected(plan["study"],target,feedback)
    files = {"dxf": (render["dxf"],"image/vnd.dxf")}
    if "package" in render:
        files["zip"] = (render["package"],"application/zip")
    edit = {**plan, "basis":context["basis"], "inputs":context["inputs"], "readback":readback,
            "before_sha256":context["dxf_sha256"],"after_sha256":_sha(render["dxf"]),
            "checks":render["checks"], "changes":changes,"feedback":feedback,
            "object_id":context["object_id"], "object_revision_id":context["object_revision_id"],
            "number":number, "tools":render.get("tools",{"ezdxf":version("ezdxf")}),
            "manifest_sha256":render.get("reference_sha256", context.get("manifest_sha256")),
            "reference_package_sha256":context.get("package_sha256"),
            "package_sha256":_sha(render["package"]) if "package" in render else None}
    if (context.get("record") or {}).get("semantics"):
        edit["semantics"] = context["record"]["semantics"]
    files["json"] = (json.dumps(edit, ensure_ascii=False, allow_nan=False, indent=2).encode(), "application/json")
    meta = dict(project_id=body.project_id, object_id=context["object_id"],object_revision_id=context["object_revision_id"],
                number=number, spec=spec, engine=intent["engine"],model=intent["model"],
                checks=render["checks"],tools=edit["tools"],sha256=edit["after_sha256"],
                package_sha256=edit["package_sha256"],reference_sha256=edit["manifest_sha256"],
                edit=edit, report_sha256=_sha(files["json"][0]))
    drafts._cache(request,actor,identifier,(meta,files))
    return {**meta,"files":list(files),"preview_id":identifier,"image":_image(render["preview"])}


def check_origin(db,store,actor,edit):
    """Lock inputs and repeat the same recognition before committing a derived candidate."""
    for item in sorted(edit["inputs"],key=lambda r:r["drawing_id"]):
        db.get(m.Drawing,item["drawing_id"],with_for_update=True,populate_existing=True)
        db.get(m.DrawingRevision,item["revision_id"],with_for_update=True,populate_existing=True)
    current, _ = _resolve(db,store,actor,Source.model_validate(edit["source"]))
    if current["fingerprint"] != edit["fingerprint"]:
        raise HTTPException(409,"原图或关联修订已变化，请重新识别后改图")
