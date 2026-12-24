"""Optional native AC1015 review copy. PLAN.dxf retains the editable block hierarchy."""

from __future__ import annotations

from collections import Counter
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

# ACI approximations for AutoCAD 2000. Keep the same names as the layered DXF.
_COLORS = dict(die=9, read=141, xy=191, z=31, r1=121, q1=151,
               squid=231, jja=51, jjb=211, gnd=8)
_ALERT = "DRAFT NOT FOR FABRICATION"


def _draw(model):
    import ezdwg

    if model["unit"] != "µm" or model["status"] != "concept":
        raise ValueError("DWG 补绘仅接受以 µm 表示的概念图")
    drawing = ezdwg.new("AC1015")
    drawing.header.update(insunits=4, lunits=2, luprec=6)
    drawing.layers.update(NOTE_ALERT={"color_index": 1}, NOTE_DRAFT={"color_index": 7})
    space = drawing.modelspace()

    def note(text, x, y, height=0.16, layer="NOTE_DRAFT"):
        # Some previewers discard TEXT justification. Use a baseline origin
        # and leave clearance for SHX font substitution in legacy viewers.
        advance = sum(.48 if c in " ./I1" else .87 for c in text) * height
        space.add_text(text, (x - advance / 2, y - height / 2), height=height, layer=layer)

    width, height = (v / 1000 for v in model["bbox"][1])
    cx = width / 2
    note(f"SQ-01   /   {model['revision']}   /   " + _ALERT, cx, height + .68, .265, "NOTE_ALERT")
    note(f"1:1  mm     X {width:.3f} TARGET    Y {height:.3f} PROPOSED", cx, height - .48, .18)
    note("LOGICAL LAYERS ONLY   /   PORTS, TRACES AND JJ MARKS ARE PROPOSED", cx, -.50)
    note("FLAT REVIEW COPY   /   SEE PLAN.DXF FOR BLOCKS AND DIMENSIONS", cx, -.92)
    for g in model["groups"]:
        layer, key = g["cad_layer"], g["key"]
        drawing.layers[layer] = {"color_index": _COLORS[key]}
        for polygon in g["polygons"]:
            pts = [(x / 1000, y / 1000) for x, y in polygon]
            space.add_lwpolyline(pts, layer=layer, closed=True)
        if key in ("jja", "jjb"):
            (x1, y1), (x2, y2) = g["bbox"]
            dest = cx + (-1.22 if key == "jja" else 1.22)
            space.add_line(((x1+x2)/2000, (y1+y2)/2000), (dest, 2.16), layer="NOTE_DRAFT")
            note(g["short"], dest, 2.025, .125)
        elif key != "die":
            note(g["short"], g["label"][0] / 1000, g["label"][1] / 1000)
    for port in model["ports"]:
        x, y = (v / 1000 for v in port["xy"])
        note(port["name"], x + (.19 if x < cx else -.19), y + .64, .15)
    return drawing


def verify_dwg(model, path: Path) -> dict:
    """Re-open the file and compare every closed polyline on the source nanometre grid."""
    import ezdwg

    doc = ezdwg.read(str(path))
    if doc.version != "AC1015" or doc.insunits != 4:
        raise ValueError("DWG 版本或毫米单位不符")
    edit = doc.edit(strict=True)
    space = edit.modelspace()
    wanted = Counter((g["cad_layer"], tuple((round(x*1000), round(y*1000)) for x, y in poly))
                     for g in model["groups"] for poly in g["polygons"])
    found = Counter()
    for entity in space.query("LWPOLYLINE"):
        e = entity.dxf
        if not e["closed"] or e["invisible"] or any(e["bulges"]) or e["elevation"]:
            raise ValueError("DWG 轮廓未闭合、被隐藏、带弧或非平面")
        points = tuple((round(x*1e6), round(y*1e6)) for x, y in e["points"])
        found[e["layer"], points] += 1
    if not wanted or found != wanted:
        raise ValueError("DWG 图层、轮廓或顶点与源几何不符")
    names = {g["cad_layer"] for g in model["groups"]}
    for layer in names | {"NOTE_ALERT", "NOTE_DRAFT"}:
        props = edit.layers[layer]
        if props["off"] or props["frozen"] or not props["plot"]:
            raise ValueError("DWG 图层显示或打印状态异常")
    texts = [e.dxf for e in space.query("TEXT") if not e.dxf["invisible"]]
    if not any(_ALERT in t["text"] and t["layer"] == "NOTE_ALERT" and t["height"] >= .25 for t in texts):
        raise ValueError("DWG 缺少醒目的草案标记")
    if not {p["name"] for p in model["ports"]}.issubset({t["text"] for t in texts}):
        raise ValueError("DWG 端口标签缺失")
    return {"writer": "ezdwg", "writer_version": version("ezdwg"), "version": doc.version,
            "unit": "mm", "insunits": doc.insunits, "layers": len(names),
            "closed_polygons": sum(found.values()), "vertices": sum(len(poly)*n for (_, poly), n in found.items()),
            "grid_nm": 1, "flat_modelspace": True, "draft_mark": _ALERT,
            "readback_matches": True, "autocad_verified": False}


def export_dwg(model, path: Path) -> dict:
    """Publish the file only after a strict native write and successful read-back."""
    path = Path(path)
    if path.suffix.lower() != ".dwg":
        raise ValueError("输出文件扩展名应为 .dwg")
    drawing = _draw(model)
    with TemporaryDirectory(dir=path.parent) as work:
        staging = Path(work) / "draft.dwg"
        write = drawing.save(str(staging), strict=True)
        if write.skipped_entities or write.diagnostics:
            raise ValueError("DWG 写出有跳项或诊断信息")
        check = verify_dwg(model, staging)
        staging.replace(path)
    return {**check, "written_entities": write.written_entities, "skipped_entities": 0}
