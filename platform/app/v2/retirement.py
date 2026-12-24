"""A reviewed leaf replacement creates a new BOM and pins both effective revisions."""
from collections import defaultdict, deque
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from . import models as m

ACTION = "replace_bom_object"


class Replace(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    configuration_id: str = Field(min_length=1, max_length=80)
    expected_revision_id: str = Field(min_length=1, max_length=80)
    replacement_id: str = Field(min_length=1, max_length=80)
    replacement_revision_id: str = Field(min_length=1, max_length=80)
    new_name: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=2000)
    new_serial_number: str | None = Field(default=None, min_length=1, max_length=120)


def usable(obj):
    if obj.lifecycle_status == "deprecated":
        raise HTTPException(409, f"{obj.id} 已废止，只能查阅历史引用")


def editable(configuration):
    if configuration.status != "active":
        raise HTTPException(409, "仅活动配置可修改，已冻结或归档的配置只读")


def _models(session, obj):
    # Walk revision edges, not owner names or the current parent tree. A historical
    # edge does not imply that later revisions of the target still consume it.
    revisions = {
        rid: (cid, owner) for rid, cid, owner in session.execute(
            select(m.ModelContractRevision.id, m.ModelContract.id, m.ModelContract.owner_object_id)
            .join(m.ModelContract, m.ModelContract.id == m.ModelContractRevision.contract_id)
            .join(m.Object, m.Object.id == m.ModelContract.owner_object_id)
            .where(m.Object.project_id == obj.project_id))
    }
    graph = defaultdict(set)
    for src, dst in session.execute(select(
        m.DeliveryEdge.from_contract_revision_id, m.DeliveryEdge.to_contract_revision_id
    )):
        if src in revisions and dst in revisions:
            graph[src].add(dst)
    queue = deque((rid, 0) for rid, (_, owner) in sorted(revisions.items()) if owner == obj.id)
    seen = set()
    results = []
    while queue:
        rid, depth = queue.popleft()
        if rid in seen:
            continue
        seen.add(rid)
        contract, owner = revisions[rid]
        results.append({"contract_id": contract, "revision_id": rid, "owner_object_id": owner,
                        "depth": depth, "requires_review": True})
        queue.extend((dst, depth + 1) for dst in sorted(graph[rid]))
    return results


def impact(session, object_id):
    obj = session.get(m.Object, object_id)
    if not obj:
        raise HTTPException(404, "object not found")
    refs = {}
    for table, field in (
        (m.Requirement, m.Requirement.owner_object_id),
        (m.RequirementAllocation, m.RequirementAllocation.object_id),
        (m.Port, m.Port.object_id), (m.Drawing, m.Drawing.object_id),
        (m.DesignDelivery, m.DesignDelivery.object_id), (m.TestRecipe, m.TestRecipe.object_id),
        (m.SimulationRun, m.SimulationRun.object_id), (m.BenchmarkCase, m.BenchmarkCase.object_id),
        (m.Sample, m.Sample.object_id), (m.MeasurementRun, m.MeasurementRun.object_id),
        (m.CalibrationRecord, m.CalibrationRecord.target_object_id),
    ):
        refs[table.__tablename__] = list(session.scalars(
            select(table.id).where(field == object_id).order_by(table.id)))
    refs["baselines"] = list(session.scalars(select(m.BaselineItem.baseline_id).where(
        m.BaselineItem.entity_type == "object", m.BaselineItem.entity_id == object_id,
    ).distinct().order_by(m.BaselineItem.baseline_id)))
    refs["models"] = _models(session, obj)
    refs["bom"] = [
        {"id": item.id, "configuration_id": item.configuration_id, "status": item.status,
         "configuration_status": status, "parent_id": item.parent_object_id, "child_id": item.child_object_id}
        for item, status in session.execute(select(m.BomItem, m.Configuration.status)
            .join(m.Configuration).where(or_(m.BomItem.parent_object_id == object_id,
                                            m.BomItem.child_object_id == object_id))
            .order_by(m.BomItem.id))
    ]
    return {"object_id": obj.id, "current_revision_id": obj.current_revision_id,
            "lifecycle_status": obj.lifecycle_status, "affected": refs}


def history(session, configuration_id):
    return list(session.scalars(select(m.AuditEvent.metadata_).where(
        m.AuditEvent.action == ACTION, m.AuditEvent.result == "success",
        or_(m.AuditEvent.before_revision == configuration_id, m.AuditEvent.after_revision == configuration_id)
    ).order_by(m.AuditEvent.occurred_at)))


def flagged_revisions(session):
    return {item["revision_id"] for entry in session.scalars(select(m.AuditEvent.metadata_).where(
        m.AuditEvent.action == ACTION, m.AuditEvent.result == "success"
    )) for item in (entry or {}).get("affected", {}).get("models", [])}


def _pin(session, cfg, members, reviewer, when, reason):
    baseline = m.InputBaseline(id="BL-" + uuid4().hex, project_id=cfg.project_id,
        configuration_id=cfg.id, state=cfg.state, status="frozen", frozen_by=reviewer,
        frozen_at=when, note="BOM 换版快照 · " + reason)
    session.add(baseline)
    session.flush()
    for oid, rid in sorted(members.items()):
        session.add(m.BaselineItem(id="BI-" + uuid4().hex, baseline_id=baseline.id,
                    entity_type="object", entity_id=oid, revision_id=rid, role="bom_member"))
    return {"configuration_id": cfg.id, "name": cfg.name, "baseline_id": baseline.id,
            "object_revisions": members}


def retire(session, object_id, data, actor):
    cfg = session.get(m.Configuration, data.configuration_id, with_for_update=True)
    if not cfg:
        raise HTTPException(404, "configuration not found")
    editable(cfg)
    user = session.get(m.Principal, actor.principal_id)
    grants = list(session.scalars(select(m.RoleAssignment).where(
        m.RoleAssignment.principal_id == actor.principal_id)))
    if not user or user.status != "active":
        raise HTTPException(403, "换版需要有效的评审账号")
    if grants and not any(
        g.revoked_at is None and g.role_id in actor.roles.intersection({"admin", "reviewer"})
        and (g.scope == "global" or g.project_id == cfg.project_id) for g in grants
    ):
        raise HTTPException(403, "无对应项目的有效换版权限")
    if object_id == data.replacement_id:
        raise HTTPException(422, "替换对象不能是自身")
    # Acquire the configuration before reading its BOM. A competing replacement
    # must not produce two successor configurations. Any later error rolls back.
    if session.execute(update(m.Configuration).where(
        m.Configuration.id == cfg.id, m.Configuration.status == "active"
    ).values(status="frozen")).rowcount != 1:
        raise HTTPException(409, "配置已换版，请刷新")
    rows = list(session.scalars(select(m.BomItem).where(
        m.BomItem.configuration_id == cfg.id, m.BomItem.status == "active").order_by(m.BomItem.id)))
    previous = [row for row in rows if row.child_object_id == object_id]
    if len(previous) != 1:
        raise HTTPException(409, "换版仅支持该配置中正好一条活动子件引用，多个序列号需单独评审")
    members = {oid for row in rows for oid in (row.parent_object_id, row.child_object_id)}
    if data.replacement_id in members:
        raise HTTPException(409, "替换对象已在当前 BOM 中")
    objects = {o.id: o for o in session.scalars(select(m.Object).where(
        m.Object.id.in_(members | {data.replacement_id})).order_by(m.Object.id).with_for_update())}
    old, new = objects.get(object_id), objects.get(data.replacement_id)
    if not old or not new:
        raise HTTPException(404, "object not found")
    if (old.level, old.kind, old.parent_id) != (new.level, new.kind, new.parent_id):
        raise HTTPException(422, "只能选择同一父对象、层级和类别的替换件")
    if old.current_revision_id != data.expected_revision_id or new.current_revision_id != data.replacement_revision_id:
        raise HTTPException(409, "原件或替换件已换版，请重新核对修订")
    if old.lifecycle_status != "active" or new.lifecycle_status != "active":
        raise HTTPException(409, "原件与替换件都必须为已核准的活动对象")
    if session.scalar(select(m.Object.id).where(
        m.Object.parent_id.in_([old.id, new.id]), m.Object.lifecycle_status != "deprecated").limit(1)):
        raise HTTPException(409, "含子对象，不能作为叶子元件换版")
    if session.scalar(select(m.ObjectRevision.id).where(
        m.ObjectRevision.object_id.in_([old.id, new.id]), m.ObjectRevision.status == "candidate").limit(1)):
        raise HTTPException(409, "存在待评审修订，不能直接换版")
    if len(objects) != len(members) + 1 or any(o.project_id != cfg.project_id for o in objects.values()):
        raise HTTPException(422, "替换件和 BOM 对象必须与配置同属一个项目")
    revisions = dict(session.execute(select(m.ObjectRevision.object_id, m.ObjectRevision.id).where(
        m.ObjectRevision.object_id.in_(objects), m.ObjectRevision.status == "current"
    )).all())
    if any(o.lifecycle_status not in {"active", "frozen"} or not o.current_revision_id
           or revisions.get(o.id) != o.current_revision_id for o in objects.values()):
        raise HTTPException(409, "BOM 有缺失、未审核或废止对象，无法冻结有效修订")
    refs = impact(session, object_id)["affected"]
    for item in refs["bom"]:
        if item["configuration_id"] == cfg.id:
            item["configuration_status"] = "active"  # Snapshot immediately before this transaction.
        if item["status"] == "active" and item["configuration_status"] == "active" and item["id"] != previous[0].id:
            raise HTTPException(409, "原件仍有其他活动 BOM 引用，请评审关联配置")
    if session.scalar(select(m.BomItem.id).join(m.Configuration).where(
        m.BomItem.parent_object_id == new.id, m.BomItem.status == "active",
        m.Configuration.status == "active").limit(1)):
        raise HTTPException(409, "替换件包含活动 BOM 子件")
    if session.execute(update(m.Object).where(m.Object.id == old.id, m.Object.lifecycle_status == "active",
            m.Object.current_revision_id == data.expected_revision_id).values(lifecycle_status="deprecated")).rowcount != 1:
        raise HTTPException(409, "原件状态已变更")
    successor = m.Configuration(id="CFG-" + uuid4().hex, project_id=cfg.project_id,
                                state=cfg.state, name=data.new_name, status="active")
    session.add(successor)
    when = datetime.now(timezone.utc)
    try:
        session.flush()
        before = _pin(session, cfg, {oid: revisions[oid] for oid in sorted(members)}, user.id, when, data.reason)
        after_members = members - {old.id} | {new.id}
        after = _pin(session, successor, {oid: revisions[oid] for oid in sorted(after_members)}, user.id, when, data.reason)
        changes = []
        for row in rows:
            changed = row.child_object_id == old.id
            item = m.BomItem(id="BOM-" + uuid4().hex, configuration_id=successor.id,
                parent_object_id=row.parent_object_id, child_object_id=new.id if changed else row.child_object_id,
                quantity=row.quantity, unit=row.unit, status="active",
                serial_number=data.new_serial_number if changed else row.serial_number)
            session.add(item)
            if changed:
                changes.append({"before_id": row.id, "after_id": item.id, "parent_id": row.parent_object_id,
                    "old_object_id": old.id, "new_object_id": new.id, "quantity": str(row.quantity),
                    "unit": row.unit, "old_serial_number": row.serial_number, "new_serial_number": item.serial_number})
        result = {"before": before, "after": after, "changes": changes, "affected": refs,
                  "reason": data.reason, "actor_id": user.id, "effective_at": when.isoformat()}
        for action, entity, eid, prior, following, details in (
            (ACTION, "configuration", successor.id, cfg.id, successor.id, result),
            ("deprecate_object", "object", old.id, old.current_revision_id, new.current_revision_id,
             {"replacement_id": new.id, "configuration_id": successor.id}),
        ):
            session.add(m.AuditEvent(id="EVT-" + uuid4().hex, occurred_at=when, actor_id=user.id,
                action=action, entity_type=entity, entity_id=eid, before_revision=prior,
                after_revision=following, reason=data.reason, metadata_=details, result="success"))
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "配置名重复或换版数据冲突，未保存任何变更") from exc
    return result
