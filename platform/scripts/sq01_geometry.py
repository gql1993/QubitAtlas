"""Logical SQ-01 concept geometry in µm. No foundry layers or electrical extraction."""

from __future__ import annotations

from datetime import datetime
from itertools import combinations
from pathlib import Path
import tempfile
from xml.etree import ElementTree as ET

import ezdxf
import gdstk
from ezdxf.enums import TextEntityAlignment
from klayout import db

REV = "A01"
TOP = "SQ01_DRAFT_A01_NOT_MASK"
STATUS = "概念补绘 · 待复核 · 禁止制版"
# Drawing dimensions. Only the X nominal is taken from a project target.
DEFAULTS = {
    "die_height_um": 12500, "read_width_um": 88, "xy_width_um": 76, "z_width_um": 76,
    "r1_width_um": 84, "read_r1_gap_um": 156, "r1_q1_gap_um": 130, "xy_q1_gap_um": 120,
    "z_loop_offset_um": 230, "loop_half_span_um": 370, "loop_rail_um": 64,
    "junction_symbol_um": 140,
}
# Display hues for CAD and the web preview, then dark inks for white paper.
ROLES = [
    ("die", "CHIP", "外形参考线", "DIE", "90A7C0", "57708A", [3, 4]),
    ("read", "CHIP", "贯通读出线", "READ", "56C9FA", "086CA2", [3, 4, 11]),
    ("xy", "CHIP", "横向驱动", "XY", "C59BFF", "7348B1", [4]),
    ("z", "CHIP", "磁通线预留", "Z", "FFBD65", "AA5C09", [4]),
    ("r1", "R1", "读出谐振腔", "R1", "48DBBE", "007D71", [3, 4, 11]),
    ("q1", "Q1", "量子岛", "Q1", "8CA9FF", "355DAB", [4, 10, 11]),
    ("squid", "SQUID", "双结回路", "SQUID", "FF829D", "BA3657", [1, 2, 11]),
    ("jja", "JJA", "结 A 定位符", "JJ-A", "FFDF71", "996107", [1, 2, 11]),
    ("jjb", "JJB", "结 B 定位符", "JJ-B", "F0A4F6", "9D408A", [1, 2, 11]),
    ("gnd", "CHIP", "参考地引出", "GND", "ADC1D6", "64798D", [11]),
]
CELLS = {key: "A01_" + key.upper() for key, *_ in ROLES}
PARENT = {**{key: TOP for key in CELLS}, "squid": CELLS["q1"],
          "jja": CELLS["squid"], "jjb": CELLS["squid"]}
PENS = {key: "#" + ink for key, _, _, _, _, ink, _ in ROLES}
LAYER_NAMES = {key: f"D{i+900}_{key.upper()}" for i, (key, *_) in enumerate(ROLES)}


def rect(left, bottom, right, top):
    if left >= right or bottom >= top:
        raise ValueError("矩形尺寸无效")
    return [[left, bottom], [right, bottom], [right, top], [left, top]]


def bounds(polys):
    x, y = zip(*(point for poly in polys for point in poly))
    return [[min(x), min(y)], [max(x), max(y)]]


def _terminal(y, width, end_x, right=False):
    # A flared pad and trace form one polygon, with the pad facing the die edge.
    w = width / 2
    pts = [[420, y-320], [1200, y-320], [1920, y-w], [end_x, y-w],
           [end_x, y+w], [1920, y+w], [1200, y+320], [420, y+320]]
    return [[12500-x, v] for x, v in pts] if right else pts


def geometry(values=None):
    p = {**DEFAULTS, **(values or {})}
    if p.keys() != DEFAULTS.keys() or any(type(n) is not int or n <= 0 or n > 16000 for n in p.values()):
        raise ValueError("配置仅接受已定义的正整数 µm 参数")
    h = p["die_height_um"]
    if not 11500 <= h <= 13500:
        raise ValueError("该图框适用的 Y 向草案范围为 11500–13500 µm")
    x, w = 6250, p["loop_rail_um"] / 2
    a, b = x-p["loop_half_span_um"], x+p["loop_half_span_um"]
    j = p["junction_symbol_um"] / 2
    if not 20 <= w <= 58 or not 180 <= x-a <= 500 or not w < j <= 120:
        raise ValueError("结定位符与回路的绘图尺寸不兼容")
    if not all(30 <= p[key] <= 180 for key in ("read_width_um", "r1_width_um", "xy_width_um", "z_width_um")):
        raise ValueError("候选线宽超出本图绘图范围")
    if not all(50 <= p[key] <= 250 for key in ("read_r1_gap_um", "r1_q1_gap_um", "xy_q1_gap_um")):
        raise ValueError("耦合间距超出本图绘图范围")
    if not j + 25 <= p["z_loop_offset_um"] <= 560:
        raise ValueError("Z 预留线离结区太近或超出图框")
    # Filled display strokes. DIE is a frame, not a mask opening or a scribe specification.
    shapes = {"die": [rect(0, 0, 12500, 22), rect(0, h-22, 12500, h),
                      rect(0, 22, 22, h-22), rect(12478, 22, 12500, h-22)]}
    read_l = _terminal(10200, p["read_width_um"], 6250)
    shapes["read"] = [read_l[:3] + [[12500-u, v] for u, v in reversed(read_l[:3])]
                      + [[12500-u, v] for u, v in reversed(read_l[-3:])] + read_l[-3:]]
    xe = 4480-p["xy_q1_gap_um"]
    shapes["xy"] = [_terminal(5000, p["xy_width_um"], xe-100), rect(xe-190, 4480, xe, 5520)]
    ze = b+p["z_loop_offset_um"]
    shapes["z"] = [_terminal(2820, p["z_width_um"], 12500-ze-44, True), rect(ze, 2360, ze+88, 3280)]
    # The meander is a space reservation, with neither a target phase nor a tuned electrical length.
    rt = 10200-p["read_width_um"]/2-p["read_r1_gap_um"]
    rb = 6660+p["r1_q1_gap_um"]
    route = [(6250, rt-70), (6250, 9430), (8220, 9430), (8220, 8880), (4280, 8880),
             (4280, 8330), (8220, 8330), (8220, 7780), (4280, 7780), (4280, 7230),
             (6250, 7230), (6250, rb+70)]
    arc = gdstk.FlexPath(route, p["r1_width_um"], bend_radius=200, tolerance=0.9)
    shapes["r1"] = [rect(5030, rt-140, 7470, rt), rect(5550, rb, 6950, rb+140)]
    for shape in arc.to_polygons():
        shapes["r1"].append([[round(float(u), 3), round(float(v), 3)] for u, v in shape.points])
    shapes["q1"] = [[[5830, 3400], [6670, 3400], [6670, 4640], [8020, 4640], [8020, 5360],
                     [6670, 5360], [6670, 6660], [5830, 6660], [5830, 5360], [4480, 5360],
                     [4480, 4640], [5830, 4640]]]
    shapes["squid"] = [
        rect(x-w, 3120, x+w, 3410), rect(a-w, 3120-w, b+w, 3120+w),
        rect(x-w, 2040, x+w, 2520), rect(a-w, 2520-w, b+w, 2520+w),
        *[r for u in (a, b) for r in (rect(u-w, 2820+j-10, u+w, 3120),
                                        rect(u-w, 2520, u+w, 2820-j+10))],
    ]
    shapes["jja"] = [rect(a-j, 2820-j, a+j, 2820+j)]
    shapes["jjb"] = [rect(b-j, 2820-j, b+j, 2820+j)]
    shapes["gnd"] = [[[5400, 1150], [7100, 1150], [7100, 1750], [6470, 2080],
                      [6030, 2080], [5400, 1750]]]
    labels = {"die": [6250, h-480], "read": [6250, 10900], "xy": [2520, 5600],
              "z": [9840, 3410], "r1": [8970, 8390], "q1": [8910, 5050],
              "squid": [4540, 2820], "jja": [a-225, 2820], "jjb": [b+215, 2960],
              "gnd": [6250, 710]}
    groups = []
    for i, (key, oid, title, short, color, _, pages) in enumerate(ROLES):
        groups.append(dict(key=key, object_id="OBJ-"+oid, title=title, short=short,
                           cell=CELLS[key], parent=PARENT[key], layer=900+i, datatype=0,
                           cad_layer=LAYER_NAMES[key], color="#"+color, pages=pages, label=labels[key],
                           polygons=shapes[key], bbox=bounds(shapes[key])))
    ports = [
        dict(name="READ_IN", xy=[810, 10200], role="read", page=3, ref=None),
        dict(name="READ_OUT", xy=[11690, 10200], role="read", page=3, ref="PORT-CHIP-READ-OUT"),
        dict(name="XY_IN", xy=[810, 5000], role="xy", page=4, ref="PORT-CHIP-XY-IN"),
        dict(name="Z_RESERVE", xy=[11690, 2820], role="z", page=4, ref=None),
    ]
    return dict(revision=REV, status="concept", title="SQ-01 芯片平面补绘", topcell=TOP, unit="µm",
                bbox=[[0, 0], [12500, h]], groups=groups, ports=ports, parameters_um=p)


def export_gds(model, path: Path):
    lib = gdstk.Library(name="SQ01_CONCEPT", unit=1e-6, precision=1e-9)
    cells = {name: lib.new_cell(name) for name in [TOP, *CELLS.values()]}
    for g in model["groups"]:
        cell = cells[g["cell"]]
        for poly in g["polygons"]:
            cell.add(gdstk.Polygon(poly, layer=g["layer"], datatype=g["datatype"]))
        cells[g["parent"]].add(gdstk.Reference(cell))
    cells[TOP].add(gdstk.Label("DRAFT A01 / CONCEPT ONLY / NOT FOR FABRICATION",
                               (1200, 11300), layer=999))
    for port in model["ports"]:
        cells[TOP].add(gdstk.Label(port["name"], tuple(port["xy"]), layer=998))
    # gdstk's writer uses narrow paths on Windows. Stage the stream separately.
    with tempfile.TemporaryDirectory() as temp:
        stream = Path(temp) / "layout.gds"
        lib.write_gds(str(stream), max_points=8190, timestamp=datetime(2026, 12, 13))
        path.write_bytes(stream.read_bytes())
    xml = ET.Element("layer-properties")
    text_layers = [{"layer": 998, "title": "端点文字", "cell": "PORT", "color": "#85BACA"},
                   {"layer": 999, "title": "草案标记", "cell": "DRAFT", "color": "#FF8056"}]
    for g in model["groups"] + text_layers:
        node = ET.SubElement(xml, "properties")
        for key, value in [("frame-color", g["color"]), ("fill-color", g["color"]),
                           ("dither-pattern", "I0"), ("visible", "true"),
                           ("name", g["title"]+" · "+g["cell"]), ("source", f"{g['layer']}/0@1")]:
            ET.SubElement(node, key).text = value
    ET.indent(xml)
    ET.ElementTree(xml).write(path.with_suffix(".lyp"), encoding="utf-8", xml_declaration=True)


def _layer(doc, name, color):
    layer = doc.layers.add(name)
    layer.rgb = tuple(bytes.fromhex(color.lstrip("#")))


def export_dxf(model, path: Path):
    """Editable 1:1 model-space DXF in mm. Hierarchy mirrors the GDS cell names."""
    doc = ezdxf.new("R2013", setup=True, units=ezdxf.units.MM)
    space = doc.modelspace()
    blocks = {name: doc.blocks.new(name) for name in (TOP, *CELLS.values())}
    for g in model["groups"]:
        _layer(doc, g["cad_layer"], g["color"])
        for poly in g["polygons"]:
            blocks[g["cell"]].add_lwpolyline([(x/1000, y/1000) for x, y in poly], close=True,
                                              dxfattribs={"layer": g["cad_layer"]})
        blocks[g["parent"]].add_blockref(g["cell"], (0, 0))
    space.add_blockref(TOP, (0, 0))
    _layer(doc, "NOTE_DRAFT", "#90AAC7")
    _layer(doc, "NOTE_ALERT", "#FF8056")
    _layer(doc, "DIMS_MM", "#6C9BA9")
    def note(s, x, y, size=0.17, layer="NOTE_DRAFT"):
        space.add_text(s, height=size, dxfattribs={"layer": layer}).set_placement(
            (x, y), align=TextEntityAlignment.MIDDLE_CENTER)
    h = model["bbox"][1][1] / 1000
    note("SQ-01     /     A01     +     DRAFT ONLY     /     NOT FOR FABRICATION", 6.25, h+1.34, .235, "NOTE_ALERT")
    note("MODEL SPACE  1:1 mm     |     Y SIZE, PORTS, TRACES AND JJ MARKS ARE PROPOSED", 6.25, -.65, .15)
    note("LOGICAL LAYERS 900-909     |     NOT A PROCESS STACK     |     SEE REVIEW PDF", 6.25, -1.08, .15)
    for g in model["groups"]:
        if g["key"] in ("jja", "jjb", "die"):
            continue
        x, y = g["label"]
        note(g["short"], x/1000, y/1000)
    for role, end in [("A", -1), ("B", 1)]:
        x = (6250 + end * model["parameters_um"]["loop_half_span_um"])/1000
        dest = 6.25 + end*1.22
        space.add_line((x, 2.82), (dest, 2.16), dxfattribs={"layer": "NOTE_DRAFT"})
        note("JJ-" + role, dest, 2.025, .125)
    for p in model["ports"]:
        x, y = p["xy"]
        note(p["name"], x/1000+.19*(1 if x<6250 else -1), y/1000+.64, .15)
    for a, b, base, angle in [((0, h), (12.5, h), (0, h+.61), 0), ((0, 0), (0, h), (-.52, 0), 90)]:
        dim = space.add_linear_dim(base, a, b, angle=angle, dimstyle="EZDXF",
                                   override={"dimtxt": .16, "dimasz": .13, "dimexo": .06,
                                             "dimexe": .09, "dimgap": .06, "dimdec": 3,
                                             "dimlfac": 1, "dimscale": 1, "dimtsz": 0},
                                   dxfattribs={"layer": "DIMS_MM"})
        dim.render()
    doc.set_modelspace_vport(height=h+4.2, center=(6.2, h/2))
    doc.header["$LUNITS"] = 2
    doc.header["$LUPREC"] = 6
    doc.saveas(path)


def _region(points):
    return db.Region(db.Polygon([db.Point(round(x*1000), round(y*1000)) for x, y in points]))


def verify(model, gds_path, dxf_path):
    """Compare GDS read back through KLayout with the nested DXF in physical coordinates."""
    layout = db.Layout()
    layout.read_bytes(gds_path.read_bytes())
    assert abs(layout.dbu - .001) < 1e-10 and layout.top_cell().name == TOP
    for lid in (998, 999):
        if layout.find_layer(lid, 0) is None:
            raise ValueError("GDS 缺少端口或警示层")
    labels = [s.text for s in layout.top_cell().shapes(layout.find_layer(998, 0)).each() if s.is_text()]
    expected_labels = [(p["name"], *[v*1000 for v in p["xy"]]) for p in model["ports"]]
    if sorted((s.string, s.x, s.y) for s in labels) != sorted(expected_labels):
        raise ValueError("GDS 端口名称或坐标与清单不同")
    if not any("NOT FOR FABRICATION" in s.text.string
               for s in layout.top_cell().shapes(layout.find_layer(999, 0)).each() if s.is_text()):
        raise ValueError("GDS 草案标记缺失")
    doc = ezdxf.readfile(dxf_path)
    audit = doc.audit()
    assert not audit.errors and not audit.fixes and doc.units == ezdxf.units.MM
    from ezdxf.disassemble import recursive_decompose
    by_layer = {g["cad_layer"]: db.Region() for g in model["groups"]}
    for entity in recursive_decompose(doc.modelspace().query(f'INSERT[name=="{TOP}"]')):
        if entity.dxftype() == "LWPOLYLINE":
            assert entity.closed
            by_layer[entity.dxf.layer] += _region([(u*1000, v*1000) for u, v in entity.get_points("xy")])
    regions = {}
    for g in model["groups"]:
        lid = layout.find_layer(g["layer"], 0)
        r = db.Region(layout.top_cell().begin_shapes_rec(lid)).merged()
        expected = db.Region()
        for poly in g["polygons"]:
            expected += _region(poly)
        if r.is_empty() or not (r ^ expected.merged()).is_empty() or not (r ^ by_layer[g["cad_layer"]].merged()).is_empty():
            raise ValueError("跨格式几何不一致 " + g["key"])
        regions[g["key"]] = r
        assert r.count() == (2 if g["key"] == "squid" else 1), g["key"]
    contact = {frozenset((a, b)) for a, b in combinations(regions, 2)
               if not (regions[a] & regions[b]).is_empty()}
    if contact != {frozenset(("squid", key)) for key in ["q1", "gnd", "jja", "jjb"]}:
        raise ValueError("拓扑接触检查未通过")
    for key in ("jja", "jjb"):
        assert (regions["squid"] + regions[key]).merged().count() == 1
    assert regions["die"].bbox() == db.Box(0, 0, 12500000, 1000 * model["bbox"][1][1])
    for key, r in regions.items():
        assert regions["die"].bbox().contains(r.bbox().p1) and regions["die"].bbox().contains(r.bbox().p2)
    for p in model["ports"]:
        x, y = p["xy"]
        pin = db.Box(x*1000-1, y*1000-1, x*1000+1, y*1000+1)
        assert not (regions[p["role"]] & db.Region(pin)).is_empty()
    return {"check": "DXF / GDS / model XOR", "different_layers": 0, "checked_layers": len(regions),
            "dxf_audit_errors": len(audit.errors), "dbu_um": layout.dbu, "cells": layout.cells(),
            "ports_checked": len(model["ports"]), "contact_pairs": sorted(sorted(pair) for pair in contact),
            "scope": "仅检查图形一致性、轮廓及示意接触关系。未执行工艺设计规则检查、电磁仿真或实物校准。"}
