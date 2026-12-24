"""Prepare read-only SQ-01 drawing evidence outside the API process.

Run from platform/ with ezdwg==0.24.0 installed. No DWG path is accepted.
Only the nine reviewed file digests are decoded. The artifact store, database
and candidate status are left untouched. PNG output additionally requires the
Windows Microsoft YaHei, FangSong, SimHei and Times New Roman fonts.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from importlib.metadata import PackageNotFoundError, version
import io
import json
import os
from pathlib import Path
import sys
import tempfile

PLATFORM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLATFORM))

from app.v2.drawing_sheets import DIGESTS  # noqa: E402

EZDWG_VERSION = "0.24.0"
# Scope is intentionally explicit. Adding an arbitrary artifact to the catalogue
# must not make it eligible for native CAD decoding.
BLOCKS = ("SQ01-JJ-ROOM-BLOCK", "SQ01-JJ-CRYO-BLOCK", "SQ01-RES-FQ-BLOCK")
DWG_NUMBERS = BLOCKS + (
    "SQ01-JJ-ROOM-SCH", "SQ01-JJ-CRYO-SCH", "SQ01-RES-FQ-SCH",
    "SQ01-MEAS-SCHEMATIC", "SQ01-RB-BLOCK", "SQ01-T2ECHO-BLOCK",
)


def _render_block(ezdwg, source: Path, counts: Counter) -> bytes:
    """Render the three reviewed 2D block drawings, never activate embedded objects."""
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, config
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.fonts import fonts
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    for family, filename in (
        ("Microsoft YaHei", "msyhl.ttc"), ("SimHei", "simhei.ttf"),
        ("FangSong", "simfang.ttf"), ("Times New Roman", "times.ttf"),
    ):
        resolved = fonts.font_manager.find_font_name(fonts.FontFace(family=family))
        permitted = {"msyh.ttc", "msyhl.ttc"} if family == "Microsoft YaHei" else {filename}
        if not resolved or Path(resolved).name.lower() not in permitted:
            raise ValueError(f"缺少已核对的预览字体 {family}")
    intermediate = source.with_suffix(".dxf")
    conversion = ezdwg.to_dxf(str(source), str(intermediate), dxf_version="R2010")
    doc = ezdxf.readfile(intermediate)
    model = doc.modelspace()
    if conversion.skipped_by_type or Counter(e.dxftype() for e in model) != counts:
        raise ValueError("DXF 中间转换未保留全部模型空间实体")
    # SimSun produces artifacts in the title block on this rendering backend.
    # Substitute glyphs in the transient model only, not in the extracted texts.
    doc.styles.get("T").set_extended_font_data("Microsoft YaHei")
    for entity in model.query("MTEXT"):
        entity.text = entity.text.replace(r"\f宋体|", r"\fMicrosoft YaHei|").replace(
            r"\fMS PGothic|", r"\fMicrosoft YaHei|"
        )
    fig = Figure(figsize=(8.27, 11.70), dpi=200)
    canvas = FigureCanvasAgg(fig)
    axes = fig.add_axes([0, 0, 1, 1])
    backend = MatplotlibBackend(axes, adjust_figure=False)
    Frontend(
        RenderContext(doc), backend,
        config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE),
    ).draw_layout(model, finalize=True)
    axes.set_axis_off()
    axes.margins(0.01)
    output = io.BytesIO()
    canvas.print_png(output)
    fig.clear()
    return output.getvalue()


def _inspect(ezdwg, source: Path, number: str, digest: str):
    doc = ezdwg.read(str(source))
    counts = Counter()
    texts = []
    for entity in doc.modelspace().iter_entities():
        counts[entity.dxftype] += 1
        if entity.dxftype in {"TEXT", "MTEXT"}:
            texts.append({"handle": f"{entity.handle:X}", "text": entity.dxf["text"]})
    if not texts:
        raise ValueError("未检测到模型空间文字")
    warnings = ["仅提取模型空间文字。上下标、公式和排版需对照 CAD 原件核实。"]
    png = None
    if counts["OLE2FRAME"]:
        warnings.append(f"检测到 {counts['OLE2FRAME']} 个嵌入对象，未激活或渲染，省略图像预览。")
    elif doc.version == "AC1014":
        warnings.append("旧版 DWG 转换时存在图块错位，省略图像预览。可对照原理图集第 4 页。")
    elif number in BLOCKS and doc.version == "AC1032" and set(counts) <= {"LINE", "LWPOLYLINE", "MTEXT"}:
        try:
            png = _render_block(ezdwg, source, counts)
            warnings.append("预览以微软雅黑替换部分字体，文字位置和字形以 CAD 原件为准。")
        except Exception as exc:
            warnings.append(f"未生成图像预览，{exc}")
    else:
        warnings.append("未核对该实体组合的图像转换，省略预览。")
    return {
        "sha256": digest,
        "source_version": doc.version,
        "tool": f"ezdwg {EZDWG_VERSION}",
        "texts": texts,
        "warnings": warnings,
        "png_sha256": hashlib.sha256(png).hexdigest() if png else None,
    }, png


def _prepare_one(data_dir: Path, number: str, ezdwg):
    if number not in DWG_NUMBERS:
        raise ValueError("图纸不在 DWG 白名单内")
    digest = DIGESTS[number]
    original = data_dir / "artifacts" / digest[:2] / digest
    data = original.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("原件摘要不符，已停止解析")
    previews = data_dir / "previews"
    previews.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=previews) as directory:
        # Decode the verified bytes, never reopen the artifact after hashing.
        source = Path(directory) / "source.dwg"
        source.write_bytes(data)
        evidence, png = _inspect(ezdwg, source, number, digest)
        index = source.with_suffix(".json")
        index.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if png:
            rendered = source.with_suffix(".png")
            rendered.write_bytes(png)
            rendered.replace(previews / f"{digest}.dwg.png")
        index.replace(previews / f"{digest}.dwg.json")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.getenv("PLATFORM_V2_DATA_DIR", PLATFORM / "data"))
    args = parser.parse_args()
    try:
        if version("ezdwg") != EZDWG_VERSION:
            parser.error(f"请安装 ezdwg=={EZDWG_VERSION}")
        import ezdwg
    except (ImportError, PackageNotFoundError):
        parser.error(f"缺少可选依赖，请安装 ezdwg=={EZDWG_VERSION}")

    errors = 0
    for number in DWG_NUMBERS:
        try:
            evidence = _prepare_one(args.data_dir, number, ezdwg)
        except Exception as exc:
            print(f"{number}  跳过  {exc}", file=sys.stderr)
            errors += 1
            continue
        display = "PNG" if evidence["png_sha256"] else evidence["warnings"][-1]
        print(f"{number}  {len(evidence['texts'])} 条文字  {display}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
