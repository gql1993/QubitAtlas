"""Analysis stays stateless. Only explicit archive operations persist a batch."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import ValidationError

from . import rabi_analysis, rabi_model, rabi_replay as replay, readiness_archive as archive
from .auth import Actor, get_actor, require_roles
from .device_api import Db, _writer
from .rabi_review import RESOURCES, build_review


router = APIRouter(prefix="/v1/rabi", tags=["Rabi"], dependencies=[Depends(get_actor)])


def _calculate(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _download(data: bytes, name: str, kind: str):
    return Response(content=data, media_type=kind, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@lru_cache(maxsize=1)
def _reference():
    # Only the fixed, digest-checked public record can be cached across users.
    return replay.reference()


@router.get("/reference")
def reference():
    return _reference()


@router.get("/model")
def model(drive_mhz: float, detuning_mhz: float, max_ns: float):
    return _calculate(rabi_model.simulate, drive_mhz, detuning_mhz, max_ns)


@router.get("/transmon")
def transmon(ic1_na: float, ic2_na: float, capacitance_ff: float, flux_phi0: float):
    return _calculate(rabi_model.transmon, ic1_na, ic2_na, capacitance_ff, flux_phi0)


@router.get("/protocol.md")
def protocol():
    return _download((RESOURCES / "protocol.md").read_bytes(), "SQ01-CASE-001.md", "text/markdown")


@router.get("/templates/{name}")
def template(name: str):
    if name not in {"scan.csv", "check.csv"}:
        raise HTTPException(status_code=404, detail="模板不存在")
    return _download((RESOURCES / "templates" / name).read_bytes(), name, "text/csv")


def _read(upload: UploadFile):
    content = upload.file.read(rabi_analysis.MAX_BYTES + 1)
    if len(content) > rabi_analysis.MAX_BYTES:
        raise HTTPException(status_code=413, detail="单份计数 CSV 文件不能超过 2 MiB")
    return content


def _counts(
    scan: Annotated[UploadFile, File()],
    check: Annotated[UploadFile | None, File()] = None,
    pulse_ns: Annotated[float | None, Form()] = None,
    scan_sha256: Annotated[str | None, Form()] = None,
):
    a, b = _read(scan), _read(check) if check is not None else None
    result = _calculate(replay.analyze_counts, a, b, pulse_ns, scan_sha256)
    return result, a, b


@router.post("/analyze")
def analyze(response: Response, counts=Depends(_counts)):
    response.headers["Cache-Control"] = "no-store"
    return counts[0]


def _models(
    drive_mhz: float | None = None, detuning_mhz: float | None = None,
    ic1_na: float | None = None, ic2_na: float | None = None,
    capacitance_ff: float | None = None, flux_phi0: float | None = None,
):
    def complete(**params):
        if all(value is None for value in params.values()):
            return None
        if any(value is None for value in params.values()):
            raise HTTPException(status_code=422, detail="请提供完整的一组模型参数")
        return params

    return {
        "model": complete(drive_mhz=drive_mhz, detuning_mhz=detuning_mhz),
        "device": complete(ic1_na=ic1_na, ic2_na=ic2_na, capacitance_ff=capacitance_ff, flux_phi0=flux_phi0),
    }


@router.get("/reference.zip")
def reference_zip(models=Depends(_models)):
    data = _calculate(build_review, _reference(), **models)
    return _download(data, "QubitAtlas-Sah-Q3-Fig4e.zip", "application/zip")


@router.post("/review.zip")
def review_zip(counts=Depends(_counts), models=Depends(_models)):
    result, scan, check = counts
    data = _calculate(build_review, result, scan=scan, check=check, **models)
    return _download(data, "SQ01-CASE-001-review.zip", "application/zip")


Archiver = Annotated[Actor, Depends(require_roles("test_engineer", "admin"))]


def _card(schema, raw):
    try:
        return schema.model_validate_json(raw)
    except ValidationError as exc:
        fields = "、".join(str(err["loc"][0]) for err in exc.errors() if err["loc"])
        raise ValueError(f"归档条件缺失或无效，请核对 {fields or 'JSON'}，时间须带时区") from exc


def _inputs(**uploads):
    result = {}
    for key, file in uploads.items():
        if file is None:
            continue
        limit = 2 if key in ("scan", "check") else 1 if key.endswith("_json") else 32
        data = file.file.read((limit << 20) + 1)
        if not data or len(data) > (limit << 20):
            raise HTTPException(413, f"{key} 请提供非空且不超过 {limit} MiB 的文件")
        name = Path((file.filename or key).replace("\\", "/")).name[:255]
        if key in ("scan","check") and not name.lower().endswith(".csv"):
            raise ValueError("计数文件请使用 .csv 扩展名")
        result[key] = name, data
    return result


@router.get("/archives")
def archives(request: Request, session: Db):
    return archive.inventory(session, request.app.state.storage)


@router.post("/archives", status_code=201)
def archive_scan(request: Request, session: Db, actor: Archiver, metadata: Annotated[str, Form(max_length=8192)],
                 scan: UploadFile, waveform: UploadFile, classifier: UploadFile, calibration: UploadFile,
                 source: UploadFile | None = None, conversion: UploadFile | None = None):
    _writer(session, actor)
    config = _card(archive.Freeze, metadata)
    files = _inputs(scan=scan, waveform=waveform, classifier_json=classifier, calibration=calibration,
                    scan_source=source, scan_conversion_json=conversion)
    return archive.archive(session, request.app.state.storage, actor, config, files)


@router.post("/archives/{mid}/check", status_code=201)
def archive_check(mid: str, request: Request, session: Db, actor: Archiver,
                  metadata: Annotated[str, Form(max_length=8192)], check: UploadFile,
                  source: UploadFile | None = None, conversion: UploadFile | None = None):
    _writer(session, actor)
    config = _card(archive.Check, metadata)
    files = _inputs(check=check, check_source=source, check_conversion_json=conversion)
    return archive.archive(session, request.app.state.storage, actor, config, files, mid)


@router.get("/archives/{mid}/package")
def archive_package(mid: str, request: Request, session: Db):
    card, _, bundle, _ = archive._load(session, request.app.state.storage, mid)
    return _download(bundle, "SQ01-"+card["stage"]+"-"+card["zip_sha256"][:16]+".zip", "application/zip")


@router.get("/archives/{mid}/replay")
def archive_replay(mid: str, request: Request, session: Db):
    card, result, _, scan, check = archive.open_case(session, request.app.state.storage, mid)
    return {"card":card, "result":result, "scan":scan.decode("utf-8"),
            "check":check.decode("utf-8") if check else None}
