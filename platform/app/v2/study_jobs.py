"""Durable SQ-01 archive jobs. A supervised child shares only the job DB and store."""
from __future__ import annotations

from datetime import datetime, timezone
from importlib.metadata import version, PackageNotFoundError
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.storage import ArtifactStore
from . import design_analysis, device_solver, field_solver, field_study, models as m, study_archive, study_release
from .auth import get_actor
from .db import create_engine_for_url, make_session_factory
from .device_api import Archive, _writer

TYPE = "study_archive"
CAD_PROFILE_ID = "TOOL-SQ01-CAD-ROUTE-1"
WORKERS = {"sim_engineer", "admin"}
ROOT = Path(__file__).resolve().parents[2]


def now():
    return datetime.now(timezone.utc)


def profiles():
    def package(name):
        try:
            return version(name)
        except PackageNotFoundError:
            return None

    specs = {}
    for kind, name, rev, packages, schema, output in (
        ("field", "SQ01 planar Laplace", field_solver.VERSION,
         ["numpy", "scipy", "scqubits", "klayout", "gdstk"], "FieldRequest", "Maxwell fF, spectrum GHz"),
        ("design", "SQ01 parameter design", design_analysis.VERSION,
         ["numpy", "scipy", "scqubits"], "Study", "design scans GHz, MHz"),
    ):
        environment = {"python": sys.version.split()[0], **{p: package(p) for p in packages}}
        specs[kind] = dict(
            id="TOOL-SQ01-" + kind.upper() + "-" + device_solver.digest([rev, environment])[:16],
            name=name, version=rev + "-" + device_solver.digest(environment)[:12],
            capabilities=[TYPE, kind], input_schema=schema, output_schema=output,
            environment=json.dumps(environment, sort_keys=True),
            license="本地 Python 依赖，按所安装软件的许可使用",
            error_codes=["INPUT_CHANGED", "TOOL_UNAVAILABLE", "STUDY_FAILED", "WORKER_LOST", "TIMEOUT"],
        )
    specs["cad"] = dict(
        id=CAD_PROFILE_ID, name="SQ01 CAD PDF adapter", version="adapter-v1",
        capabilities=["cad_pdf", "dwg", "dxf"], input_schema="drawing_revision", output_schema="PDF",
        environment="PLATFORM_CAD_EXECUTABLE + PLATFORM_CAD_ARGS_JSON",
        license="授权工位待核验，登记仅描述适配接口", error_codes=["CAD_ADAPTER_UNAVAILABLE", "CAD_EXECUTION_FAILED"],
    )
    return specs


def cad_route(session, project_id, tool_id):
    if tool_id or project_id != study_archive.PROJECT:
        return tool_id
    tool = session.get(m.ToolManifest, CAD_PROFILE_ID)
    return tool.id if tool else None


def cad_profile_error(session, job):
    if job.tool_id != CAD_PROFILE_ID:
        return None
    tool = session.get(m.ToolManifest, job.tool_id)
    if (not tool or tool.status != "active" or any(
        getattr(tool, k) != v for k, v in profiles()["cad"].items()
    )):
        return "CAD 适配器合同已停用或变更"
    return None


def register_profiles(session, actor_id):
    result = []
    for spec in profiles().values():
        tool = session.get(m.ToolManifest, spec["id"])
        if not tool:
            if session.scalar(select(m.ToolManifest.id).where(
                m.ToolManifest.name == spec["name"], m.ToolManifest.version == spec["version"]
            )):
                raise HTTPException(409, "同名工具版本存在，需先核验合同")
            tool = m.ToolManifest(**spec, status="active")
            session.add(tool)
            session.add(m.AuditEvent(id="EVT-"+uuid4().hex, actor_id=actor_id, action="register_study_tool",
                                     entity_type="tool_manifest", entity_id=tool.id, result="success"))
        elif any(getattr(tool, k) != v for k, v in spec.items()):
            raise HTTPException(409, "工具登记与当前合同不同，请先核对")
        result.append(tool)
    session.commit()
    return result


def check_actor(session, actor, roles=None):
    study_release.access(session, actor)
    if roles and session.scalar(select(m.RoleAssignment.id).where(
        m.RoleAssignment.principal_id == actor.principal_id).limit(1)):
        study_release.access(session, actor, roles)


def guard(session, request, job, operation):
    if job.type != TYPE:
        return None
    actor = get_actor(request)
    check_actor(session, actor, WORKERS if operation == "execute" else None)
    allowed = "admin" in actor.roles
    if operation == "read":
        allowed |= bool(actor.roles & (WORKERS | {"reviewer"})) or job.requested_by == actor.principal_id
    elif operation == "cancel":
        allowed |= job.requested_by == actor.principal_id
    elif operation == "execute":
        allowed |= bool(actor.roles & WORKERS)
    if not allowed:
        raise HTTPException(403, "没有此研究作业操作权限")
    return actor.principal_id


def _material(session, body):
    kind = "field" if isinstance(body.request, field_study.FieldRequest) else "design"
    spec = profiles()[kind]
    return {"archive": body.model_dump(mode="json"), "objects": study_archive._objects(session),
            "kind": kind, "tool": spec["id"]}


def retry_key(job):
    return "study:retry:" + device_solver.digest(job.id)


def enqueue(session, store, body, actor):
    check_actor(session, actor, {"admin", "architect", "chip_designer", "sim_engineer", "test_engineer"})
    _writer(session, actor)
    material = _material(session, body)
    fingerprint = device_solver.digest(material)
    key = "study:" + device_solver.digest([actor.principal_id, fingerprint])
    # A cancelled attempt is immutable. An explicit resubmission may queue a
    # successor; blocked/failed attempts retain the existing reviewer retry path.
    while existing := session.scalar(select(m.Job).where(m.Job.idempotency_key == key)):
        if existing.type != TYPE or existing.input_sha256 != fingerprint or existing.requested_by != actor.principal_id:
            raise HTTPException(409, "幂等键冲突")
        if existing.status == "cancelled":
            key = "study:" + device_solver.digest([actor.principal_id, fingerprint, existing.id])
            continue
        if existing.status in {"failed", "blocked"}:
            successor = retry_key(existing)
            if session.scalar(select(m.Job.id).where(m.Job.idempotency_key == successor)):
                key = successor
                continue
        if existing.status == "completed":
            run = session.get(m.SimulationRun, existing.parameters["study_id"])
            if not run:
                raise HTTPException(409, "归档记录缺失，无法复用")
            study_archive.current(session, store, run)
        return existing, False
    tool = session.get(m.ToolManifest, material["tool"])
    job = m.Job(
        id="JOB-" + uuid4().hex[:16], project_id=body.project_id, type=TYPE,
        input_sha256=fingerprint, idempotency_key=key, requested_by=actor.principal_id,
        tool_id=tool.id if tool else None, parameters={"phase": "pending", **material}, status="queued",
    )
    session.add(job)
    _event(session, job, actor.principal_id, "queue_study", body.sha256)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        other = session.scalar(select(m.Job).where(m.Job.idempotency_key == key, m.Job.type == TYPE,
            m.Job.requested_by == actor.principal_id, m.Job.input_sha256 == fingerprint))
        if other:
            return other, False
        raise
    return job, True


def _event(session, job, actor_id, action, reason="", result="success"):
    session.add(m.AuditEvent(
        id="EVT-"+uuid4().hex, actor_id=actor_id, action=action,
        entity_type="job", entity_id=job.id, result=result, reason=reason[:1000],
    ))


def _stop(session, job, code, reason):
    blocked = code in {"TOOL_UNAVAILABLE", "INPUT_CHANGED"}
    changed = session.execute(update(m.Job).where(m.Job.id == job.id, m.Job.status == "running").values(
        status="blocked" if blocked else "failed", error_code=code, error_message=reason[:1000], finished_at=now()
    )).rowcount
    if changed:
        _event(session, job, "USR-SYSTEM", "study_blocked" if blocked else "study_failed", code + " " + reason, "failure")
    session.commit()


def _child(config):
    engine = create_engine_for_url(config["database_url"])
    sessions = make_session_factory(engine)
    store = ArtifactStore(Path(config["data_dir"]))
    try:
        with sessions() as session:
            job = session.get(m.Job, config["id"])
            if not job or job.type != TYPE or job.status != "running" or job.parameters.get("phase") != "executing":
                return
            try:
                body = Archive.model_validate(job.parameters["archive"])
                material = _material(session, body)
                if (job.project_id != body.project_id or device_solver.digest(material) != job.input_sha256
                        or job.parameters["tool"] != material["tool"]):
                    raise ValueError("对象修订、工具版本或作业输入已改变，请重新求解")
                spec = profiles()[material["kind"]]
                tool = session.get(m.ToolManifest, spec["id"])
                if ((job.tool_id and not tool) or (tool and (
                    tool.status != "active" or any(getattr(tool, k) != v for k, v in spec.items())
                )) or None in json.loads(spec["environment"]).values()):
                    raise ImportError("tool unavailable")
                principal = session.get(m.Principal, job.requested_by)
                if not principal or principal.status != "active":
                    raise ValueError("原提交账号已停用")
                identifier, created = study_archive.archive(
                    session, store, body.request, body.sha256, job.requested_by, job_id=job.id,
                )
                # The report, audit records, and terminal transition commit
                # together. A cancellation or stale recovery wins by changing
                # the state first, in which case this entire transaction rolls back.
                changed = session.execute(update(m.Job).where(
                    m.Job.id == job.id, m.Job.status == "running"
                ).values(status="completed", finished_at=now(),
                    parameters={**job.parameters, "phase": "done", "study_id": identifier, "created": created}
                )).rowcount
                if not changed:
                    session.rollback()
                    return
                if created:
                    session.add(m.AuditEvent(id="EVT-"+uuid4().hex, actor_id=job.requested_by,
                        action="archive_device_report", entity_type="simulation_run", entity_id=identifier,
                        result="success", reason=body.sha256))
                _event(session, job, job.requested_by, "complete_study", identifier)
                session.commit()
            except Exception as exc:
                session.rollback()
                if isinstance(exc, ImportError):
                    _stop(session, job, "TOOL_UNAVAILABLE", "工具缺失、停用或合同不符，已阻塞")
                elif isinstance(exc, ValueError):
                    _stop(session, job, "INPUT_CHANGED", str(exc))
                else:
                    _stop(session, job, "STUDY_FAILED", "归档失败，已回滚。请核对文件库和运行环境")
    finally:
        engine.dispose()


def execute(session, store, job, worker_id):
    if job.type != TYPE or job.project_id != study_archive.PROJECT:
        raise HTTPException(409, "作业类型或项目不匹配")
    if job.status != "running":
        raise HTTPException(409, "请先领取排队中的研究作业")
    changed = session.execute(update(m.Job).where(
        m.Job.id == job.id, m.Job.status == "running", m.Job.parameters["phase"].as_string() == "pending"
    ).values(heartbeat_at=now(), parameters={**job.parameters, "phase": "executing"})).rowcount
    if not changed:
        raise HTTPException(409, "作业已执行或已停止")
    _event(session, job, worker_id, "execute_study")
    session.commit()
    url = session.get_bind().url
    if url.get_backend_name() == "sqlite":
        if not url.database or url.database == ":memory:":
            _stop(session, job, "TOOL_UNAVAILABLE", "后台归档需要持久化数据库")
            return job
        url = url.set(database=str(Path(url.database).resolve()))
    # The database URL may contain credentials. Send it through a private pipe,
    # not through argv, job payload, event log, or an HTTP response.
    config = {"id": job.id, "database_url": url.render_as_string(hide_password=False),
              "data_dir": str(store.root.resolve().parent)}
    process = None
    try:
        budget = max(1, int(os.getenv("PLATFORM_STUDY_TIMEOUT_SECONDS", "300")))
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "app.v2.study_jobs"], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        process.stdin.write(json.dumps(config).encode())
        process.stdin.close()
        start = tick = time.monotonic()
        while process.poll() is None:
            try:
                process.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                elapsed = time.monotonic()
                if session.scalar(select(m.Job.status).where(m.Job.id == job.id)) != "running":
                    break
                if elapsed - start >= budget:
                    _stop(session, job, "TIMEOUT", "作业超过执行时限")
                    break
                if elapsed - tick >= 10:
                    session.execute(update(m.Job).where(m.Job.id == job.id, m.Job.status == "running")
                                    .values(heartbeat_at=now()))
                    tick = elapsed
                session.commit()
    except (OSError, ValueError):
        _stop(session, job, "TOOL_UNAVAILABLE", "独立求解进程启动失败，请核对环境与超时设置")
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    session.refresh(job)
    if job.status == "running":
        _stop(session, job, "WORKER_LOST", "求解进程异常结束，未提交归档")
        session.refresh(job)
    return job


if __name__ == "__main__":
    _child(json.load(sys.stdin))
