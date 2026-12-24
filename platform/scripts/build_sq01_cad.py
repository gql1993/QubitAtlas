"""Build the local SQ-01 A01 proposal from the checked engineering brief. No DB writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path

if __package__:
    from . import sq01_geometry as geo
else:
    import sq01_geometry as geo

PDF_SHA = "d1818b4196734b103b45bf4283cb6efce94f7930ffb585a244346720576f52b0"
BRIEF_SHAS = {"83806281ff976973a1fb4ffcbb083c99e44111bd0a6ef79eb868414346d858ec",
              "cbc2053a613eb9a0863fa0caec2b968fc74d9ea03f02774b20ce1c1f506edb7e"}
PREFIX = "SQ01-A01"
BRIEF = "超导量子工程设计与仿真平台-指标要求.md"
ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def prepare(source, params=None):
    book, brief = source / "原理图6.pdf", source / BRIEF
    digest = sha(brief)
    if sha(book) != PDF_SHA or digest not in BRIEF_SHAS:
        raise ValueError("资料摘要变化。请人工核对原理图页码、尺寸依据并修订补绘版本。")
    model = geo.geometry(params)
    model.update({
        "release": "DRAFT / NOT FOR FABRICATION", "drawing_id": "SQ01-A01",
        "sources": {
            "pdf": {"filename": book.name, "sha256": PDF_SHA,
                    "pages": {"1": "低温 I–V，未指定样品和支路", "2": "室温四线测量，J1/J2 并联",
                              "3": "读出线贯通，Ct 旁耦合", "4": "XY 经 Cxy 驱动，Z 仅作预留",
                              "10": "非谐性原理", "11": "Ct、Lr 并联 Cr、Crq、双结与 CJ"}},
            "targets": {"filename": BRIEF, "sha256": digest, "section": "§6 表格，来源待工程确认"},
        },
        "target_ranges": {"REQ-SQ01-CHIP-W": [12.4, 12.6, "mm"], "REQ-SQ01-CHIP-T": [405, 455, "µm"]},
        "limitations": [
            "X 取指标表名义值 12.5 mm。厚度目标 430 ± 25 µm 仅登记，不表示工艺叠层。",
            "Y、高宽比、岛形、线宽、间隙、端点、参考地、蛇形线及坐标均为补绘假设。",
            "JJ-A/B 为放大定位符，和 J1/J2 的对应待确认。未绘制结掩膜、地平面、跨桥和封装。",
            "逻辑层 900–909 与文字层 998/999 仅供设计讨论，未分配工艺层。无电磁调谐或制造验证。",
        ],
        "cad_units": {"PLAN.dxf": "mm", "CONCEPT.gds": "µm", "REVIEW.dxf": "纸面 mm"},
        "tools": {n: version(n) for n in ("gdstk", "klayout", "ezdxf", "reportlab")},
    })
    return model


def build(source, dest, params=None, *, font_dir=None, dwg=False):
    if not __debug__:
        raise RuntimeError("请关闭 Python 优化模式以执行完整几何检查")
    if __package__:
        from .sq01_sheets import make_sheets
    else:
        from sq01_sheets import make_sheets
    if dest.resolve() == source.resolve():
        raise ValueError("请选择独立的输出目录")
    model = prepare(source, params)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        out = Path(tmp)
        gds, dxf = out / f"{PREFIX}-CONCEPT.gds", out / f"{PREFIX}-PLAN.dxf"
        geo.export_gds(model, gds)
        geo.export_dxf(model, dxf)
        model["geometry_checks"] = geo.verify(model, gds, dxf)
        modules = ["sq01_geometry.py", "sq01_sheets.py", "build_sq01_cad.py"]
        if dwg:
            if __package__:
                from .sq01_dwg import export_dwg
            else:
                from sq01_dwg import export_dwg
            model["dwg_checks"] = export_dwg(model, out / f"{PREFIX}-PLAN.dwg")
            model["tools"]["ezdwg"] = version("ezdwg")
            model["cad_units"]["PLAN.dwg"] = "mm"
            modules.append("sq01_dwg.py")
        make_sheets(model, out / f"{PREFIX}-REVIEW.pdf", out / f"{PREFIX}-REVIEW.dxf", font_dir)
        write_json(out / "parameters.json", model["parameters_um"])
        write_json(out / f"{PREFIX}.json", model)
        for fn in modules + ["SQ01-CAD.md"]:
            shutil.copyfile(Path(__file__).with_name(fn), out / fn)
        write_json(out / "SHA256.json", {f.name: sha(f) for f in sorted(out.iterdir())})
        with zipfile.ZipFile(out / f"{PREFIX}-CAD.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.iterdir()):
                if f.suffix != ".zip":
                    z.write(f, f.name)
        write_json(out / "checksums.json", {f.name: sha(f) for f in sorted(out.iterdir())})
        dest.mkdir(exist_ok=True)
        # Publish checksums last, so concurrent readers either see a matching set or hide the affected files.
        for f in sorted(out.iterdir(), key=lambda f: f.name == "checksums.json"):
            os.replace(f, dest / f.name)
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=ROOT.parent)
    parser.add_argument("--out", type=Path, default=ROOT/"data"/"reference"/"SQ01-CAD-A01")
    parser.add_argument("--params", type=Path)
    parser.add_argument("--font-dir", type=Path)
    parser.add_argument("--dwg", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.params.read_bytes()) if args.params else None
    if config and config != geo.DEFAULTS and args.out.resolve() == (ROOT/"data"/"reference"/"SQ01-CAD-A01").resolve():
        parser.error("参数变体请用 --out 指定独立草稿目录，以免覆盖 A01")
    result = build(args.source_dir, args.out, config, font_dir=args.font_dir, dwg=args.dwg)
    print(args.out)
    print(result["geometry_checks"])
