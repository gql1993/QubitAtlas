"""Read-only SQ-01 review routes. Included by the authenticated device router."""
from __future__ import annotations

from hashlib import sha256
from threading import BoundedSemaphore
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, StrictFloat

from . import field_accuracy, field_study, readout_review, study_release
from .auth import get_actor

router = APIRouter()
_box_capacity = BoundedSemaphore(1)


class BoxInput(field_study.Data):
    field: field_study.FieldRequest
    thickness_um: StrictFloat = Field(ge=.001, le=10)
    wall: Literal["insulated","grounded"]


@router.post("/box-field")
def box(payload: BoxInput, request: Request, response: Response, actor=Depends(get_actor)):
    from . import box_field, device_solver, field_geometry, field_energy
    response.headers["Cache-Control"] = "no-store"
    if not _box_capacity.acquire(blocking=False):
        raise HTTPException(409, "已有盒体对照在计算，请稍后再试")
    try:
        field = payload.field
        settings = field.model_dump(mode="json")
        with request.app.state.sessions() as db:
            study_release.access(db, actor)
            shape = field_geometry.resolve(db,request.app.state.storage,field.project_id,settings["geometry"])
        labels = field_geometry.rasterize(shape,field.grid)
        warnings = list(shape.get("warnings",[]))
        warnings.append("厚度与侧壁为试算假设。静电计算不包含封装全波模、损耗及微波端口。")
        if payload.thickness_um < shape["side_um"]/field.grid:
            warnings.append("金属厚度小于平面网格间距，边缘效应尚未分辨，勿据此定型。")
        rows=[]
        for wall, thickness in (("periodic",0.),(payload.wall,0.),(payload.wall,payload.thickness_um)):
            entry=box_field.solve(labels,shape["side_um"],settings["medium"],thickness,2,wall)
            entry["energy"]=field_energy.predict(entry["matrix_ff"],settings["circuit"])
            warnings.extend(entry["energy"]["warnings"])
            rows.append(entry)
        doc={"version":box_field.VERSION,"request":payload.model_dump(mode="json"),
             "geometry":shape,"mask_sha256":sha256(labels.tobytes()).hexdigest(),
             "rows":rows,"warnings":list(dict.fromkeys(warnings))}
        return {**doc,"sha256":device_solver.digest(doc)}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    finally:
        _box_capacity.release()


@router.get("/readout")
def defaults(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"budget": field_accuracy.Budget().model_dump(),
            "readout": readout_review.Readout(project_id="PRJ-SQ01").model_dump()}


@router.post("/field-review")
def review(payload: field_accuracy.Review, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        with request.app.state.sessions() as db:
            return field_accuracy.run(db, request.app.state.storage, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/readout")
def readout(payload: readout_review.Readout, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        return readout_review.evaluate(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
