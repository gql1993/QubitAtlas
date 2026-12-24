"""Offline geometric connectivity checks for small, explicitly mapped GDS trials.

No automatic inference of a process, junction, port identity or floating metal.
Use from platform/ with python -m scripts.check_layout_network --help.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path
from typing import Annotated, Literal

from klayout import db
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, model_validator

from app.v2.device_solver import digest
from scripts.check_qubit_field import read

Index = Annotated[StrictInt, Field(ge=0, le=65535)]
Layer = tuple[Index, Index]
Name = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[\w.:+-]+$")]
Coordinate = Annotated[StrictFloat, Field(ge=-1.e6, le=1.e6)]


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Metal(Row):
    name: Name
    layers: list[Layer] = Field(min_length=1, max_length=16)
    negative: StrictBool = False


class Via(Row):
    layer: Layer
    levels: tuple[Name, Name]


class Pin(Row):
    name: Name
    net: Name
    level: Name
    xy_um: tuple[Coordinate, Coordinate]


class Network(Row):
    rule_revision: Name
    topcell: Name
    frame_um: tuple[Coordinate, Coordinate, Coordinate, Coordinate]
    metals: list[Metal] = Field(min_length=1, max_length=16)
    vias: list[Via] = Field(default_factory=list, max_length=16)
    pins: list[Pin] = Field(min_length=1, max_length=400)
    min_width_um: StrictFloat = Field(gt=0, le=1.e5)
    min_spacing_um: StrictFloat = Field(gt=0, le=1.e5)
    via_enclosure_um: StrictFloat = Field(ge=0, le=1.e5)
    # Each physical branch may have only one representation.
    lumped: list[Literal["Ct", "Crq", "Cxy"]] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def accepted(self):
        levels = {m.name for m in self.metals}
        layers = [layer for m in self.metals for layer in m.layers] + [v.layer for v in self.vias]
        if len(levels)!=len(self.metals) or len(layers)!=len(set(layers)):
            raise ValueError("Ambiguous layer map")
        if any(set(v.levels)-levels or v.levels[0] == v.levels[1] for v in self.vias):
            raise ValueError("Invalid via pair")
        if len({p.name for p in self.pins}) != len(self.pins) or any(p.level not in levels for p in self.pins):
            raise ValueError("Pin identity or metal unknown")
        x, y, u, v = self.frame_um
        if u<=x or v<=y or len(self.lumped)!=len(set(self.lumped)):
            raise ValueError("Invalid frame or duplicate lumped branch")
        return self


def audit(raw, rules, field=None):
    if not 0 < len(raw) <= 32*1024**2:
        raise ValueError("GDS size outside small trial limit")
    layout = db.Layout()
    layout.read_bytes(raw)
    if len(layout.top_cells()) != 1 or layout.top_cell().name != rules.topcell:
        raise ValueError("Expected one specified TOP")
    unit = layout.dbu
    stream_sha = sha256(raw).hexdigest()
    if not 1.e-6 <= unit <= 1.e3:
        raise ValueError("Unsupported DBU")

    def address(value):
        count = round(value/unit)
        if abs(count)>1_000_000_000:
            raise ValueError("Coordinate out of range")
        return count

    def clearance(value):
        return int(math.ceil(value/unit-1.e-9)) if value else 0

    frame = db.Region(db.Box(*map(address, rules.frame_um)))
    if frame.is_empty():
        raise ValueError("Frame collapsed in DBU")
    expected = {layer for m in rules.metals for layer in m.layers} | {via.layer for via in rules.vias}
    material = {}
    seen = 0
    for index in layout.layer_indices():
        info = layout.get_info(index)
        key = (int(info.layer), int(info.datatype))
        region = db.Region()
        it = layout.top_cell().begin_shapes_rec(index)
        while not it.at_end():
            obj = it.shape()
            if not obj.is_text():
                if key not in expected or obj.polygon is None:
                    raise ValueError(f"Unmapped geometry at layer {key}")
                poly = obj.polygon.transformed(it.trans())
                seen += poly.num_points()
                if seen>50000 or poly.area2()<=0:
                    raise ValueError("Too many vertices or empty polygon")
                region.insert(poly)
            it.next()
        if not region.is_empty():
            if not region.strange_polygon_check().is_empty():
                raise ValueError(f"Invalid polygon on {key}")
            if not (region-frame).is_empty():
                raise ValueError(f"Geometry outside review frame on {key}")
            material[key] = region
    if expected-set(material):
        raise ValueError("Empty mapped layer "+str(sorted(expected-set(material))))

    findings, partitions, islands, parent = [], defaultdict(list), [], []
    def issue(code, name, location=None):
        row = {"code":code, "name":name}
        if location is not None:
            row["bbox_um"] = [x*unit for x in (location.left, location.bottom, location.right, location.top)]
        findings.append(row)

    def root(i):
        while parent[i]!=i:
            i = parent[i]
        return i

    def shapes(region):
        region.min_coherence = True
        merged = region.merged()
        if not 0 < merged.count() <= 500:
            raise ValueError("Expected 1–500 islands per layer")
        return merged

    for metal in rules.metals:
        reg = db.Region()
        for key in metal.layers:
            reg += material[key]
        reg = shapes(frame-reg if metal.negative else reg)
        for rule, pairs in (("min_width",reg.width_check(clearance(rules.min_width_um))),
                            ("min_space",reg.space_check(clearance(rules.min_spacing_um)))):
            if not pairs.is_empty():
                issue(rule,metal.name,pairs.bbox())
        for poly in reg.each():
            n = len(islands)
            partitions[metal.name].append(n)
            parent.append(n)
            islands.append((metal.name,db.Region(poly),poly.holes()))
        for a,b in combinations(partitions[metal.name], 2):
            if not islands[a][1].interacting(islands[b][1]).is_empty():
                issue("ambiguous_point_contact",metal.name,islands[a][1].bbox())

    via_links = []
    for via in rules.vias:
        for polygon in shapes(material[via.layer]).each():
            target = db.Region(polygon)
            guard = target.sized(clearance(rules.via_enclosure_um))
            hits = []
            for level in via.levels:
                covering = [i for i in partitions[level] if (guard-islands[i][1]).is_empty()]
                if len(covering)!=1:
                    issue("via_not_enclosed",level,target.bbox())
                hits.extend(covering)
            if len(hits)==2 and islands[hits[0]][0] != islands[hits[1]][0]:
                parent[root(hits[1])] = root(hits[0])
                via_links.append(hits)

    pin_groups, roots = defaultdict(list), defaultdict(set)
    for pin in rules.pins:
        x,y = map(address,pin.xy_um)
        probe = db.Region(db.Box(x-1,y-1,x+1,y+1))
        ids = [i for i in partitions[pin.level] if (probe-islands[i][1]).is_empty()]
        if len(ids)!=1:
            issue("pin_not_inside",pin.name,probe.bbox())
            continue
        group = root(ids[0])
        pin_groups[group].append(pin)
        roots[pin.net].add(group)
    for net, ids in roots.items():
        if len(ids)>1:
            issue("open",net)
    components = []
    for group in sorted({root(i) for i in range(len(islands))}):
        labels = sorted({p.net for p in pin_groups[group]})
        members = [i for i in range(len(islands)) if root(i)==group]
        if not labels:
            issue("unlabelled_island",str(group),islands[group][1].bbox())
        if len(labels)>1:
            issue("short","+".join(labels),islands[group][1].bbox())
        components.append({"id":group,"nets":labels,"pins":[pin.name for pin in pin_groups[group]],
                           "members":members,"levels":sorted({islands[i][0] for i in members}),
                           "holes":sum(islands[i][2] for i in members)})

    matrix = None
    if field is not None:
        geometry = field["geometry"]
        if geometry["gds_sha256"]!=stream_sha or geometry["topcell"]!=rules.topcell:
            raise ValueError("Field layout digest or TOP mismatch")
        for key, contours in geometry["polygons_um"].items():
            net = key.upper()
            from_report = db.Region()
            for points in contours:
                from_report.insert(db.Polygon([db.Point(*map(address,xy)) for xy in points]))
            extracted = db.Region()
            for i,(_,area,_) in enumerate(islands):
                if root(i) in roots.get(net, ()):
                    extracted += area
            if not (extracted ^ from_report).is_empty():
                issue("matrix_region_mismatch",net)
        if not findings:
            matrix = field["matrix_ff"]
    # Candidate page references, never authoritative assignments.
    links = []
    for name, a, b, pages in (("Crq", "Q1", "R1", [3,4,11]), ("Cxy","Q1","XY",[4,11]),
                             ("Ct","READ","R1",[3,11])):
        order = ["Q1","R1","XY"]
        valid = matrix is not None and a in order and b in order
        if name in rules.lumped and valid:
            issue("double_count",name)
        links.append({"name":name,"candidate_pages":pages,"nets":[a,b],
                      "missing_nets":[key for key in (a,b) if key not in roots],
                      "matrix_indices":[order.index(a),order.index(b)] if valid else None,
                      "mutual_ff":-matrix[order.index(a)][order.index(b)] if valid else None,
                      "external_branch":name in rules.lumped})
    out = {"schema":"sq01-pin-review-v1","gds_sha256":stream_sha,
           "field_sha256":field["sha256"] if field else None,"dbu_um":unit,
           "klayout":db.__version__,"rules":rules.model_dump(mode="json"),
           "components":components,"via_links":via_links,"branches":links,"findings":findings,
           "geometry_status":"review" if findings else "trial_checks_pass",
           "missing_sq01_networks":sorted({"Q1","R1","XY","READ","Z","GROUND"}-roots.keys()),
           "scope":"Synthetic port connectivity and provisional 2D checks only. No process approval or full LVS."}
    return {**out,"sha256":digest(out)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds",type=Path)
    parser.add_argument("rules",type=Path)
    parser.add_argument("--field",type=Path)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    study = audit(args.gds.read_bytes(),Network.model_validate_json(args.rules.read_bytes()),
                  read(args.field) if args.field else None)
    data = json.dumps(study,indent=2,ensure_ascii=False)
    if args.out:
        args.out.write_text(data,encoding="utf8")
        print(study["geometry_status"],study["findings"],study["missing_sq01_networks"])
    else:
        print(data)
    if study["findings"]:
        raise SystemExit(1)
