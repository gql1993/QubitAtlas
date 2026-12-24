"""Run the installed CAD application on an A01 preview. No user macros or paths."""
from __future__ import annotations

import base64
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, HTTPException, Request, Response

from .drawing_drafts import Save, User, _read_preview

router = APIRouter(prefix="/v1/drawing-drafts", tags=["Drawing drafts"])
_slot = BoundedSemaphore(1)


def _program():
    paths = (("C:/Program Files/KLayout/klayout_app.exe", "C:/Program Files (x86)/KLayout/klayout_app.exe")
             if os.name == "nt" else ("/usr/bin/klayout", "/usr/local/bin/klayout",
                                      "/Applications/klayout.app/Contents/MacOS/klayout"))
    for name in paths:
        path = Path(name)
        if path.is_file() and path.resolve() == path and os.access(path, os.X_OK):
            return path
    return None


def available():
    return _program() is not None


# Run only this fixed program with startup macros disabled. The GDS comes from
# cad_trials, never from an uploaded drawing or an untrusted archive.
_MACRO = """
from pathlib import Path
import pya

source = pya.Layout()
source.read("input.gds")
source.write("draft.oas")
view = pya.LayoutView()
view.load_layout("draft.oas", True)
view.max_hier()
for line in view.each_layer():
    line.frame_color = line.fill_color = {
        904: 0xF8B547, 905: 0x3DD7C6, 999: 0xDDEBFF
    }.get(line.source_layer, 0x7897BB)
    line.dither_pattern = 0
view.set_config("background-color", "#10263B")
view.set_config("grid-visible", "false")
view.set_config("text-visible", "false")
view.save_image_with_options("view.png", 1400, 1400, 1, 3, 0,
                            pya.DBox(-430, -430, 12930, 12930), False)
Path("version.txt").write_text(pya.Application.instance().version(), encoding="utf8")
"""


def _convert(exe, raw):
    with TemporaryDirectory(prefix="qa-klayout-") as directory:
        root = Path(directory)
        (root / "draw.py").write_text(_MACRO, encoding="utf-8")
        (root / "input.gds").write_bytes(raw)
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "LANG", "LC_ALL") if k in os.environ}
        env.update({k: directory for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP",
                                         "KLAYOUT_HOME", "KLAYOUT_PATH", "TEMP", "TMPDIR", "XDG_CONFIG_HOME")})
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([str(exe), "-b", "-nc", "-rx", "-r", "draw.py"],
                       timeout=30, check=True, cwd=root, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def read(name, limit):
            path = root / name
            if path.resolve(strict=True) != path or not 0 < path.stat().st_size <= limit:
                raise ValueError("unexpected CAD output")
            return path.read_bytes()

        return read("draft.oas", 262144), read("view.png", 2097152), read("version.txt", 150).decode()


def _compare(source, result):
    from klayout import db

    def layers(content):
        layout = db.Layout()
        layout.read_bytes(content)
        if len(layout.top_cells()) != 1 or abs(layout.dbu - 0.001) > 1e-12:
            raise ValueError("unexpected hierarchy or units")
        top = layout.top_cell()
        regions = {(tag.layer, tag.datatype): db.Region(top.begin_shapes_rec(layout.find_layer(tag))).merged()
                   for tag in layout.layer_infos()}
        return top.name, regions

    top, before = layers(source)
    other, after = layers(result)
    if (top != other or before.keys() != after.keys() or not {(904, 0), (905, 0)} <= before.keys()
            or any(not (v ^ after[k]).is_empty() for k, v in before.items())):
        raise ValueError("unexpected changes after CAD export")
    return sum(not region.is_empty() for region in before.values())


def _build(exe, meta, bundle):
    if sha256(bundle).hexdigest() != meta["package_sha256"]:
        raise ValueError("package digest mismatch")
    with ZipFile(BytesIO(bundle)) as z:
        report = json.loads(z.read("report.json"))
        name = report["trial"] + ".gds"
        source = z.read(name)
        if sha256(source).hexdigest() != report["sha256"][name]:
            raise ValueError("layout digest mismatch")
    oasis, image, version = _convert(exe, source)
    if not (oasis.startswith(b"%SEMI-OASIS") and image.startswith(b"\x89PNG\r\n\x1a\n")):
        raise ValueError("unexpected CAD formats")
    count = _compare(source, oasis)
    return {"version": version, "layers": count, "gds_sha256": report["sha256"][name],
            "sha256": sha256(oasis).hexdigest(), "oas": base64.b64encode(oasis).decode(),
            "image": "data:image/png;base64," + base64.b64encode(image).decode()}


@router.post("/klayout")
def convert(body: Save, request: Request, response: Response, actor: User):
    response.headers["Cache-Control"] = "no-store"
    meta, files = _read_preview(request, actor, body.preview_id)
    if (meta["project_id"], meta["object_id"]) != (body.project_id, body.object_id):
        raise HTTPException(409, "草图与所属对象不一致")
    if meta["spec"]["kind"] != "layout" or "zip" not in files:
        raise HTTPException(422, "仅可对 A01 版图调用 KLayout")
    exe = _program()
    if not exe:
        raise HTTPException(503, "未找到已安装的 KLayout 应用，仍可下载 GDS 图包")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "KLayout 正在核图，请稍后重试")
    try:
        return _build(exe, meta, files["zip"][0])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, RuntimeError, BadZipFile) as exc:
        raise HTTPException(409, "KLayout 转绘或轮廓核对失败，已保留原始草图") from exc
    finally:
        _slot.release()
