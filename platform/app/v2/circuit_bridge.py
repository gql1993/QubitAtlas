"""Compare inferred connections and redraw a reviewed subcircuit."""
from __future__ import annotations

from collections import defaultdict
from math import cos, isfinite, sin, pi
import re

from . import circuit_model, draft_topology, drawing_entities


def _connections(graph):
    # Network numbering depends on entity enumeration. Retain multiplicity and
    # distinguish repeated reference designators by their spatial order.
    grouped = defaultdict(list)
    for c in graph["components"]:
        grouped[(c["kind"], c["label"])].append(c)
    names = {}
    for (_, label), parts in grouped.items():
        for rank, part in enumerate(sorted(parts, key=lambda c: c["bbox"][:2]), start=1):
            names[part["id"]] = label + (f" [{rank}]" if len(parts) > 1 else "")
    def signature(net):
        terms = tuple(sorted((names[t["component"]], t["direction"]) for t in net["terminals"]))
        return (terms, bool(net["open"]), net.get("signal") or "")
    index = defaultdict(list)
    for net in graph["nets"]:
        index[signature(net)].append(net["id"])
    return index


def _describe(key):
    terms, loose, signal = key
    label = " · ".join(name + {"in": " (入)", "out": " (出)"}.get(direction, "") for name, direction in terms)
    return (signal + "　" if signal else "") + label + (" · 断端" if loose else "")


def compare(before, after):
    a, b = _connections(before), _connections(after)
    def unmatched(left, right):
        return [nid + "　" + _describe(k) for k in sorted(left) for nid in left[k][len(right.get(k, ())):]]
    removed, added = unmatched(a, b), unmatched(b, a)
    old, new = len(before["issues"]), len(after["issues"])
    return dict(changed=bool(added or removed or old != new), added=added, removed=removed,
                before_issues=old, after_issues=new, summary=(
                    f"按位号和端接关系比对，减少 {len(removed)} 组，新增 {len(added)} 组。待核项 {old} → {new}。"
                    if added or removed or old != new else "按位号、端接关系和待核项计数比对，未发现变化。"
                ) + "同名器件按位置排序。位号改动也会计入差异，此对照不能证明电气等价。")


def _canvas():
    import ezdxf
    doc = ezdxf.new("R2013")
    doc.units = 4
    for name, color in (("WIRE", 7), ("SYMBOL", 4), ("TAG", 3), ("REVIEW", 8)):
        doc.layers.add(name=name, color=color)
    ms = doc.modelspace()
    def line(p, q, layer="WIRE"):
        ms.add_line(p, q, dxfattribs={"layer": layer})
    def text(value, start, size=4, layer="TAG"):
        ms.add_text(value, height=size, dxfattribs={"layer":layer}).set_placement(start)
    def branch(x, low, high, kind, label):
        center = (low+high)/2
        text(label, (x+16, center))
        if kind == "capacitor":
            gap = 3
            for y in (center-gap, center+gap):
                line((x-12,y), (x+12,y), "SYMBOL")
        elif kind == "junction_symbol":
            gap = 10
            points = [(x-10,center-10), (x+10,center-10), (x+10,center+10), (x-10,center+10)]
            for a, b in zip(points, points[1:]+points[:1]):
                line(a, b, "SYMBOL")
            line(points[0], points[2], "SYMBOL")
            line(points[1], points[3], "SYMBOL")
        elif kind == "inductor":
            gap = 20
            points = [(x+5*sin(i*pi/10), center-15+10*j-5*cos(i*pi/10)) for j in range(4) for i in range(10)]
            ms.add_lwpolyline(points+[(x, center+20)], dxfattribs={"layer":"SYMBOL"})
        else:
            raise ValueError("不支持绘制此器件。")
        line((x, low), (x, center-gap))
        line((x, center+gap), (x, high))
    return doc, line, text, branch


_BRANCHES = {
    "cq_ff": ("capacitor", "q", "ground"), "ic1_na": ("junction_symbol", "q", "ground"),
    "ic2_na": ("junction_symbol", "q", "ground"), "cr_ff": ("capacitor", "a", "b"),
    "inductance_nh": ("inductor", "a", "b"), "crq_ff": ("capacitor", "a", "q"),
    "ct_ff": ("capacitor", "b", "port"),
}
_BOUNDARY = {
    "port_open": "OPEN PORT  /  p floating",
    "port_ground": "GROUNDED PORT  /  p fixed at RF ground",
    "return_ground": "GROUNDED RETURN  /  b fixed at RF ground",
}


def _signature(graph, candidate):
    """Translate regenerated net IDs into roles before comparing electrical connections."""
    parts = {c["id"]:c for c in graph["components"]}
    ids = candidate["bindings"]
    roles = candidate["roles"]
    ground = {role for role, nid in roles.items() if nid in candidate["grounds"]}
    ports = len(candidate["external"])
    required = set(_BRANCHES) if roles["port"] else set(_BRANCHES)-{"ct_ff"}
    if (set(ids) != required or len(set(ids.values())) != len(required)
            or set(ids.values()) != set(candidate["components"])
            or any(not re.fullmatch(r"N[1-9][0-9]*", n) for n in roles.values() if n is not None)
            or (ports not in (1,2) if roles["port"] else ports != 0)
            or any(p["net"] != roles["port"] or parts[p["component"]]["kind"] != "terminal"
                   for p in candidate["external"])):
        raise ValueError("联合支路的器件、节点或外部端口不完整。")
    labels = {}
    for key, cid in ids.items():
        c = parts[cid]
        kind, left, right = _BRANCHES[key]
        if (c["kind"] != kind or len(c["ports"]) != 2 or
                {p["net"] for p in c["ports"]} != {roles[left], roles[right]}):
            raise ValueError("联合模型的器件类型或端接不匹配。")
        labels[key] = c["label"]
    return labels, ground, ports, roles["b"] == roles["ground"]


def _joint(graph, result, model_sha):
    candidate = result["candidate"]
    roles = candidate["roles"]
    selection = result["selection"]
    desc = _BOUNDARY.get(selection["boundary"])
    if not desc or selection["boundary"] not in {b["key"] for b in candidate["boundaries"]}:
        raise ValueError("需要已确认的联合模型边界。")
    expected = _signature(graph, candidate)
    labels, ground, ports, shared = expected
    if not ports and selection["boundary"] == "port_open":
        desc = "OPEN RETURN  /  b floating"
    doc, line, text, branch = _canvas()
    for name, color, weight in (("SYMBOL", 144, 50), ("TAG", 7, 25), ("WIRE", 7, 35), ("REVIEW", 145, 25)):
        layer = doc.layers.get(name)
        layer.dxf.color = color
        layer.dxf.lineweight = weight

    def value(key):
        number = selection["parameters"][key]
        if type(number) not in (float, int) or not isfinite(number):
            raise ValueError("联合模型参数必须是有限数值。")
        if key == "flux_phi0":
            return f"{number:.9g} Phi0"
        if key.startswith("ic"):
            return f"Ic {number:.9g} nA"
        if key == "inductance_nh":
            return f"{number:.9g} nH"
        return ("Cq " if key == "cq_ff" else "") + f"{number:.9g} fF"

    # Two return conductors are separate unless the source actually shares a net.
    # The solver's termination assumptions are notes, never extra physical wires.
    line((70,180), (182,180))
    line((188,180), (360,180))
    for x in (182,188):
        line((x,168), (x,192), "SYMBOL")
    text(labels["crq_ff"], (178,198))
    text(value("crq_ff"), (197,198), 3, "REVIEW")
    if shared:
        line((70,80), (360,80))
    else:
        line((70,80), (130,80))
        line((240,80), (360,80))
    for x, key in ((70,"cr_ff"), (130,"inductance_nh"), (240,"ic1_na"), (300,"ic2_na"), (360,"cq_ff")):
        branch(x, 80, 180, _BRANCHES[key][0], labels[key])
        text(value(key), (x+16,122), 2.7, "REVIEW")
    if ports:
        branch(100, 32, 80, "capacitor", labels["ct_ff"])
        text(value("ct_ff"), (116,48), 2.7, "REVIEW")
        if ports == 2:
            line((60,32), (140,32))
            centers = [(56,32), (144,32)]
        else:
            centers = [(100,28)]
        for p in centers:
            doc.modelspace().add_circle(p, 4, dxfattribs={"layer":"SYMBOL"})
        text("p / "+roles["port"], (108,21), 3)
    for name, x in (("ground",300), ("b",70)):
        if name in ground and not (name == "b" and shared):
            line((x,80), (x,56))
            for y, half in ((56,12), (52,8), (48,4)):
                line((x-half,y), (x+half,y), "SYMBOL")
    text("a / "+roles["a"], (70,185), 3)
    text("q / "+roles["q"], (340,185), 3)
    text("b / "+roles["b"], (76,71), 3)
    text("ref / "+roles["ground"]+(" (assumed)" if "ground" not in ground else ""), (313,71), 3)
    text("QubitAtlas  /  COUPLED SQUID + LC  /  EQUIVALENT CIRCUIT  /  FOR REVIEW", (54,222), 5, "REVIEW")
    text("Source node labels.   Resonator coordinate r = a - b.   Values rounded to 9 significant digits.", (54,211), 3, "REVIEW")
    text("Bias flux   "+value("flux_phi0"), (173,57), 3.5, "REVIEW")
    text("Cq includes local shunt capacitance", (173,46), 3, "REVIEW")
    text("and excludes the coupling capacitor.", (173,39), 3, "REVIEW")
    text("MODEL BOUNDARY  /  "+desc, (54,8), 3.2, "REVIEW")
    text("EXAMPLE INPUTS" if selection["origin"] == "example" else "MANUAL INPUTS", (300,8), 3, "REVIEW")
    text("MODEL SHA256 "+model_sha, (54,0), 2.8, "REVIEW")
    raw = drawing_entities._stable_exchange(doc, model_sha.encode())
    check = draft_topology.analyze(raw, "dxf")
    options = [c for c in circuit_model.discover(check)["candidates"] if c["kind"] == "coupled"]
    if (len(options) != 1 or _signature(check, options[0]) != expected
            or len(check["nets"]) != len(set(roles.values())-{None})
            or len(check["components"]) != len(labels)+len(candidate["grounds"])+ports
            or check["issues"] or check["crossings"] or any(n["open"] for n in check["nets"])):
        raise ValueError("联合等效图回读后器件、连接、端口或接地不符，未交付图纸。")
    return raw


def equivalent(graph, result, model_sha):
    """Re-draw reviewed elements only. Never transfer text commands from a source into CAD."""
    candidate = result["candidate"]
    ids = set(candidate["components"])
    parts = sorted(((c["kind"], c["label"]) for c in graph["components"] if c["id"] in ids))
    if any(not re.fullmatch(r"[CLJ](?:[a-zA-Z_]{1,3}|[0-9]{1,5})?", label) for _, label in parts):
        raise ValueError("等效图仅接受标准 C、L、J 位号，请先核对图中标识。")
    if not re.fullmatch("[0-9a-f]{64}", model_sha):
        raise ValueError("等效图缺少完整的模型摘要。")
    if candidate["kind"] == "coupled":
        return _joint(graph, result, model_sha)
    doc, line, text, branch = _canvas()
    xs = [40+60*i for i in range(len(parts))]
    for y in (20, 120):
        line((xs[0], y), (xs[-1], y))
    for x, (kind, label) in zip(xs, parts):
        branch(x, 20, 120, kind, label)
    text("QubitAtlas  /  " + candidate["kind"].upper() + "  /  ISOLATED MODEL  /  FOR REVIEW", (22,135), 3, "REVIEW")
    text("MODEL SHA256 " + model_sha, (22, 6), 2.2, "REVIEW")
    text("EXAMPLE INPUTS" if result["selection"]["origin"] == "example" else "MANUAL INPUTS",
         (22, 0), 2.2, "REVIEW")
    raw = drawing_entities._stable_exchange(doc, model_sha.encode())
    readback = draft_topology.analyze(raw, "dxf")
    options = circuit_model.discover(readback)["candidates"]
    if (len(options) != 1 or options[0]["kind"] != candidate["kind"]
            or sorted((c["kind"], c["label"]) for c in readback["components"]) != parts
            or len(readback["nets"]) != 2 or readback["issues"]):
        raise ValueError("等效图回读后与所选支路不一致，未交付图纸。")
    return raw
