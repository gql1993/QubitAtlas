"""Revision-bound drawing analysis. Recognition output never grants write authority."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from importlib.metadata import version
import json
from threading import BoundedSemaphore
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, StrictFloat

from . import draft_consult, draft_recognition, drawing_drafts as drafts, drawing_edits as edits, models as m
from .drawing_drafts import Target, User

router = APIRouter(prefix="/v1/drawing-edits", tags=["Engineering drawing analysis"])
_SLOTS = BoundedSemaphore(2)


class Analysis(edits.Source):
    revision_id: str = Field(min_length=1, max_length=80)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class Question(Analysis):
    prompt: str = Field(min_length=1, max_length=450)
    send_text: Literal["deepseek"]


class Change(Analysis):
    handle: str = Field(min_length=1, max_length=80)
    action: Literal["move", "text", "radius"]
    dx: StrictFloat | None = None
    dy: StrictFloat | None = None
    radius: StrictFloat | None = None
    text: str | None = Field(default=None, min_length=1, max_length=240)


def _source(body):
    return edits.Source(project_id=body.project_id, revision_id=body.revision_id, page=body.page)


def _resolve(body, request, actor, response, formats=None, *, write=False):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.storage
    with request.app.state.sessions() as db:
        ctx, _ = edits._resolve(db, store, actor, _source(body))
        if ctx["fingerprint"] != body.fingerprint:
            raise HTTPException(409, "原图、修订或设计条件已变化，请重新识别")
        rec = ctx["record"]
        if formats and rec["format"] not in formats:
            raise HTTPException(422, "所选原图不支持本项操作")
        kind = db.get(m.Drawing, rec["drawing_id"]).kind
        revision = None
        if write:
            revision, roles = drafts._access(db, Target(project_id=body.project_id, object_id=rec["object_id"]), actor)
            if kind == "chip_layout" and not roles - {"test_engineer"}:
                raise HTTPException(403, "当前身份没有版图试改权限")
        _, raw = draft_recognition._read(store, db.get(m.Artifact, rec["sha256"]))
    return ctx, raw, kind, revision


@contextmanager
def _work():
    if not _SLOTS.acquire(blocking=False):
        raise HTTPException(429, "图纸计算中，请稍后再试")
    try:
        yield
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    finally:
        _SLOTS.release()


def _evidence(ctx, result):
    rec = ctx["record"]
    return dict(source=edits._ref(rec), fingerprint=ctx["fingerprint"], result=result)


@router.get("/tools")
def tools(request: Request, response: Response, actor: User):
    from . import draft_ocr, drawing_entities
    response.headers["Cache-Control"] = "no-store"
    return {"ocr": draft_ocr.capabilities(), "dwg": drawing_entities.capabilities(),
            "deepseek": draft_consult.enabled(request, actor), "model": draft_consult.MODEL}


@router.post("/consult")
def consult(body: Question, request: Request, response: Response, actor: User):
    ctx, _, _, _ = _resolve(body, request, actor, response, write=True)
    # No history, geometry, OCR, document names or revision IDs leave this host.
    try:
        answer = draft_consult.consult(request, actor, body.prompt)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    answer["applicable"] = False
    if answer["command"]:
        try:
            if ctx["mode"] in ("pulse", "layout"):
                from .draft_intent import resolve
                parse = resolve
            elif ctx["mode"] == "template":
                from .draft_template_edit import intent
                parse = intent
            else:
                raise ValueError("该原图仅供分析，请核对意见。")
            # The model may restate an edit, never introduce another value,
            # silently omit a negation or turn a question into a command.
            baseline = parse(body.prompt, ctx)
            plan = parse(answer["command"], ctx)
            if (baseline["target"] != plan["target"] or baseline.get("spec") != plan.get("spec")):
                raise ValueError("模型建议和原始文字的本机核对不一致，无法采用。")
            answer.update(applicable=True, diff={"label":plan["label"],"before":plan["before"],
                                                 "target":plan["target"],"unit":plan["unit"]})
        except ValueError as exc:
            answer["notice"] = str(exc)
    return _evidence(ctx, answer)


@router.post("/ocr")
def ocr(body: Analysis, request: Request, response: Response, actor: User):
    from . import draft_ocr
    ctx, raw, _, _ = _resolve(body, request, actor, response, {"pdf", "png", "jpeg", "dwg"})
    rec = ctx["record"]
    if rec["format"] == "dwg":
        expected = rec["structure"].get("preview_sha256")
        path = request.app.state.storage.root.parent / "previews" / (rec["sha256"] + ".dwg.png")
        try:
            if not expected or path.is_symlink() or path.stat().st_size > 32*1024**2:
                raise ValueError
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != expected:
                raise ValueError
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "需要与当前 DWG 摘要一致的预览图") from exc
    with _work():
        result = draft_ocr.recognize(raw, rec["format"], body.page)
    return _evidence(ctx, result)


@router.post("/topology")
def topology(body: Analysis, request: Request, response: Response, actor: User):
    from . import draft_topology, drawing_entities
    ctx, raw, _, _ = _resolve(body, request, actor, response, {"pdf", "dxf", "dwg"})
    kind = ctx["record"]["format"]
    with _work():
        if kind == "dwg":
            raw = drawing_entities.to_dxf(raw)
        result = draft_topology.analyze(raw, "pdf" if kind == "pdf" else "dxf", body.page)
    return dict(**_evidence(ctx, result), vector_sha256=sha256(raw).hexdigest(), converted=kind=="dwg")


def _restriction(rec):
    if rec.get("timing"):
        return "该时序图已按专用波形规则识别，请使用时序编辑或圈注。"
    if rec.get("spec"):
        return "已验证模板请使用参数改绘，保留参数和回读约束。"
    return ""


@router.post("/entities")
def entities(body: Analysis, request: Request, response: Response, actor: User):
    from . import drawing_entities
    ctx, raw, _, _ = _resolve(body, request, actor, response, {"dxf", "dwg"})
    with _work():
        result = drawing_entities.inspect(raw)
    return dict(**_evidence(ctx, result), restriction=_restriction(ctx["record"]))


@router.post("/entity-preview")
def revise(body: Change, request: Request, response: Response, actor: User):
    from . import drawing_entities
    ctx, raw, kind, revision = _resolve(body, request, actor, response, {"dxf", "dwg"}, write=True)
    rec = ctx["record"]
    if reason := _restriction(rec):
        raise HTTPException(422, reason)
    args = body.model_dump(include={"dx","dy","radius","text"}, exclude_none=True)
    keys = {"move":{"dx","dy"}, "text":{"text"}, "radius":{"radius"}}
    if set(args) != keys[body.action]:
        raise HTTPException(422, "图元操作与修改参数不匹配")
    with _work():
        result = drawing_entities.edit(raw, body.handle, body.action, **args)
    report = result["report"]
    dxf, dwg = result["dxf"], result.get("dwg")
    if (not dxf or sha256(dxf).hexdigest() != report["dxf_sha256"]
            or rec["sha256"] != report["source_sha256"]
            or (sha256(dwg).hexdigest() if dwg else None) != report.get("dwg_sha256")):
        raise HTTPException(409, "图元回读摘要与待交付文件不一致")
    token = uuid4().hex
    number = "CAD-" + token[:10].upper()
    primary = "dwg" if dwg else "dxf"
    digest = report[primary+"_sha256"]
    intent = {"mode":"entity", "handle":body.handle, "action":body.action, "parameters":args}
    tools = {"ezdxf":version("ezdxf"), "engine":report["engine"]}
    edit = {"number":number,"intent":intent,"feedback":{"kind":"entity","report":report},
            "basis":rec["filename"],"source":ctx["source"],"inputs":[edits._ref(rec)],
            "fingerprint":ctx["fingerprint"],"before_sha256":rec["sha256"],"after_sha256":digest,
            "object_id":rec["object_id"],"object_revision_id":revision,"tools":tools,"readback":{},
            "checks":report["checks"], "revision_format":primary}
    receipt = json.dumps(edit, ensure_ascii=False, indent=2, allow_nan=False).encode()
    files = {"dxf":(dxf, "image/vnd.dxf"), "json":(receipt, "application/json")}
    if dwg:
        files["dwg"] = (dwg, "image/vnd.dwg")
    meta = dict(project_id=body.project_id,object_id=rec["object_id"],object_revision_id=revision,
                number=number,spec={"kind":"entity","title":rec["title"][:30]+" · 图元修订"},
                drawing_kind=kind, engine="cad_entity", model=None, checks=report["checks"],tools=tools,
                sha256=digest, primary=primary, exchange_sha256=report["dxf_sha256"] if dwg else None,
                package_sha256=None,reference_sha256=None,report_sha256=sha256(receipt).hexdigest(), edit=edit)
    drafts._cache(request, actor, token, (meta,files))
    return dict(**meta, preview_id=token, files=list(files))
