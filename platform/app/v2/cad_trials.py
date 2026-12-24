"""Local A01 CAD qualification. No publishing, external processes or writes to the design DB."""

from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
from importlib.metadata import version
import io
import json
from pathlib import Path
import tempfile
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import Field, StrictInt
from typing import Literal

from .auth import Actor, get_actor, require_roles
from .cad_exchange import MAX_DXF_BYTES, compare_dxf
from .device_api import ProjectInput
from .device_concept import read_download, TOP

router = APIRouter(prefix="/v1/device/cad", tags=["CAD exchange"], dependencies=[Depends(get_actor)])
Project = Literal["PRJ-SQ01"]
_LOCK = Lock()
SCOPE = "仅核对 A01 平面补绘稿。结果不代表工艺核验、性能预测或版图签发。"


class Trial(ProjectInput):
    gap_um: StrictInt = Field(ge=50, le=250)


def _sha(raw):
    return sha256(raw).hexdigest()


def _input(store, key):
    try:
        return read_download(store, key)[2]
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "A01 文件未部署或校验失败，请检查本地补绘包") from exc


def _baseline(store):
    from scripts import sq01_geometry as geo

    manifest = _input(store, "manifest")
    try:
        saved = json.loads(manifest)
        current = geo.geometry()
        if (saved["status"] != "concept" or saved["topcell"] != TOP
                or any(saved.get(k) != v for k, v in current.items())):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "A01 的版本、几何或参数与当前生成器不一致") from exc
    return saved, _sha(manifest)


def _tools():
    return {name: version(name) for name in ("klayout", "ezdxf", "gdstk")}


def _comparison(source, returned):
    return {**compare_dxf(source, returned), "reference_sha256": _sha(source),
            "returned_sha256": _sha(returned), "tools": _tools(), "scope": SCOPE}


@router.get("/info")
def info(request: Request, project_id: Project):
    model, digest = _baseline(request.app.state.storage)
    return {
        "project_id": project_id, "revision": model["revision"], "status": model["status"],
        "manifest_sha256": digest, "tools": _tools(), "unit": model["unit"],
        "objects": sorted({g["object_id"] for g in model["groups"]}),
        "layers": [g["cad_layer"] for g in model["groups"]],
        "ports": [p["name"] for p in model["ports"]],
        "reference_pages": sorted(int(p) for p in model["sources"]["pdf"]["pages"]),
        "gap_um": model["parameters_um"]["r1_q1_gap_um"], "gap_range_um": [50, 250], "scope": SCOPE,
    }


def _verified_design(reference, gds, base, directory):
    from scripts import sq01_geometry as geo
    if not __debug__:
        raise HTTPException(409, "请在正常 Python 模式下开启全部几何核验")
    path, layout = directory / "original.dxf", directory / "original.gds"
    path.write_bytes(reference)
    layout.write_bytes(gds)
    try:
        return geo.verify(base, layout, path)
    except Exception as exc:
        raise HTTPException(409, "A01 的 DXF、GDS 与清单不能相互验证") from exc


@router.get("/check")
def check(request: Request, project_id: Project):
    """Read and reserialize the actual on-disk DXF before comparing model space."""
    import ezdxf
    store = request.app.state.storage
    with _LOCK, tempfile.TemporaryDirectory() as tmp:
        model, digest = _baseline(store)
        source = _input(store, "dxf")
        checks = _verified_design(source, _input(store, "gds"), model, Path(tmp))
        doc = ezdxf.read(io.StringIO(source.decode("utf-8-sig")))
        stream = io.StringIO()
        doc.write(stream)
        result = _comparison(source, stream.getvalue().encode("utf-8"))
    return {**result, "mode": "ezdxf_roundtrip", "manifest_sha256": digest, "checks": checks}


@router.post("/compare")
def compare(request: Request, project_id: Project, file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".dxf"):
        raise HTTPException(422, "请选择另存的 DXF 平面图")
    raw = file.file.read(MAX_DXF_BYTES+1)
    if len(raw) > MAX_DXF_BYTES:
        raise HTTPException(413, "DXF 大小不能超过 2 MiB")
    if not raw:
        raise HTTPException(422, "回传图为空")
    with _LOCK:
        return {**_comparison(_input(request.app.state.storage, "dxf"), raw), "mode": "returned_dxf"}


def _trial_bundle(store, gap_um):
    """Produce a disposable sibling of A01 and verify it against its own GDS and the parent."""
    from scripts import sq01_geometry as geo
    from klayout import db
    import ezdxf

    base, digest = _baseline(store)
    initial = base["parameters_um"]["r1_q1_gap_um"]
    if initial == gap_um:
        raise HTTPException(422, "试改间隙需要与基线不同")
    source, gds = _input(store, "dxf"), _input(store, "gds")
    stem = f"SQ01-A01-TRIAL-GAP-{gap_um}um"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _verified_design(source, gds, base, root)
        model = geo.geometry({"r1_q1_gap_um": gap_um})
        dxf, layout = root/(stem+".dxf"), root/(stem+".gds")
        geo.export_gds(model, layout)
        geo.export_dxf(model, dxf)
        # Keep cell names stable across both designs for structural comparison.
        cad = ezdxf.readfile(dxf)
        for marker in cad.modelspace().query('TEXT[layer=="NOTE_ALERT"]'):
            marker.dxf.text = f"A01 TRIAL / R1-Q1 GAP {gap_um} um / NOT FOR FABRICATION"
        cad.saveas(dxf)
        stream = db.Layout()
        stream.read_bytes(layout.read_bytes())
        top = stream.top_cell()
        alert = stream.find_layer(999, 0)
        top.shapes(alert).clear()
        top.shapes(alert).insert(db.Text(f"A01 TRIAL / GAP {gap_um} um / NOT FOR FABRICATION", 1200000, 11300000))
        options = db.SaveLayoutOptions()
        options.format = "GDS2"
        layout.write_bytes(stream.write_bytes(options))
        checks = geo.verify(model, layout, dxf)
        # Measure the returned geometry independently of the value in the request.
        reloaded = db.Layout()
        reloaded.read_bytes(layout.read_bytes())
        def region(number):
            return db.Region(reloaded.top_cell().begin_shapes_rec(reloaded.find_layer(number, 0))).merged()
        r1, q1 = region(904), region(905)
        nm = gap_um*1000
        if not r1.separation_check(q1, nm).is_empty() or r1.separation_check(q1, nm+1).is_empty():
            raise ValueError("R1 与 Q1 的实际轮廓间距和指定值不符")
        result = _comparison(source, dxf.read_bytes())
        changes = [v for v in result["layers"] if not v["match"]]
        if (result["status"] != "changed" or [r["layer"] for r in changes] != ["D904_R1"]
                or not all(result[k] for k in ("ports_preserved", "dimensions_preserved", "blocks_preserved"))):
            raise ValueError("试改涉及预期外的图层、块、标注或端口")
        payload = {p.name: p.read_bytes() for p in (layout, layout.with_suffix(".lyp"), dxf)}
        report = {
            "trial": stem, "scope": SCOPE, "project_id": "PRJ-SQ01", "revision": "A01",
            "manifest_sha256": digest, "reference_sha256": _sha(source), "reference_gds_sha256": _sha(gds),
            "base_um": initial, "gap_um": gap_um, "parameter": "r1_q1_gap_um",
            "changed_layers": [row["layer"] for row in changes], "layer_differences": changes,
            "objects": ["OBJ-R1", "OBJ-Q1"], "checks": checks, "tools": _tools(),
            "ports_preserved": True, "dimensions_preserved": True, "blocks_preserved": True,
            "gap_checked_nm": nm, "sha256": {name: _sha(raw) for name, raw in payload.items()},
            "note": "DXF 和 GDS 的警示文字已标明试改。几何变化只在 R1。未改写 A01 或计算新耦合强度。",
        }
        payload["report.json"] = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
        buf = io.BytesIO()
        with ZipFile(buf, "w", ZIP_DEFLATED) as z:
            for name, raw in payload.items():
                z.writestr(name, raw)
    archive = buf.getvalue()
    return {**report, "filename": stem+".zip", "trial_id": _sha(archive)}, archive


@router.post("/trial")
def trial(request: Request, body: Trial, actor: Actor = Depends(require_roles(
        "admin", "architect", "chip_designer", "sim_engineer"))):
    with _LOCK:
        try:
            report, raw = _trial_bundle(request.app.state.storage, body.gap_um)
        except (AssertionError, ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(409, "试改图未通过跨格式核对，未生成下载包") from exc
        cache = request.app.state.cad_trials
        cache[(actor.principal_id, report["trial_id"])] = (report["filename"], raw)
        while len(cache) > 32:
            cache.popitem(last=False)
    return report


@router.get("/trial/{trial_id}")
def download(trial_id: str, request: Request, project_id: Project, actor: Actor = Depends(get_actor)):
    with _LOCK:
        result = request.app.state.cad_trials.get((actor.principal_id, trial_id))
    if not result:
        raise HTTPException(404, "试改包不存在或已过期，请重新试改")
    filename, raw = result
    return Response(content=raw, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
    })


def register_cad_trials(app):
    app.state.cad_trials = OrderedDict()
    app.include_router(router)
