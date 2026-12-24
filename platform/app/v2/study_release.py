"""Controlled release of an SQ-01 field report. Archiving alone never publishes it."""
from datetime import datetime, timezone
import hashlib
import json
import math
from uuid import uuid4
from zipfile import ZipFile

from fastapi import HTTPException
from sqlalchemy import select, update

from . import models as m, study_archive as studies
from .seed import DUMMY_SHA

PROJECT = studies.PROJECT
KIND = "sq01_field_manifest"
PREFIX = "QFM-"


def access(session, actor, roles=None):
    """Explicit project grants for sign-off. Honour disabled/revoked accounts on reads."""
    user = session.get(m.Principal, actor.principal_id)
    if user is not None and user.status != "active":
        raise HTTPException(403, "账号已停用")
    grants = list(session.scalars(select(m.RoleAssignment).where(
        m.RoleAssignment.principal_id == actor.principal_id)))
    if not roles and not grants:
        return
    valid = {g.role_id for g in grants if g.revoked_at is None and
             (g.scope == "global" or g.project_id == PROJECT)}
    if (not actor.authenticated or not user or actor.principal_id == "USR-SYSTEM"
            or not valid.intersection(actor.roles, roles or actor.roles)):
        raise HTTPException(403, "需有效的 SQ-01 项目授权及对应角色")


def _verify(store, key):
    if not key or key == DUMMY_SHA:
        raise ValueError("占位摘要不能作为发布依据")
    try:
        with store.path_for(key).open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != key:
                raise ValueError("发布原件摘要不符")
    except OSError as exc:
        raise ValueError("发布原件缺失") from exc


def _drawing(s, store, release_id):
    rel = s.get(m.DrawingRelease, release_id)
    if not rel or rel.status != "published" or not rel.approved_by or not rel.approved_at:
        raise ValueError("需选择已签发的本项目图纸")
    d = s.get(m.Drawing, rel.drawing_id)
    rev = s.get(m.DrawingRevision, rel.source_revision_id)
    if (not d or d.project_id != PROJECT or not rev or rev.drawing_id != d.id
            or d.current_revision_id != rev.id or rev.status != "verified"
            or d.object_id not in studies._objects(s)):
        raise ValueError("图源项目、对象或当前修订不符")
    if (not rev.reviewed_by or not rev.reviewed_at or rev.created_by in (rev.reviewed_by, rel.approved_by)
            or "USR-SYSTEM" in (rel.approved_by, rev.reviewed_by)):
        raise ValueError("图源尚缺独立复核或正式签发人")
    baseline = s.get(m.InputBaseline, rel.input_baseline_id)
    if not baseline or baseline.status != "frozen" or baseline.project_id != PROJECT:
        raise ValueError("图纸输入基线未冻结或跨项目")
    config = s.get(m.Configuration, baseline.configuration_id)
    if (not config or config.project_id != PROJECT or config.status == "archived"
            or config.id != s.get(m.Object, d.object_id).configuration_id
            or not s.scalar(select(m.BaselineItem.id).where(
                m.BaselineItem.baseline_id == baseline.id, m.BaselineItem.entity_type == "drawing",
                m.BaselineItem.entity_id == d.id, m.BaselineItem.revision_id == rev.id,
                m.BaselineItem.artifact_sha == rev.artifact_sha))):
        raise ValueError("冻结基线缺少本配置图源的精确修订和文件摘要")
    _verify(store, rev.artifact_sha)
    _verify(store, rel.pdf_artifact_sha)
    with store.path_for(rel.pdf_artifact_sha).open("rb") as src:
        if not src.read(5) == b"%PDF-":
            raise ValueError("图纸 PDF 文件头错误")
    return rel, rev


def _validated(s, store, run_id, release_id):
    run = studies._run(s, run_id, studies.FIELD)
    snap = studies.current(s, store, run)
    src = studies.source(s, store, run_id)
    if src["field_blockers"]:
        raise ValueError("需要真实交付且通过网格复核的场报告")
    link = s.get(m.DependencyEdge, studies._cap_edge(run_id))
    value = s.get(m.ParameterValue, link.target_id) if link and link.status == "active" else None
    if (not value or value.status != "confirmed" or value.condition.get("source_id") != run.id
            or value.condition.get("report_sha256") != snap["report_sha256"]
            or not math.isclose(value.canonical_value or 0, snap["inputs"][studies.CAP], rel_tol=1e-12)):
        raise ValueError("缺少本报告对应的有效已确认电容")
    check = s.scalar(select(m.ReviewRecord).where(
        m.ReviewRecord.entity_type == "parameter_value", m.ReviewRecord.entity_id == value.id,
        m.ReviewRecord.decision == "approve"))
    owner = studies._owner(s, run_id)
    if (not check or not owner or check.reviewer != value.condition["reviewed_by"]
            or check.reviewer in (owner, value.condition["created_by"], "USR-SYSTEM")
            or check.checks.get("report_sha256") != snap["report_sha256"]):
        raise ValueError("缺少独立的提取值审签记录")
    rel, rev = _drawing(s, store, release_id)
    g = snap["geometry"]
    entries = [
        ("simulation_run", run.id, run.input_sha256, snap["artifact_sha256"], "report"),
        ("design_delivery", g["delivery_id"], g["revision_id"], g["gds_sha256"], "gds"),
        ("drawing", rel.drawing_id, rev.id, rev.artifact_sha, "source"),
        ("drawing_release", rel.id, rev.id, rel.pdf_artifact_sha, "pdf"),
        ("parameter_value", value.id, check.id, None, "capacitance"),
    ] + [("object", obj, revision, None, "object") for obj, revision in sorted(snap["objects"].items())]
    return rel.input_baseline_id, entries, {
        "field_owner":owner, "adopted_by":value.condition["created_by"],
        "capacitance_ff":snap["inputs"][studies.CAP], "capacitance_reviewer":check.reviewer,
        "capacitance_note":check.note, "drawing_number":s.get(m.Drawing, rel.drawing_id).number,
        "drawing_approver":rel.approved_by, "drawing_reviewer":rev.reviewed_by,
        "report_sha256":snap["report_sha256"], "gds_file_id":g["file_id"],
        "tool_id":rel.tool_id, "tool_version":rel.tool_version, "cad_job":rel.job_id,
    }


def _manifest(s, identifier):
    manifest = s.get(m.ReleaseManifest, identifier)
    if (not manifest or not identifier.startswith(PREFIX)
            or s.get(m.InputBaseline, manifest.baseline_id).project_id != PROJECT):
        raise ValueError("找不到本项目发布清单")
    return manifest


def _items(s, identifier):
    items = s.scalars(select(m.ReleaseItem).where(m.ReleaseItem.manifest_id == identifier))
    return sorted((i.item_type, i.item_ref_id, i.revision_id, i.artifact_sha, i.role) for i in items)


def _seal(baseline, entries, evidence, author, note):
    return hashlib.sha256(studies._bytes([baseline, sorted(entries), evidence, author, note])).hexdigest()


def _check(s, store, manifest, live=True):
    items = _items(s, manifest.id)
    submission = s.get(m.ReviewRecord, "SUB-"+manifest.id)
    if not submission or submission.entity_id != manifest.id or submission.entity_type != KIND:
        raise ValueError("缺少送审记录")
    evidence = submission.checks["evidence"]
    seal = _seal(manifest.baseline_id, items, evidence, submission.reviewer, manifest.note)
    if submission.checks["sha256"] != seal:
        raise ValueError("清单内容已变化")
    if manifest.status in ("published","withdrawn"):
        sign = s.get(m.ReviewRecord, "SIG-"+manifest.id)
        if (not sign or not manifest.approved_at or sign.reviewer != manifest.approved_by
                or sign.checks.get("sha256") != seal or sign.decision != "approve"
                or sign.entity_id != manifest.id or sign.reviewer == submission.reviewer):
            raise ValueError("缺少有效批准记录")
    paths = {role:ref for _,ref,_,_,role in items}
    if live:
        baseline, expected, now = _validated(s, store, paths["report"], paths["pdf"])
        if _seal(baseline, expected, now, submission.reviewer, manifest.note) != seal:
            raise ValueError("依据已变化，请重新送审")
    else:
        for _,_,_,key,_ in items:
            if key:
                _verify(store,key)
    return seal, submission, items


def submit(s, store, run_id, release_id, author, note, expected):
    baseline, entries, evidence = _validated(s, store, run_id, release_id)
    if evidence["report_sha256"] != expected:
        raise ValueError("所选报告与提交摘要不一致")
    if s.scalar(select(m.ReleaseItem.id).join(m.ReleaseManifest).where(
            m.ReleaseManifest.id.like(PREFIX+"%"), m.ReleaseItem.item_ref_id == run_id,
            m.ReleaseItem.role == "report", m.ReleaseManifest.status.in_(("pending_sign","published")))):
        raise ValueError("这份场报告已送审或发布")
    identifier = PREFIX+uuid4().hex
    seal = _seal(baseline, entries, evidence, author, note)
    s.add(m.ReleaseManifest(id=identifier, baseline_id=baseline, status="pending_sign", note=note))
    s.flush()
    for typ, ref, rev, key, role in entries:
        s.add(m.ReleaseItem(id="QFI-"+uuid4().hex, manifest_id=identifier, item_type=typ,
            item_ref_id=ref, revision_id=rev, artifact_sha=key, role=role))
    s.add(m.ReviewRecord(id="SUB-"+identifier, entity_type=KIND, entity_id=identifier,
        reviewer=author, decision="accept", note=note, checks={"evidence":evidence,"sha256":seal}))
    return {"id":identifier, "status":"pending_sign", "sha256":seal}


def decide(s, store, identifier, actor, action, note, expected):
    manifest = _manifest(s, identifier)
    old = "published" if action == "withdraw" else "pending_sign"
    if manifest.status != old:
        raise ValueError("清单已处理，请刷新")
    sub = s.get(m.ReviewRecord, "SUB-"+identifier)
    if not sub or sub.checks["sha256"] != expected:
        raise ValueError("清单摘要不符")
    changes = {"status":"withdrawn"}
    if action == "publish":
        _check(s, store, manifest)
        if actor in (sub.reviewer, sub.checks["evidence"]["field_owner"], sub.checks["evidence"]["adopted_by"]):
            raise ValueError("须由独立审核人签发")
        changes = {"status":"published", "approved_at":datetime.now(timezone.utc), "approved_by":actor}
    if s.execute(update(m.ReleaseManifest).where(
            m.ReleaseManifest.id == identifier, m.ReleaseManifest.status == old).values(**changes)).rowcount != 1:
        raise ValueError("清单已处理，请刷新")
    s.add(m.ReviewRecord(id=("SIG-" if action=="publish" else "RET-")+identifier, entity_type=KIND,
        entity_id=identifier, decision="approve" if action=="publish" else "return", reviewer=actor,
        note=note, checks={"sha256":expected, "action":action}))
    return {"id":identifier, "status":changes["status"]}


def history(s, store, published=False):
    query = select(m.ReleaseManifest).join(m.InputBaseline).where(
        m.ReleaseManifest.id.like(PREFIX+"%"), m.InputBaseline.project_id == PROJECT)
    if published:
        query = query.where(m.ReleaseManifest.status == "published")
    result = []
    for row in s.scalars(query.order_by(m.ReleaseManifest.created_at.desc())):
        sub = s.get(m.ReviewRecord,"SUB-"+row.id)
        problem = None
        try:
            _check(s, store, row, live=row.status!="withdrawn")
        except ValueError as exc:
            problem = str(exc)
        result.append({"id":row.id, "baseline":row.baseline_id, "status":row.status, "problem":problem,
            "submitted_by":sub.reviewer if sub else None, "approved_by":row.approved_by,
            "note":row.note, "sha256":sub.checks.get("sha256") if sub else None,
            "evidence":sub.checks.get("evidence") if sub else None, "items":_items(s,row.id)})
    return result


def export(s, store, identifier, target):
    manifest = _manifest(s, identifier)
    if manifest.status not in ("published", "withdrawn") or not manifest.approved_at:
        raise ValueError("只有已签发或其后撤回的历史报告有复算包")
    seal, sub, items = _check(s, store, manifest, live=False)
    approvals = list(s.scalars(select(m.ReviewRecord).where(m.ReviewRecord.entity_type==KIND,
        m.ReviewRecord.entity_id==identifier).order_by(m.ReviewRecord.created_at)))
    filenames = {"report":"field.json","gds":"chip.gds","source":"drawing.source","pdf":"drawing.pdf"}
    meta = {"project":PROJECT,"id":identifier,"baseline":manifest.baseline_id, "status":manifest.status,
            "sha256":seal,"items":items, "files":filenames, "evidence":sub.checks["evidence"],
            "review":[{"id":r.id, "actor":r.reviewer,"decision":r.decision, "time":r.created_at.isoformat(),
                       "note":r.note,"action":r.checks.get("action","submit")} for r in approvals],
            "scope":"静电条件计算，未实测标定。按 field.json 的 request、solver、geometry 和矩阵重新计算。"}
    with ZipFile(target,"w") as archive:
        archive.writestr("manifest.json", studies._bytes(meta))
        for _,ref,_,key,role in items:
            if role=="report":
                snap = studies._snapshot(s, studies._run(s,ref,studies.FIELD))
                archive.writestr("input.json", studies._bytes(snap))
            if key:
                archive.write(store.path_for(key), filenames[role])
