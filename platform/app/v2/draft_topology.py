"""Candidate, evidence-linked topology from drawing vectors. No electrical netlist is assumed."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import dist, hypot
import re

from .draft_topology_reader import Box, Point, Shape, bounds, center, dimensions, read

_MAX_WORK = 2_500_000


@dataclass
class Body:
    box: Box
    kind: str
    label: str
    refs: list[str]


@dataclass(frozen=True)
class Wire:
    a: Point
    b: Point
    ref: str
    arrow: str = ""


def _inside(p, b, eps=0.):
    return b[0]-eps <= p[0] <= b[2]+eps and b[1]-eps <= p[1] <= b[3]+eps


def _surface(p, b, eps):
    return _inside(p, b, eps) and not _inside(p, b, -eps)


def _key(p, eps):
    return tuple(round(v/eps) for v in p)


def _label(texts):
    ordered = []
    gap = max([1., *(dimensions(s.box)[1]*.55 for s in texts)])
    for s in sorted(texts, key=lambda s: center(s.box)[1]):
        x, y = center(s.box)
        if not ordered or abs(ordered[-1][0]-y) > gap:
            ordered.append((y, []))
        ordered[-1][1].append((x, s.label))
    return " ".join("".join(t for _, t in sorted(row)) for _, row in ordered)[:96]


def _reference(texts, box, prefix, scale):
    """Read a nearby designator. Only join an adjacent short subscript, never separated labels."""
    candidates = [s for s in texts if re.fullmatch(prefix+r"(?:[a-zA-Z_]{1,3}|\d{1,5})?", s.label)
                  and dist(center(s.box), center(box)) < scale*2.35]
    if not candidates:
        return "", []
    start = min(candidates, key=lambda s: dist(center(s.box), center(box)))
    label, refs = start.label, [start.ref]
    if len(label) == 1:
        x, y = start.box[2], center(start.box)[1]
        subs = [s for s in texts if s != start and -.02*scale <= s.box[0]-x < .21*scale
                and abs(center(s.box)[1]-y) < .4*scale and re.fullmatch(r"[a-zA-Z0-9_]{1,4}", s.label)]
        if len(subs) == 1:
            label += subs[0].label
            refs.append(subs[0].ref)
    return label, refs


def _closed_boxes(wires, text, eps):
    """Recover a text box or a labelled crossed junction from individual LINEs."""
    horizontal, vertical, diagonals = defaultdict(list), {}, set()
    for i, s in enumerate(wires):
        a, b = sorted((_key(s.a, eps), _key(s.b, eps)))
        if a[1] == b[1]:
            horizontal[a[0], b[0]].append((a[1], i))
        elif a[0] == b[0]:
            vertical[a[0], a[1], b[1]] = i
        else:
            diagonals.add((a, b))
    boxes, used = [], set()
    for (x, u), rows in horizontal.items():
        rows.sort()
        for (y, i), (v, j) in zip(rows, rows[1:]):
            if y == v or not ((x, y, v) in vertical and (u, y, v) in vertical):
                continue
            b = bounds([wires[i].a, wires[i].b, wires[j].a, wires[j].b])
            crossed = (((x, y), (u, v)) in diagonals and ((x, v), (u, y)) in diagonals)
            if (any(_inside(center(t.box), b, -eps) for t in text)
                    or crossed and _reference(text, b, "J", max(dimensions(b)))[0]):
                sides = [i, j, vertical[x, y, v], vertical[u, y, v]]
                if used.isdisjoint(sides):
                    used.update(sides)
                    boxes.append(Shape("rect", (b[:2], b[2:]), ",".join(wires[k].ref for k in sides)))
    return boxes, [s for i, s in enumerate(wires) if i not in used]


def _plates_fed(box, wires, axis, eps):
    # Each electrode must meet its own external lead at the middle of its long face.
    xy = center(box)
    gap = dimensions(box)[1-axis]
    used = set()
    for wire in wires:
        for p, q in ((wire.a, wire.b), (wire.b, wire.a)):
            if abs(p[axis]-xy[axis]) > max(eps, gap*.1) or abs(p[axis]-q[axis]) > eps:
                continue
            u, v = p[1-axis]-xy[1-axis], q[1-axis]-xy[1-axis]
            if abs(abs(u)-gap/2) <= max(eps, gap*.15) and u*v > 0 and abs(v)>abs(u):
                used.add(u > 0)
    return len(used) == 2


def _coil(s, eps):
    """An open polyline with 3–8 evenly spaced, one-sided semicircular lobes."""
    if s.kind != "wire" or len(s.points) < 13:
        return False
    p, q = s.points[0], s.points[-1]
    axis = int(abs(p[1]-q[1]) > abs(p[0]-q[0]))
    if abs(p[1-axis]-q[1-axis]) > eps or abs(p[axis]-q[axis]) < 20*eps:
        return False
    coords = [(a[axis], a[1-axis]-p[1-axis]) for a in s.points]
    if p[axis] > q[axis]:
        coords.reverse()
    if any(b[0] <= a[0] for a, b in zip(coords, coords[1:])):
        return False
    zeros = [i for i, (_, h) in enumerate(coords) if abs(h) <= eps]
    if not 4 <= len(zeros) <= 9:
        return False
    radius = (coords[-1][0]-coords[0][0]) / (2*(len(zeros)-1))
    sign = 1 if coords[1][1] > 0 else -1
    for a, b in zip(zeros, zeros[1:]):
        mid = coords[a][0] + radius
        if b-a < 4 or any(sign*h < -eps or abs(hypot(x-mid, h)-radius) > radius*.05
                          for x, h in coords[a:b+1]):
            return False
    return True


def _dxf_grounds(wires, excluded, eps):
    """A CAD earth symbol may consist of three separate LINE handles.

    Require an isolated group of descending, centred bars fed by just one
    vertical lead at the middle of the longest bar. Never join grounds.
    """
    rows = defaultdict(list)
    boxes = [bounds([w.a, w.b]) for w in wires]
    for i, b in enumerate(boxes):
        w, h = dimensions(b)
        if i not in excluded and h <= eps and w > 6*eps and not wires[i].arrow:
            x, y = center(b)
            rows[round(x / eps)].append((y, w, i))
    budget = _MAX_WORK // max(len(wires), 1)
    for col in rows.values():
        col.sort()
        for (y, w, i), (v, mid, j), (z, tip, k) in zip(col, col[1:], col[2:]):
            if not (.5*w <= mid <= .82*w and .18*w <= tip <= .45*w
                    and .08*w <= v-y <= .32*w and abs((z-v)-(v-y)) <= max(eps, .02*w)):
                continue
            bars = (i, j, k)
            if not excluded.isdisjoint(bars) or len({wires[t].ref for t in bars}) < 3:
                continue
            budget -= 1
            if budget < 0:
                return
            box = bounds([boxes[i][:2], boxes[i][2:], boxes[k][2:]])
            others = [t for t, b in enumerate(boxes) if t not in bars and
                      b[2] >= box[0]-eps and b[0] <= box[2]+eps and b[3] >= box[1]-eps and b[1] <= box[3]+eps]
            if len(others) != 1 or others[0] in excluded:
                continue
            stem = wires[others[0]]
            a, b = sorted((stem.a, stem.b), key=lambda p:p[1])
            if (stem.arrow or dist(b, center(boxes[i])) > eps or abs(a[0]-b[0]) > eps
                    or b[1]-a[1] < v-y):
                continue
            excluded.update(bars)
            yield Body(box, "ground", "接地", [wires[t].ref for t in bars])


def _parts(shapes, wires, eps, is_dxf):
    texts = [s for s in shapes if s.kind == "text"]
    rects = [s for s in shapes if s.kind in ("rect", "outline")]
    if (len(rects)+len(wires)+1)*(len(texts)+1) > _MAX_WORK:
        raise ValueError("文字和线段组合过多，请按电路分图识别。")
    if is_dxf:
        coils = [s for s in shapes if _coil(s, eps) and _reference(texts, s.box, "L", max(dimensions(s.box)))[0]]
        if coils:
            refs = {s.ref for s in coils}
            wires = [s for s in wires if s.ref not in refs]
            shapes = [*shapes, *(Shape("coil", s.points, s.ref) for s in coils)]
        more, wires = _closed_boxes(wires, texts, eps)
        rects.extend(more)
    bodies = [Body(s.box, "block", s.label, [s.ref]) for s in shapes if s.kind == "component"]
    bars = [s for s in shapes if s.kind == "bar"] + rects
    bars = [s for s in bars if min(dimensions(s.box)) <= .18*max(dimensions(s.box))]
    symbols = sum(s.kind in ("coil", "ring") for s in shapes)
    if (len(bars)+len(rects)+symbols+1)*(len(shapes)+len(wires)+1) > _MAX_WORK:
        raise ValueError("候选图元过多，无法可靠区分符号和连线。")
    bars = [s for s in bars if not any(_inside(center(t.box), s.box, -eps) for t in texts)]
    excluded, plates = set(), set()
    plate_budget = _MAX_WORK // (len(wires)+len(texts)+1)
    for i, a in enumerate(bars):
        if a in plates:
            continue
        axis = int(dimensions(a.box)[1] > dimensions(a.box)[0])
        span = max(dimensions(a.box))
        for b in bars[i+1:]:
            sep = abs(center(a.box)[1-axis]-center(b.box)[1-axis])
            if (b in plates or abs(center(a.box)[axis]-center(b.box)[axis]) > .04*span or
                    abs(dimensions(b.box)[axis]-span) > .05*span or not .08*span < sep < .65*span):
                continue
            box = bounds(a.points+b.points)
            plate_budget -= 1
            if plate_budget < 0:
                raise ValueError("平行线组合超限，请按区域分图核对。")
            if not _plates_fed(box, wires, axis, eps):
                continue
            label, labels = _reference(texts, box, "C", span)
            if not label and a.ref != b.ref:
                continue
            plates.update([a, b])
            bodies.append(Body(box, "capacitor", label or "平行极板", [a.ref, b.ref, *labels]))
            break
    # Match paired orthogonal plates drawn as LINEs, only with a C-designator and two centre feeds.
    if len(wires) < 600:
        for i, a in enumerate(wires):
            if i in excluded:
                continue
            axis = int(abs(a.b[1]-a.a[1]) > abs(a.b[0]-a.a[0]))
            span = dist(a.a, a.b)
            if span < 4*eps or abs(a.b[1-axis]-a.a[1-axis]) > eps:
                continue
            ca = center(bounds([a.a, a.b]))
            for j in range(i+1, len(wires)):
                b = wires[j]
                if j in excluded or abs(abs(b.b[axis]-b.a[axis])-span) > eps:
                    continue
                cb = center(bounds([b.a, b.b]))
                if (abs(b.b[1-axis]-b.a[1-axis]) > eps or abs(ca[axis]-cb[axis]) > eps
                        or not .08*span < dist(ca, cb) < .65*span):
                    continue
                box = bounds([a.a, a.b, b.a, b.b])
                plate_budget -= 1
                if plate_budget < 0:
                    raise ValueError("平行线组合超限，请按区域分图核对。")
                if not _plates_fed(box, wires, axis, eps):
                    continue
                label, labels = _reference(texts, box, "C", span)
                if label:
                    bodies.append(Body(box, "capacitor", label, [a.ref, b.ref, *labels]))
                    excluded.update([i, j])
                    break
    for r in rects:
        if r in plates:
            continue
        box = r.box
        w, h = dimensions(box)
        if min(w, h) <= eps or w*h > 300_000 or any(
                o != r and _inside(o.box[:2], box, -eps) and _inside(o.box[2:], box, -eps) for o in rects):
            continue
        diagonal = [(i, line) for i, line in enumerate(wires) if
                    abs(abs(line.a[0]-line.b[0])-w) < eps and abs(abs(line.a[1]-line.b[1])-h) < eps
                    and _inside(line.a, box, eps) and _inside(line.b, box, eps)]
        if len(diagonal) == 2:
            label, labels = _reference(texts, box, "J", max(w, h))
            if label:
                excluded.update(i for i, _ in diagonal)
                bodies.append(Body(box, "junction_symbol", label, [r.ref, *[s.ref for _, s in diagonal], *labels]))
                continue
        inside = [s for s in texts if _inside(center(s.box), box, -eps)]
        if inside:
            label = _label(inside)
            if len(inside) <= 20 and not re.search(r"图号|修订|更改编号|校核|DRAWING NO|REVISION", label, re.I):
                bodies.append(Body(box, "block", label, [r.ref, *[t.ref for t in inside]]))
        elif max(w, h) > 1.6*min(w, h):
            label, labels = _reference(texts, box, "R", max(w, h))
            if label:
                bodies.append(Body(box, "resistor", label, [r.ref, *labels]))
    for s in shapes:
        if s.kind == "coil":
            label, refs = _reference(texts, s.box, "L", max(dimensions(s.box)))
            if label:
                bodies.append(Body(s.box, "inductor", label, [s.ref, *refs]))
    # Three parallel centre-aligned descending earth bars, optionally connected by a filled stem.
    per_ref = defaultdict(list)
    for i, line in enumerate(wires):
        per_ref[line.ref].append((i, line))
    for group in per_ref.values():
        if len(group) != 3 or not all(abs(l.a[1]-l.b[1]) <= eps for _, l in group):
            continue
        bars3 = sorted((l for _, l in group), key=lambda l: l.a[1])
        lengths = [dist(l.a, l.b) for l in bars3]
        box = bounds([p for l in bars3 for p in (l.a, l.b)])
        cx = center(box)[0]
        if (not lengths[0] > lengths[1] > lengths[2] or
                max(abs((l.a[0]+l.b[0])/2-cx) for l in bars3) > eps):
            continue
        stems = [b for b in bars if b.kind == "bar" and abs(center(b.box)[0]-cx) <= eps
                 and abs(b.box[3]-box[1]) < lengths[0]*.12 and dimensions(b.box)[1] > 0]
        if len(stems) == 1:
            box = bounds((box[:2], box[2:], *stems[0].points))
        bodies.append(Body(box, "ground", "接地", [bars3[0].ref, *[b.ref for b in stems]]))
        excluded.update(i for i, _ in group)
    if is_dxf:
        bodies.extend(_dxf_grounds(wires, excluded, eps))
    # An open ring on a symbol boundary is a pin, not a second circuit element.
    rings = [s for s in shapes if s.kind == "ring" and max(dimensions(s.box)) < 45]
    pins = []
    for ring in rings:
        pos = center(ring.box)
        contacts = [i for i, b in enumerate(bodies) if _surface(pos, b.box, eps)]
        if len(contacts) == 1:
            pins.append((ring, contacts[0]))
        elif not contacts:
            bodies.append(Body(ring.box, "terminal", "端口", [ring.ref]))
    wires = [s for i, s in enumerate(wires) if i not in excluded]
    return bodies, wires, pins, texts


def _linework(shapes, eps):
    seen, wires = set(), []
    arrows = [s for s in shapes if s.kind == "arrow"]
    for s in shapes:
        if s.kind != "wire":
            continue
        for a, b in zip(s.points, s.points[1:]):
            key = tuple(sorted((_key(a, eps), _key(b, eps))))
            if dist(a, b) <= eps or key in seen:
                continue
            seen.add(key)
            wires.append(Wire(a, b, s.ref))
    if len(wires) > 2400 or len(arrows)*len(wires) > _MAX_WORK:
        raise ValueError("图形过于密集，请分区域提取拓扑。")
    for arrow in arrows:
        base, tip = arrow.points
        ux, uy = tip[0]-base[0], tip[1]-base[1]
        size = dist(tip, base)
        for i, line in enumerate(wires):
            for a, b in ((line.a, line.b), (line.b, line.a)):
                if min(dist(b, base), dist(b, tip)) > max(.2*size, eps):
                    continue
                if (b[0]-a[0])*ux + (b[1]-a[1])*uy > .99*size*dist(a, b):
                    wires[i] = Wire(a, tip, line.ref, arrow.ref)
                    break
            else:
                continue
            break
    return wires


def _joins(wires, dots, eps):
    """Join at common endpoints or T branches. Interior crosses require a dot."""
    parent = list(range(len(wires)))
    degree, crosses = [], []
    touched = set()

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    boxes = [bounds([s.a, s.b]) for s in wires]
    ordered = sorted(range(len(wires)), key=lambda i: boxes[i][0])
    work = 0
    for offset, i in enumerate(ordered):
        a, b = wires[i].a, wires[i].b
        ux, uy = b[0]-a[0], b[1]-a[1]
        length = hypot(ux, uy)
        for j in ordered[offset+1:]:
            if boxes[j][0] > boxes[i][2]+eps:
                break
            if boxes[j][1] > boxes[i][3]+eps or boxes[i][1] > boxes[j][3]+eps:
                continue
            work += 1
            if work > 120_000 or len(crosses)+len(degree) > 8000:
                raise ValueError("连线交点过多，请按电路区域拆分。")
            c, d = wires[j].a, wires[j].b
            vx, vy = d[0]-c[0], d[1]-c[1]
            other = hypot(vx, vy)
            det = ux*vy-uy*vx
            if abs(det) < 1.e-5*length*other:
                endpoints = [(p, i) for p in (a, b) if _inside(p, boxes[j], eps)]
                endpoints += [(p, j) for p in (c, d) if _inside(p, boxes[i], eps)]
                if not endpoints or abs((c[0]-a[0])*uy-(c[1]-a[1])*ux) > eps*length:
                    continue
                touched.update((k, p) for p, k in endpoints)
            else:
                t = ((c[0]-a[0])*vy - (c[1]-a[1])*vx)/det
                u = ((c[0]-a[0])*uy - (c[1]-a[1])*ux)/det
                if not (-eps/length <= t <= 1+eps/length and -eps/other <= u <= 1+eps/other):
                    continue
                point = a[0]+t*ux, a[1]+t*uy
                near = [(i, p) for p in (a, b) if dist(p, point) <= eps]
                near.extend((j, p) for p in (c, d) if dist(p, point) <= eps)
                if not near:
                    work += len(dots)
                    dot = next((s for s in dots if dist(point, center(s.box)) <=
                                max(eps, max(dimensions(s.box))*.5)), None)
                    if not dot:
                        crosses.append((i, j, point))
                        continue
                    degree.append((i, point, "dot", dot.ref))
                elif len(near) == 1:
                    degree.append((i, point, "branch", None))
                touched.update(near)
            parent[root(j)] = root(i)
    # Junctions drawn as three separate segments also have three distinct directions.
    groups = defaultdict(list)
    points = defaultdict(list)
    for i, w in enumerate(wires):
        groups[root(i)].append(i)
        for p, q in ((w.a, w.b), (w.b, w.a)):
            points[(root(i), _key(p, eps))].append((p, q))
    for (idx, _), rays in points.items():
        if len({(round((q[0]-p[0])/dist(p, q), 2), round((q[1]-p[1])/dist(p, q), 2))
                for p, q in rays}) >= 3:
            degree.append((idx, rays[0][0], "branch", None))
    return groups, touched, [(root(i), p, kind, ref) for i, p, kind, ref in degree], [
        (root(i), root(j), p) for i, j, p in crosses]


def _contacts(bodies, wires, pins, eps):
    port_index = {}
    if (len(bodies)+len(pins))*len(wires) > _MAX_WORK or len(bodies) > 600:
        raise ValueError("组件与端子过多，请分图核对。")
    for i, line in enumerate(wires):
        for p, q in ((line.a, line.b), (line.b, line.a)):
            hits = []
            for idx, b in enumerate(bodies):
                if _inside(q, b.box, eps):
                    continue
                tolerance = eps
                if b.kind in ("capacitor", "resistor"):
                    tolerance = max(eps, .15*min(dimensions(b.box)))
                if _surface(p, b.box, tolerance):
                    hits.append(idx)
            if not hits:
                for ring, idx in pins:
                    if abs(dist(center(ring.box), p)-max(dimensions(ring.box))/2) <= eps:
                        hits.append(idx)
            if len(set(hits)) == 1:
                port_index[(i, p)] = hits[0]
    return port_index


_SIGNAL = re.compile(
    r"(?:(?:read|rf|if|lo|sig|data|clk)[\s_-]?(?:in|out)|IN|OUT|VDD|VSS|GND|CLK|NET|SIG)\d{0,4}", re.I)


def _wire_names(texts, used):
    labels = [s for s in texts if s.ref not in used]
    for s in labels:
        if _SIGNAL.fullmatch(s.label):
            yield s.label, s.box, [s.ref]
        elif s.label.lower() in ("read", "rf", "if", "lo", "sig", "data", "clk"):
            # A PDF may store "Read", "-" and "in" as separate text objects.
            height = dimensions(s.box)[1]
            if not height:
                continue
            near = [t for t in labels if 0 <= t.box[0]-s.box[2] <= height
                    and abs(center(s.box)[1]-center(t.box)[1]) < height*.45]
            tail = "".join(t.label for t in sorted(near, key=lambda t:t.box[0]))
            if re.fullmatch(r"[-_](?:in|out)\d{0,4}", tail, re.I):
                yield s.label+tail, bounds(p for t in [s, *near] for p in t.points), [s.ref, *[t.ref for t in near]]


def _name_wires(texts, bodies, wires, groups, net_ids, nets):
    """A spatial hint cannot connect separate paths, even for identical signal names."""
    names = defaultdict(list)
    used = {ref for c in bodies for ref in c.refs}
    labels = sum(1 for s in texts if s.ref not in used)
    if labels*(labels+len(wires)) > _MAX_WORK:
        return
    found = list(_wire_names(texts, used))
    fragments = {ref for _, _, refs in found if len(refs) > 1 for ref in refs}
    for label, box, refs in found:
        if len(refs) == 1 and refs[0] in fragments:
            continue
        x1, y1, x2, y2 = box
        distances = {}
        for group, nid in net_ids.items():
            for i in groups[group]:
                a, b = wires[i].a, wires[i].b
                u, v = b[0]-a[0], b[1]-a[1]
                for x, y in ((x1, y1), (x1, y2), (x2, y1), (x2, y2), center(box)):
                    t = min(1., max(0., ((x-a[0])*u+(y-a[1])*v)/(u*u+v*v)))
                    d = hypot(a[0]+t*u-x, a[1]+t*v-y)
                    distances[nid] = min(d, distances.get(nid, 1.e10))
        ranked = sorted((d, nid) for nid, d in distances.items())
        if not ranked:
            continue
        d, nid = ranked[0]
        limit = min(22., (y2-y1)*1.8) if y1 != y2 else 16.
        if d <= limit and (len(ranked) == 1 or ranked[1][0]-d > .25*limit):
            names[nid].append((label, refs))
    for net in nets:
        matches = names.get(net["id"], [])
        if len(matches) == 1:
            label, refs = matches[0]
            net.update(signal=label, signal_evidence=refs, label=label+" · "+net["label"])


def _parallels(components, nets):
    """Only named two-terminal symbols, never workflow boxes or ground references."""
    available = {n["id"] for n in nets if not n["open"] and len(n["terminals"]) >= 2}
    pairs = defaultdict(list)
    for c in components:
        if c["kind"] not in ("capacitor", "resistor", "inductor", "junction_symbol") or len(c["ports"]) != 2:
            continue
        ids = {p["net"] for p in c["ports"]}
        if len(ids) == 2 and ids <= available:
            pairs[tuple(sorted(ids))].append(c)
    return [dict(nets=list(pair), components=[c["id"] for c in attached], labels=[c["label"] for c in attached])
            for pair, attached in pairs.items() if len(attached) > 1]


def _network(scene, kind):
    shapes, w, h = scene.normalized()
    eps = .25 if kind == "pdf" else .045
    wires = _linework(shapes, eps)
    bodies, wires, pins, texts = _parts(shapes, wires, eps, kind == "dxf")
    dots = [s for s in shapes if s.kind == "dot" and max(dimensions(s.box)) < 25]
    groups, touched, degree, crosses = _joins(wires, dots, eps)
    contacts = _contacts(bodies, wires, pins, eps)

    def xy(p):
        return [min(1., max(0., round(x/limit, 7))) for x, limit in zip(p, (w, h))]

    def bbox(b):
        a, c = xy(b[:2]), xy(b[2:])
        return a + [round(c[0]-a[0], 7), round(c[1]-a[1], 7)]

    comps, nets, net_ids, issues = {}, [], {}, []
    for group, members in groups.items():
        terminals, loose, arrows = [], [], []
        for i in members:
            wire = wires[i]
            if wire.arrow:
                arrows.append(wire.arrow)
            for p in (wire.a, wire.b):
                k = contacts.get((i, p))
                if k is not None:
                    if all(idx != k or dist(p, other) > eps for idx, other, _ in terminals):
                        terminals.append((k, p, bool(wire.arrow and p == wire.b)))
                elif (i, p) not in touched:
                    loose.append(p)
        if not terminals:
            continue
        if len(terminals) < 2 and all(bodies[k].kind == "terminal" for k, _, _ in terminals):
            continue
        if len(nets) >= 250 or len(terminals) > 120:
            raise ValueError("候选网络规模过大，请分图检查。")
        nid = net_ids[group] = f"N{len(nets)+1}"
        refs = list(dict.fromkeys([wires[i].ref for i in members]+arrows))
        links, segments = [], [xy(wires[i].a) + xy(wires[i].b) for i in members]
        infer_output = sum(t[2] for t in terminals) == len(terminals)-1 and len(terminals) > 1
        for k, p, inward in terminals:
            body = bodies[k]
            if k not in comps:
                comps[k] = dict(id=f"C{len(comps)+1}", label=body.label, kind=body.kind, bbox=bbox(body.box),
                                ports=[], evidence=list(dict.fromkeys(body.refs)))
            c = comps[k]
            pin = f"{c['id']}.{len(c['ports'])+1}"
            direction = "in" if inward else "out" if infer_output else "unknown"
            c["ports"].append(dict(id=pin, point=xy(p), net=nid, direction=direction))
            links.append(dict(component=c["id"], port=pin, direction=direction, label=c["label"]))
        if loose:
            for p in loose[:8]:
                issues.append(dict(kind="open_end", net=nid, point=xy(p), message="连线端点未接到已识别的器件，请核对箭头、端口或断线。"))
        if len({k for k, _, _ in terminals}) < len(terminals):
            issues.append(dict(kind="loop", net=nid, point=xy(terminals[0][1]),
                               message="同一器件的多个端点落在同一候选网络，请核对旁路。"))
        box = bounds(p for i in members for p in (wires[i].a, wires[i].b))
        label = " / ".join(dict.fromkeys(body["label"] for body in links))[:120]
        nets.append(dict(id=nid, label=label, terminals=links, segments=segments,
                         bbox=bbox(box), evidence=refs, open=bool(loose)))
    junctions, crossings, seen = [], [], set()
    for i, point, style, ref in degree:
        key = i, _key(point, eps)
        if i in net_ids and key not in seen:
            seen.add(key)
            junctions.append(dict(point=xy(point), net=net_ids[i], kind=style, evidence=ref))
    for i, j, point in crosses:
        key = min(i, j), max(i, j), _key(point, eps)
        if i in net_ids and j in net_ids and key not in seen:
            seen.add(key)
            crossings.append(dict(point=xy(point), nets=[net_ids[i], net_ids[j]]))
    _name_wires(texts, bodies, wires, groups, net_ids, nets)
    parallel_groups = _parallels(comps.values(), nets)
    count = sum(len(n["terminals"]) >= 2 for n in nets)
    warnings = ["仅按同页矢量几何推断。未解析的图形、裁剪、遮挡、跨页同名信号和隐含连接需人工复核。",
                "信号流程箭头只表示图示方向。器件端口和分组为待审核候选，不可直接用于电气仿真、接线或投产。"]
    if crossings:
        warnings.append("线段内部相交但未见实心接点，按跨线处理。请核实图例。")
    if any(n.get("signal") for n in nets):
        warnings.append("信号名按邻近文字标注，未据同名信号合并网络。")
    if scene.skipped:
        warnings.append(f"忽略了 {scene.skipped} 个不支持的图形、虚线、图像或越界路径。")
    if not count:
        warnings.append("没有找到连接两个端口的可靠路径。扫描页、波形和位图请先取得矢量原件。")
    status = "candidate" if count else ("unresolved" if wires or bodies else "no_vectors")
    return dict(status=status, aspect=round(w/h, 7), components=list(comps.values()), nets=nets,
                junctions=junctions, crossings=crossings, issues=issues[:100], warnings=warnings,
                parallel_groups=parallel_groups,
                summary=f"{len(comps)} 个器件或功能块 · {len(nets)} 条候选网络 · {len(junctions)} 处分支 · "
                        f"{len(crossings)} 处无点交叉 · {len(issues)} 项待核",
                coordinates="normalized top-left", viewport="page" if kind == "pdf" else "vector_bounds",
                tolerance=[round(eps/w, 8), round(eps/h, 8)])


def analyze(data: bytes, kind: str, page: int = 1) -> dict:
    """Extract same-page candidates. DXF coordinates use independent vector extents, not a preview."""
    scene = read(data, kind, page)
    result = _network(scene, kind)
    ground = kind == "dxf" and any(c["kind"] == "ground" and len(c["evidence"]) == 3 for c in result["components"])
    if ground:
        result["warnings"].append("三条独立横线及中心引线按接地符号识别。参考地需复核，未自动合并多个接地点。")
    return dict(result, page=page, kind=kind, sha256=sha256(data).hexdigest(),
                algorithm="qa-vector-topology/3" if ground else "qa-vector-topology/2")
