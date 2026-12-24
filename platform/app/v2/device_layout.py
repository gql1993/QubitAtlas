"""Resolve GDS delivery cells and record proposed engineering object associations.

Coordinates are in micrometres relative to the selected cell. A cell definition
can have multiple occurrences in its parent. An association here identifies the
definition and process layer, not an instance or an electrical extraction.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import math
from uuid import uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.storage import ArtifactStore, MAX_UPLOAD_BYTES
from . import models as m
from .device_concept import TOP as CONCEPT_TOP


# Bound work and output separately. Never flatten an entire instance hierarchy.
MAX_CELL_LAYER_PAIRS = 100_000
MAX_POLYGONS = 2_000
MAX_VERTICES = 40_000
MAX_SHAPE_COUNT = 2**31 - 1


def _sources(project_id):
    """A new candidate can coexist with a reviewed revision of the same delivery."""
    file, rev, delivery = m.DeliveryFile, m.DesignDeliveryRevision, m.DesignDelivery
    return (
        select(file, rev, delivery)
        .join(rev, file.delivery_revision_id == rev.id)
        .join(delivery, rev.delivery_id == delivery.id)
        .join(m.Object, m.Object.id == delivery.object_id)
        .join(m.Artifact, m.Artifact.sha256 == file.artifact_sha)
        .where(
            file.role == "gds", delivery.project_id == project_id,
            m.Object.project_id == project_id, m.Artifact.byte_size == file.byte_size,
            or_(
                and_(rev.id == delivery.current_revision_id, rev.status == "verified"),
                and_(rev.id == delivery.candidate_revision_id, rev.status == "candidate"),
            ),
        )
        .order_by(delivery.id, rev.revision_no.desc(), file.id)
    )


def _read(store: ArtifactStore, file: m.DeliveryFile):
    if not 0 < file.byte_size <= MAX_UPLOAD_BYTES:
        raise ValueError("GDS 文件大小无效或超过上传上限")
    try:
        path = store.path_for(file.artifact_sha)
        with path.open("rb") as stream:
            data = stream.read(file.byte_size + 1)
    except (OSError, ValueError) as exc:
        raise ValueError("找不到 GDS 原件或文件摘要无效") from exc
    if len(data) != file.byte_size or hashlib.sha256(data).hexdigest() != file.artifact_sha:
        raise ValueError("GDS 原件与归档 SHA-256 或文件长度不符")
    if data[:4] != b"\x00\x06\x00\x02":
        raise ValueError("未识别到 GDSII 文件头")
    return data


def _load(store, file, rev, delivery):
    """Read the exact verified bytes and index only cells under the designated root."""
    from klayout import db

    data = _read(store, file)
    layout = db.Layout()
    options = db.LoadLayoutOptions()
    options.text_enabled = False  # Label-only layers must not masquerade as masks.
    layout.read_bytes(data, options)
    if layout.cell(CONCEPT_TOP) is not None:
        raise ValueError("A01 是概念补绘，不能作为实物版图或参数提取依据")
    if not math.isfinite(layout.dbu) or layout.dbu <= 0:
        raise ValueError("GDS 数据库单位无效")
    roots = {c.name: c for c in layout.top_cells()}
    name = (rev.topcell or "").strip()
    if not name and len(roots) == 1:
        name = next(iter(roots))
    if name not in roots:
        raise ValueError("请在交付修订中指定 GDS 中实际存在的顶层单元")

    root = roots[name]
    reachable = {root.cell_index(), *root.called_cells()}
    layers = {
        i: (layout.get_info(i).layer, layout.get_info(i).datatype)
        for i in layout.layer_indexes()
    }
    if len(reachable) * max(1, len(layers)) > MAX_CELL_LAYER_PAIRS:
        raise ValueError("单元与图层组合过多，请按模块拆分后预览")
    # Count array repetitions without materializing their geometry. Cells on
    # another top-level branch and empty layers cannot be selected.
    counts = {}
    for index in layout.each_cell_bottom_up():
        if index not in reachable:
            continue
        cell = layout.cell(index)
        if cell.is_ghost_cell():
            raise ValueError("GDS 顶层下存在未定义的引用单元")
        totals = Counter()
        for lid in layers:
            size = cell.shapes(lid).size()
            if size:
                totals[lid] = size
        for inst in cell.each_inst():
            for lid, n in counts[inst.cell_index].items():
                totals[lid] += n * inst.size()
                if totals[lid] > MAX_SHAPE_COUNT:
                    raise ValueError("GDS 阵列展开规模过大，请拆分后预览")
        counts[index] = totals
    if not counts[root.cell_index()]:
        raise ValueError("顶层单元下没有可关联的 GDS 几何图形")

    cell_layers = {
        layout.cell(index).name: [
            {"layer": layer, "datatype": datatype}
            for layer, datatype in sorted(layers[lid] for lid in totals)
        ]
        for index, totals in counts.items() if totals
    }
    info = {
        "file_id": file.id, "filename": file.filename, "sha256": file.artifact_sha,
        "delivery_id": delivery.id, "delivery_name": delivery.name,
        "revision_id": rev.id, "external_revision": rev.external_revision,
        "status": rev.status, "topcell": name, "unit": "µm", "dbu_um": layout.dbu,
        "layers": cell_layers[name], "cell_layers": cell_layers,
        "cells": [name] + sorted(set(cell_layers) - {name}),
    }
    return info, layout, counts


def list_layouts(session: Session, store: ArtifactStore, project_id: str, warnings=None) -> list[dict]:
    """Only selectable sources are listed. Report individual errors to the caller."""
    items = []
    for file, rev, delivery in session.execute(_sources(project_id)):
        try:
            items.append(_load(store, file, rev, delivery)[0])
        except (ValueError, RuntimeError, OverflowError) as exc:
            if warnings is not None:
                detail = str(exc) if isinstance(exc, ValueError) else "GDS 解析失败"
                warnings.append(f"{file.filename} · {detail}")
    return items


def preview(session, store, project_id, file_id, cell, layer, datatype) -> dict:
    """Return a bounded drawing, including child instances in the cell's local frame."""
    if not isinstance(cell, str) or not cell.strip():
        raise ValueError("请选择版图单元")
    if any(type(n) is not int or not 0 <= n <= 65535 for n in (layer, datatype)):
        raise ValueError("图层和数据类型须为 0 到 65535 的整数")
    source = session.execute(_sources(project_id).where(m.DeliveryFile.id == file_id)).first()
    if not source:
        raise ValueError("所选文件不属于本项目的当前或候选 GDS 交付")
    try:
        info, layout, counts = _load(store, *source)
        key = {"layer": layer, "datatype": datatype}
        if key not in info["cell_layers"].get(cell, []):
            raise ValueError("所选单元或层组合未在本次交付的顶层单元下找到几何图形")
        selected = layout.cell(cell)
        lid = layout.find_layer(layer, datatype)
        count = counts[selected.cell_index()][lid]
        # Full extent is independent of the display budget.
        box = selected.dbbox(lid)
        if box.empty() or not all(map(math.isfinite, (box.left, box.bottom, box.right, box.top))):
            raise ValueError("所选版图包围盒无效")
        shapes = selected.begin_shapes_rec(lid)
        polygons, remaining = [], MAX_VERTICES
        while not shapes.at_end() and len(polygons) < MAX_POLYGONS:
            poly = shapes.shape().polygon
            if poly is None or poly.num_points() > remaining:
                break
            projected = poly.transformed(shapes.trans()).to_dtype(layout.dbu)
            vertices = [[p.x, p.y] for p in projected.each_point_hull()]
            if len(vertices) < 3 or projected.area() <= 0:
                raise ValueError("所选图层存在零面积图形，无法可靠预览")
            polygons.append(vertices)
            remaining -= len(vertices)
            shapes.next()
        if not polygons:
            raise ValueError("未能生成有效的版图预览，请检查单元、图层及顶点数量")
    except (RuntimeError, OverflowError) as exc:
        raise ValueError("GDS 解析或几何变换失败") from exc
    return {
        **{k: v for k, v in info.items() if k not in ("cells", "layers", "cell_layers")},
        **key, "cell": cell, "polygon_count": count, "polygons": polygons,
        "truncated": len(polygons) < count,
        "bbox": [[box.left, box.bottom], [box.right, box.top]],
    }


def _active(project_id):
    edge = m.DependencyEdge
    return (
        edge.project_id == project_id, edge.edge_type == "simulation_dependency",
        edge.source_type == "design_delivery", edge.target_type == "object",
        edge.field_scope == "layout_region", edge.status == "active",
    )


def _target(session, project_id, object_id):
    obj = session.scalar(select(m.Object).where(
        m.Object.project_id == project_id, m.Object.id == object_id
    ).with_for_update().execution_options(populate_existing=True))
    if not obj:
        raise ValueError("工程对象不属于本项目")
    return obj


def _current_objects(project_id):
    obj, rev = m.Object, m.ObjectRevision
    return (
        select(obj.id, obj.current_revision_id)
        .join(rev, obj.current_revision_id == rev.id)
        .where(
            obj.project_id == project_id, obj.lifecycle_status != "deprecated",
            rev.object_id == obj.id, rev.status == "current",
        )
    )


def _retire(session, project_id, object_id):
    return session.execute(
        update(m.DependencyEdge)
        .where(*_active(project_id), m.DependencyEdge.target_id == object_id)
        .values(status="retired")
    ).rowcount


def _payload(edge, reason=""):
    return {
        **edge.condition, "edge_id": edge.id, "object_id": edge.target_id,
        "object_revision_id": edge.target_revision, "stale": bool(reason), "reason": reason,
    }


def bind(session, store, project_id, object_id, file_id, cell, layer, datatype, actor_id) -> dict:
    """Record a proposed link. Leave transaction, review and actor audit to the API."""
    candidate = preview(session, store, project_id, file_id, cell, layer, datatype)
    del candidate["polygons"]
    obj = _target(session, project_id, object_id)
    if not session.scalar(_current_objects(project_id).where(m.Object.id == object_id)):
        raise ValueError("器件没有可用的当前修订")
    # A retry must not invalidate values or simulation snapshots that reference
    # an unchanged association. An explicit removal or a new source still does.
    previous = session.scalar(select(m.DependencyEdge).where(
        *_active(project_id), m.DependencyEdge.target_id == object_id,
        m.DependencyEdge.target_revision == obj.current_revision_id,
        m.DependencyEdge.source_id == candidate["delivery_id"],
        m.DependencyEdge.source_revision == candidate["revision_id"],
    ))
    identity = ("file_id", "sha256", "topcell", "cell", "layer", "datatype")
    if previous and all(previous.condition[k] == candidate[k] for k in identity):
        return {**_payload(previous), "status": candidate["status"]}
    _retire(session, project_id, object_id)
    edge = m.DependencyEdge(
        id="LAY-" + uuid4().hex, project_id=project_id,
        source_type="design_delivery", source_id=candidate["delivery_id"],
        source_revision=candidate["revision_id"], target_type="object",
        target_id=object_id, target_revision=obj.current_revision_id,
        edge_type="simulation_dependency", field_scope="layout_region",
        condition=candidate, status="active", created_by=actor_id,
    )
    session.add(edge)
    session.flush()
    return _payload(edge)


def unbind(session, project_id, object_id) -> int:
    _target(session, project_id, object_id)
    return _retire(session, project_id, object_id)


def bindings(session, store, project_id) -> list[dict]:
    """Keep stale associations visible, with their original geometry and revision."""
    edges = session.scalars(
        select(m.DependencyEdge).where(*_active(project_id)).order_by(m.DependencyEdge.target_id)
    ).all()
    if not edges:
        return []
    sources = {row[0].id: row for row in session.execute(_sources(project_id))}
    objects = dict(session.execute(_current_objects(project_id)).all())
    checked = {}
    result = []
    for edge in edges:
        data = edge.condition
        file_id = data["file_id"]
        reason = ""
        if edge.target_id not in objects or edge.target_revision != objects[edge.target_id]:
            reason = "工程对象修订已变化"
        elif file_id not in sources:
            reason = "版图交付修订已失效"
        else:
            file, rev, delivery = sources[file_id]
            if (edge.source_id != delivery.id or edge.source_revision != rev.id
                    or file.artifact_sha != data["sha256"]
                    or (rev.topcell and rev.topcell.strip() != data["topcell"])):
                reason = "版图交付来源、顶层单元或摘要已变化"
            else:
                if file_id not in checked:
                    try:
                        _read(store, file)
                        checked[file_id] = ""
                    except ValueError as exc:
                        checked[file_id] = str(exc)
                reason = checked[file_id]
        item = _payload(edge, reason)
        if not reason:
            item["status"] = rev.status
        result.append(item)
    return result
