"""Build offline qualification ZIPs from the local stdio test run and synthetic STEP exercise."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.cad_replay import BASE, STREAM, TRIAL, replay


ROOT = Path(__file__).resolve().parents[1]
INSTRUCTIONS = """# CAD 交换复核

此包供内部工程复核，包含 SQ-01 补绘样图。禁止制版或流片。没有原件 PDF、DWG 或平台数据库。

1. 平台选型与验收参见 [评估说明](platform/cad-integration.md)。本包仅附离线工具。在线操作、项目介绍和相关链接需完整 QubitAtlas 工程。
2. 在解压目录安装 Python 3.11 后，用 PowerShell 运行下列命令。

    cd platform
    python -m pip install ezdxf==1.4.5 gdstk==0.9.62 klayout==0.30.7
    python -X utf8 -m scripts.cad_replay ..

3. 核对原样另存件时，在解压根目录放入 return.dxf，再从 platform 运行下列命令。另存 160 µm 变体时将目标数值改为 160。

    python -X utf8 -m scripts.cad_replay .. --return-dxf ../return.dxf --target 130

4. 三维试件使用完全虚构的尺寸。见 [STEP 复核方法](STEP/README.md)。
5. SHA256.json 列出本包各文件摘要。MCP-check.json 记录实际本机 MCP 调用。离线复核只需安装图形依赖。
"""


def pack(folder, name, files):
    files = dict(files)
    sums = {k: sha256(v).hexdigest() for k, v in sorted(files.items())}
    files["SHA256.json"] = (json.dumps(sums, indent=2) + "\n").encode()
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / name
        with ZipFile(path, "w", ZIP_DEFLATED) as z:
            for member, data in sorted(files.items()):
                z.writestr(member, data)
        with ZipFile(path) as z:
            if z.testzip() or any(sha256(z.read(k)).hexdigest() != v for k, v in sums.items()):
                raise RuntimeError("压缩包摘要核对失败")
        digest = sha256(path.read_bytes()).hexdigest()
        path.replace(folder / name)
    (folder / (name + ".sha256")).write_text(f"{digest}  {name}\n", encoding="ascii")
    print(digest, name)


def platform_files(*filenames):
    return {"platform/" + name: (ROOT / name).read_bytes() for name in filenames}


def build(folder, source):
    shared = platform_files("scripts/cad_step_probe.py", "requirements-step.txt")
    shared["STEP/README.md"] = (ROOT / "scripts/STEP-probe.md").read_bytes()
    for name in ("plate-5mm.step", "plate-6mm.step", "results.json"):
        shared["STEP/" + name] = (folder / "STEP" / name).read_bytes()
    report = json.loads(shared["STEP/results.json"])
    if (report["mode"] != "local_roundtrip" or not report["passed"]
            or [row["file"] for row in report["results"]] != ["plate-5mm.step", "plate-6mm.step"]
            or any(sha256(shared["STEP/" + row["file"]]).hexdigest() != row["sha256"]
                   for row in report["results"])):
        raise ValueError("STEP 样件与本地回读记录不一致")
    pack(folder, "STEP-probe.zip", shared)

    local = {**shared, **platform_files(
        "cad-integration.md", "scripts/SQ01-CAD.md", "scripts/sq01_geometry.py",
        "scripts/cad_replay.py", "app/v2/cad_exchange.py", "app/v2/inspect.py")}
    for package in ("scripts", "app", "app/v2"):
        local[f"platform/{package}/__init__.py"] = b""
    local["README.md"] = INSTRUCTIONS.encode()
    for name in (BASE, STREAM, "SQ01-A01-CONCEPT.lyp"):
        local[name] = (source / name).read_bytes()
    for name in ("MCP-check.json", TRIAL + ".zip"):
        local[name] = (folder / name).read_bytes()
    with TemporaryDirectory() as tmp:
        for name in (BASE, STREAM, "MCP-check.json", TRIAL + ".zip"):
            (Path(tmp) / name).write_bytes(local[name])
        print(replay(Path(tmp)))
    pack(folder, "SQ01-CAD-interoperability.zip", local)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT.parent / "output" / "CAD-interoperability")
    parser.add_argument("--source", type=Path, default=ROOT / "data" / "reference" / "SQ01-CAD-A01")
    args = parser.parse_args()
    build(args.folder, args.source)
