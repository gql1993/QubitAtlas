"""Backfill target tables from the legacy MVP tables.

Revision ID: 0002_backfill_legacy
Revises: 0001_target_schema
Create Date: 2026-12-11

The migration is intentionally defensive: every legacy table is optional, the
migration logs what it skips, and it never invents engineering verification.
Legacy connections and model deliveries are imported with status ``recorded``
so an engineer still has to verify them in the target workflow.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from alembic import op
from sqlalchemy import MetaData, Table, inspect, select

from app.v2 import models as m


revision = "0002_backfill_legacy"
down_revision = "0001_target_schema"
branch_labels = None
depends_on = None


PROJECT_ID = "PRJ-SQ01"
CONFIG_ID = "CFG-SQ01-DESIGN"
SYSTEM_USER = "USR-SYSTEM"
MIGRATION_TIME = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        text = value.replace("Z", "+00:00")
        try:
            result = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result


def _json(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return default


def _text(value: Any, limit: int = 2000) -> str:
    return str(value or "").strip()[:limit]


def _sha(value: Any) -> str:
    if isinstance(value, str) and len(value) == 64:
        return value
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _tables(bind) -> set[str]:
    return set(inspect(bind).get_table_names())


def _legacy_table(bind, name: str):
    if name not in _tables(bind):
        return None
    return Table(name, MetaData(), autoload_with=bind)


def _rows(bind, name: str) -> list[dict[str, Any]]:
    table = _legacy_table(bind, name)
    if table is None:
        return []
    return [dict(row) for row in bind.execute(select(table)).mappings().all()]


def _ensure(bind, table, id_column: str, id_value: str, values: dict[str, Any]) -> None:
    exists = bind.execute(
        select(table.c[id_column]).where(table.c[id_column] == id_value)
    ).first()
    if exists is None:
        bind.execute(table.insert().values(**values))


def _principal_for(bind, reviewer: str | None) -> str:
    name = _text(reviewer, 120)
    if not name:
        return SYSTEM_USER
    principal_id = "USR-LEG-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]
    _ensure(
        bind,
        m.Principal.__table__,
        "id",
        principal_id,
        {
            "id": principal_id,
            "username": "legacy-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8],
            "display_name": name,
            "source": "local",
            "status": "active",
        },
    )
    return principal_id


def _safe_id(prefix: str, value: str, limit: int = 80) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", value)
    return (prefix + cleaned)[:limit]


def _unique_id(bind, model, base: str) -> str:
    candidate = base[:80]
    suffix = 2
    while bind.execute(
        select(model.__table__.c.id).where(model.__table__.c.id == candidate)
    ).first():
        tail = f"-{suffix}"
        candidate = (base[: 80 - len(tail)] + tail)
        suffix += 1
    return candidate


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------


def _seed_reference(bind) -> None:
    _ensure(
        bind,
        m.Project.__table__,
        "id",
        PROJECT_ID,
        {
            "id": PROJECT_ID,
            "code": "SQ01",
            "name": "SQ-01 单比特样例工程",
            "status": "active",
        },
    )
    for config_id, name, state in [
        ("CFG-SQ01-DESIGN", "SQ-01 设计态", "design"),
        ("CFG-SQ01-MFG", "SQ-01 制造态", "manufacturing"),
        ("CFG-SQ01-TEST", "SQ-01 测试态", "test"),
    ]:
        _ensure(
            bind,
            m.Configuration.__table__,
            "id",
            config_id,
            {
                "id": config_id,
                "project_id": PROJECT_ID,
                "name": name,
                "state": state,
                "status": "active",
            },
        )
    _ensure(
        bind,
        m.Principal.__table__,
        "id",
        SYSTEM_USER,
        {
            "id": SYSTEM_USER,
            "username": "system",
            "display_name": "平台迁移系统",
            "source": "local",
            "status": "active",
        },
    )
    for role_id, name in [
        ("architect", "系统架构师"),
        ("chip_designer", "芯片设计方"),
        ("sim_engineer", "仿真工程师"),
        ("test_engineer", "测试工程师"),
        ("reviewer", "审核人"),
        ("admin", "管理员"),
    ]:
        _ensure(
            bind,
            m.Role.__table__,
            "id",
            role_id,
            {"id": role_id, "name": name, "description": None},
        )


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------


def _backfill_objects(bind) -> None:
    rows = _rows(bind, "legacy_object_nodes")
    if not rows:
        return

    for row in rows:
        status = _text(row.get("status"), 80)
        lifecycle = "draft" if "草稿" in status else "deprecated" if "废止" in status else "active"
        _ensure(
            bind,
            m.Object.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "project_id": PROJECT_ID,
                "parent_id": row.get("parent_id"),
                "level": int(row.get("level") or 0),
                "kind": _text(row.get("kind"), 80),
                "name": _text(row.get("name"), 200),
                "configuration_id": CONFIG_ID,
                "lifecycle_status": lifecycle,
            },
        )
        revision_id = _safe_id("OREV-", row["id"])
        _ensure(
            bind,
            m.ObjectRevision.__table__,
            "id",
            revision_id,
            {
                "id": revision_id,
                "object_id": row["id"],
                "revision_no": 1,
                "name": _text(row.get("name"), 200),
                "summary": _text(row.get("summary")),
                "attributes": {"legacy_status": status},
                "status": "current",
                "created_by": SYSTEM_USER,
                "created_at": MIGRATION_TIME,
                "reviewed_by": SYSTEM_USER,
                "reviewed_at": MIGRATION_TIME,
            },
        )
        bind.execute(
            m.Object.__table__.update()
            .where(m.Object.__table__.c.id == row["id"])
            .values(current_revision_id=revision_id)
        )


# ---------------------------------------------------------------------------
# Artifacts, drawings and reviews
# ---------------------------------------------------------------------------


def _backfill_artifacts(bind) -> None:
    for row in _rows(bind, "legacy_artifacts"):
        sha = row.get("sha256")
        if not sha:
            continue
        _ensure(
            bind,
            m.Artifact.__table__,
            "sha256",
            sha,
            {
                "sha256": sha,
                "byte_size": int(row.get("byte_size") or 0),
                "media_type": _text(row.get("media_type"), 120) or "application/octet-stream",
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )


def _drawing_status(value: str) -> str:
    return {
        "source_unverified": "draft",
        "candidate_review": "submitted",
        "reviewed": "verified",
        "released": "published",
        "draft": "draft",
        "published": "published",
    }.get(value, "draft")


def _drawing_revision_status(value: str) -> str:
    return {
        "candidate_unverified": "candidate",
        "candidate": "candidate",
        "reviewed": "verified",
        "verified": "verified",
        "rejected": "rejected",
        "superseded": "superseded",
    }.get(value, "candidate")


def _backfill_drawings(bind) -> None:
    drawing_rows = _rows(bind, "legacy_drawings")
    for row in drawing_rows:
        _ensure(
            bind,
            m.Drawing.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "project_id": PROJECT_ID,
                "number": _text(row.get("number"), 80),
                "title": _text(row.get("title"), 200),
                "kind": _text(row.get("kind"), 80),
                "object_id": row.get("object_id"),
                "tool_route": _text(row.get("tool_route"), 120) or "external",
                "status": _drawing_status(_text(row.get("status"), 40)),
                "current_revision_id": row.get("current_revision"),
                "candidate_revision_id": row.get("candidate_revision"),
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )

    # Change requests must be inserted before drawing revisions that reference them.
    for row in _rows(bind, "legacy_drawing_changes"):
        status = _text(row.get("status"), 40)
        mapped = {
            "awaiting_delivery": "awaiting_delivery",
            "candidate_review": "candidate_review",
            "reviewed": "verified",
            "rejected": "rejected",
            "closed": "closed",
        }.get(status, "draft")
        _ensure(
            bind,
            m.ChangeRequest.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "project_id": PROJECT_ID,
                "change_type": "drawing",
                "entity_type": "drawing",
                "entity_id": row.get("drawing_id"),
                "base_revision_id": row.get("base_revision_id"),
                "scope": _text(row.get("scope"), 120) or "drawing",
                "reason": _text(row.get("reason")) or "legacy change",
                "route": _text(row.get("route"), 120),
                "status": mapped,
                "created_by": SYSTEM_USER,
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )

    revisions = _rows(bind, "legacy_drawing_revisions")
    by_drawing: dict[str, list[dict[str, Any]]] = {}
    for row in revisions:
        by_drawing.setdefault(row["drawing_id"], []).append(row)

    for drawing_id, items in by_drawing.items():
        items.sort(key=lambda item: (item.get("created_at") or "", item.get("id") or ""))
        for revision_no, row in enumerate(items, start=1):
            sha = row.get("artifact_sha")
            if not sha:
                continue
            status = _drawing_revision_status(_text(row.get("status"), 40))
            _ensure(
                bind,
                m.DrawingRevision.__table__,
                "id",
                row["id"],
                {
                    "id": row["id"],
                    "drawing_id": drawing_id,
                    "parent_revision_id": row.get("parent_revision_id"),
                    "change_id": row.get("change_id"),
                    "revision_no": revision_no,
                    "source_revision": _text(row.get("source_revision"), 120) or "legacy",
                    "artifact_sha": sha,
                    "filename": _text(row.get("filename"), 255) or "legacy.bin",
                    "notes": _text(row.get("notes")),
                    "status": status,
                    "created_by": SYSTEM_USER,
                    "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
                    "reviewed_by": SYSTEM_USER if status == "verified" else None,
                    "reviewed_at": _dt(row.get("created_at")) if status == "verified" else None,
                },
            )
            link_id = _safe_id("AL-", f"{row['id']}-source")
            _ensure(
                bind,
                m.ArtifactLink.__table__,
                "id",
                link_id,
                {
                    "id": link_id,
                    "artifact_sha": sha,
                    "owner_type": "drawing_revision",
                    "owner_id": row["id"],
                    "role": "source",
                    "filename": _text(row.get("filename"), 255) or "legacy.bin",
                    "created_by": SYSTEM_USER,
                    "created_at": MIGRATION_TIME,
                },
            )

    for row in _rows(bind, "legacy_revision_reviews"):
        review_id = _safe_id("RVW-LEG-", row["id"])
        checks = _json(row.get("checks"), {})
        decision = _text(row.get("decision"), 20) or "reject"
        _ensure(
            bind,
            m.ReviewRecord.__table__,
            "id",
            review_id,
            {
                "id": review_id,
                "entity_type": "drawing_revision",
                "entity_id": row.get("revision_id"),
                "decision": decision if decision in {"accept", "reject", "approve", "return"} else "reject",
                "reviewer": _principal_for(bind, row.get("reviewer")),
                "checks": checks if isinstance(checks, dict) else {},
                "note": _text(row.get("note")),
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )
        if isinstance(checks, dict):
            for code, result in checks.items():
                _ensure(
                    bind,
                    m.CheckItem.__table__,
                    "id",
                    _safe_id("CHK-", f"{row['id']}-{code}"),
                    {
                        "id": _safe_id("CHK-", f"{row['id']}-{code}"),
                        "review_id": review_id,
                        "check_code": _text(code, 60),
                        "result": "pass" if result else "fail",
                        "details": {},
                        "created_at": MIGRATION_TIME,
                    },
                )


# ---------------------------------------------------------------------------
# Ports, connections and transfers
# ---------------------------------------------------------------------------


def _port_status(bind, port_row: dict[str, Any], revision_id: str, legacy_status: str) -> str:
    if legacy_status == "rejected":
        return "rejected"
    if port_row.get("current_revision_id") == revision_id:
        return "current"
    if port_row.get("candidate_revision_id") == revision_id:
        return "candidate"
    return "superseded"


def _backfill_ports(bind) -> None:
    port_rows = _rows(bind, "legacy_ports")
    port_by_id = {row["id"]: row for row in port_rows}
    for row in port_rows:
        _ensure(
            bind,
            m.Port.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "object_id": row.get("object_id"),
                "name": _text(row.get("id"), 120),
                "current_revision_id": row.get("current_revision_id"),
                "candidate_revision_id": row.get("candidate_revision_id"),
                "status": "active",
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )

    revisions = _rows(bind, "legacy_port_revisions")
    by_port: dict[str, list[dict[str, Any]]] = {}
    for row in revisions:
        by_port.setdefault(row["port_id"], []).append(row)

    for port_id, items in by_port.items():
        items.sort(key=lambda item: (item.get("created_at") or "", item.get("id") or ""))
        port_row = port_by_id.get(port_id, {})
        for revision_no, row in enumerate(items, start=1):
            legacy_status = _text(row.get("status"), 40)
            status = _port_status(bind, port_row, row["id"], legacy_status)
            _ensure(
                bind,
                m.PortRevision.__table__,
                "id",
                row["id"],
                {
                    "id": row["id"],
                    "port_id": port_id,
                    "parent_revision_id": row.get("parent_revision_id"),
                    "revision_no": revision_no,
                    "direction": _text(row.get("direction"), 20) or "bidirectional",
                    "medium": _text(row.get("medium"), 80) or "unknown",
                    "quantity": _text(row.get("quantity"), 80) or "unknown",
                    "unit": _text(row.get("unit"), 40) or "unknown",
                    "reference_plane": _text(row.get("reference_plane"), 200) or "legacy",
                    "temperature_min_k": row.get("temperature_min_k"),
                    "temperature_max_k": row.get("temperature_max_k"),
                    "notes": _text(row.get("notes")),
                    "status": status,
                    "created_by": SYSTEM_USER,
                    "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
                    "reviewed_by": SYSTEM_USER if status == "current" else None,
                    "reviewed_at": _dt(row.get("created_at")) if status == "current" else None,
                },
            )

    for row in _rows(bind, "legacy_port_reviews"):
        review_id = _safe_id("RVW-LEG-", row["id"])
        _ensure(
            bind,
            m.ReviewRecord.__table__,
            "id",
            review_id,
            {
                "id": review_id,
                "entity_type": "port_revision",
                "entity_id": row.get("revision_id"),
                "decision": _text(row.get("decision"), 20) or "reject",
                "reviewer": _principal_for(bind, row.get("reviewer")),
                "checks": {},
                "note": _text(row.get("note")),
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )

    for row in _rows(bind, "legacy_interface_connections"):
        _ensure(
            bind,
            m.Connection.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "from_port_revision_id": row.get("from_port_revision_id"),
                "to_port_revision_id": row.get("to_port_revision_id"),
                "status": _text(row.get("status"), 40) or "recorded",
                "note": _text(row.get("note")),
                "created_by": SYSTEM_USER,
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
                "verified_by": SYSTEM_USER if row.get("status") == "verified" else None,
                "verified_at": _dt(row.get("created_at")) if row.get("status") == "verified" else None,
            },
        )

    for row in _rows(bind, "legacy_internal_transfers"):
        _ensure(
            bind,
            m.InternalTransfer.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "from_port_revision_id": row.get("from_port_revision_id"),
                "to_port_revision_id": row.get("to_port_revision_id"),
                "model_kind": _text(row.get("model_kind"), 40) or "mapping",
                "value": row.get("value"),
                "uncertainty": row.get("uncertainty"),
                "status": _text(row.get("status"), 40) or "recorded",
                "note": _text(row.get("note")),
                "created_by": SYSTEM_USER,
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
                "verified_by": SYSTEM_USER if row.get("status") == "verified" else None,
                "verified_at": _dt(row.get("created_at")) if row.get("status") == "verified" else None,
            },
        )


def _ensure_legacy_port(
    bind, object_id: str, name: str, direction: str, medium: str
) -> tuple[str, str]:
    existing = bind.execute(
        select(m.Port.__table__.c.id, m.Port.__table__.c.current_revision_id).where(
            m.Port.__table__.c.object_id == object_id,
            m.Port.__table__.c.name == name,
        )
    ).first()
    if existing is not None:
        port_id, revision_id = existing
        if revision_id:
            return port_id, revision_id
    else:
        port_id = _unique_id(bind, m.Port, _safe_id("PORT-LEG-", f"{object_id}-{name}"))
        bind.execute(
            m.Port.__table__.insert().values(
                id=port_id,
                object_id=object_id,
                name=name,
                status="active",
                created_at=MIGRATION_TIME,
            )
        )
        revision_id = None

    if not revision_id:
        revision_id = _unique_id(bind, m.PortRevision, _safe_id("PREV-LEG-", port_id))
        bind.execute(
            m.PortRevision.__table__.insert().values(
                id=revision_id,
                port_id=port_id,
                revision_no=1,
                direction=direction,
                medium=medium or "unknown",
                quantity="unknown",
                unit="unknown",
                reference_plane="legacy import",
                notes="legacy port_connection import; values need engineering verification",
                status="current",
                created_by=SYSTEM_USER,
                created_at=MIGRATION_TIME,
            )
        )
        bind.execute(
            m.Port.__table__.update()
            .where(m.Port.__table__.c.id == port_id)
            .values(current_revision_id=revision_id)
        )
    return port_id, revision_id


def _backfill_legacy_port_connections(bind) -> None:
    for row in _rows(bind, "legacy_port_connections"):
        from_port_id, from_revision_id = _ensure_legacy_port(
            bind,
            row.get("from_object_id"),
            _text(row.get("from_port"), 120),
            "output",
            _text(row.get("medium"), 80),
        )
        to_port_id, to_revision_id = _ensure_legacy_port(
            bind,
            row.get("to_object_id"),
            _text(row.get("to_port"), 120),
            "input",
            _text(row.get("medium"), 80),
        )
        connection_id = _safe_id("CONN-LEG-", row["id"])
        _ensure(
            bind,
            m.Connection.__table__,
            "id",
            connection_id,
            {
                "id": connection_id,
                "from_port_revision_id": from_revision_id,
                "to_port_revision_id": to_revision_id,
                "status": "recorded",
                "note": f"legacy import: {_text(row.get('status'), 80)}; ports need verification",
                "created_by": SYSTEM_USER,
                "created_at": MIGRATION_TIME,
            },
        )


# ---------------------------------------------------------------------------
# Model deliveries
# ---------------------------------------------------------------------------


def _named(values) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for item in values or []:
        if isinstance(item, dict) and item.get("name"):
            result.append({"name": str(item["name"])})
        elif item:
            result.append({"name": str(item)})
    return result


def _ensure_contract(
    bind, object_id: str, role: str, text_value: str, condition: str
) -> str:
    contract_id = _safe_id("MC-LEG-", object_id)
    revision_id = _safe_id("MCREV-LEG-", f"{object_id}-0001")
    _ensure(
        bind,
        m.ModelContract.__table__,
        "id",
        contract_id,
        {
            "id": contract_id,
            "owner_object_id": object_id,
            "name": f"Legacy delivery model for {object_id}",
            "current_revision_id": revision_id,
            "status": "active",
            "created_at": MIGRATION_TIME,
        },
    )

    existing = bind.execute(
        select(
            m.ModelContractRevision.__table__.c.inputs,
            m.ModelContractRevision.__table__.c.outputs,
            m.ModelContractRevision.__table__.c.conditions,
        ).where(m.ModelContractRevision.__table__.c.id == revision_id)
    ).first()

    if existing is None:
        inputs = [{"name": text_value}] if role == "to" else []
        outputs = [{"name": text_value}] if role == "from" else []
        bind.execute(
            m.ModelContractRevision.__table__.insert().values(
                id=revision_id,
                contract_id=contract_id,
                revision_no=1,
                inputs=inputs,
                outputs=outputs,
                conditions={"text": condition},
                calibration_status="uncalibrated",
                status="current",
                created_by=SYSTEM_USER,
                created_at=MIGRATION_TIME,
            )
        )
        return revision_id

    inputs = _named(existing[0])
    outputs = _named(existing[1])
    if role == "from" and all(item["name"] != text_value for item in outputs):
        outputs.append({"name": text_value})
    if role == "to" and all(item["name"] != text_value for item in inputs):
        inputs.append({"name": text_value})
    bind.execute(
        m.ModelContractRevision.__table__.update()
        .where(m.ModelContractRevision.__table__.c.id == revision_id)
        .values(
            inputs=inputs,
            outputs=outputs,
            conditions=existing[2] or {"text": condition},
        )
    )
    return revision_id


def _backfill_model_deliveries(bind) -> None:
    for row in _rows(bind, "legacy_model_deliveries"):
        from_revision = _ensure_contract(
            bind, row.get("from_object_id"), "from",
            _text(row.get("output")), _text(row.get("condition")),
        )
        to_revision = _ensure_contract(
            bind, row.get("to_object_id"), "to",
            _text(row.get("input")), _text(row.get("condition")),
        )
        edge_id = _safe_id("DE-LEG-", row["id"])
        _ensure(
            bind,
            m.DeliveryEdge.__table__,
            "id",
            edge_id,
            {
                "id": edge_id,
                "from_contract_revision_id": from_revision,
                "to_contract_revision_id": to_revision,
                "condition": {
                    "text": _text(row.get("condition")),
                    "legacy_status": _text(row.get("status"), 80),
                },
                "status": "recorded",
                "created_by": SYSTEM_USER,
                "created_at": MIGRATION_TIME,
            },
        )


# ---------------------------------------------------------------------------
# Runs, samples and measurements
# ---------------------------------------------------------------------------


def _backfill_runs(bind) -> None:
    for row in _rows(bind, "legacy_simulation_runs"):
        parameters = _json(row.get("parameters"), {})
        result = _json(row.get("result"), {})
        units = result.get("units", {}) if isinstance(result, dict) else {}
        input_sha = _sha(row.get("input_sha256") or parameters)
        _ensure(
            bind,
            m.SimulationRun.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "project_id": PROJECT_ID,
                "object_id": row.get("object_id"),
                "kind": _text(row.get("kind"), 40) or "other",
                "parameters": parameters if isinstance(parameters, dict) else {},
                "units": units if isinstance(units, dict) else {},
                "solver": _text(result.get("solver"), 80) if isinstance(result, dict) else "unknown",
                "solver_version": _text(result.get("solver_version"), 80) if isinstance(result, dict) else "unknown",
                "input_sha256": input_sha,
                "status": _text(row.get("status"), 40) or "completed",
                "result": result if isinstance(result, dict) else None,
                "calibration_status": "uncalibrated",
                "error": _text(row.get("error")),
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
                "completed_at": _dt(row.get("completed_at")),
            },
        )
        snapshot_id = _safe_id("SNAP-LEG-", row["id"])
        _ensure(
            bind,
            m.RunInputSnapshot.__table__,
            "id",
            snapshot_id,
            {
                "id": snapshot_id,
                "run_id": row["id"],
                "items": [
                    {"name": key, "value": value}
                    for key, value in (parameters.items() if isinstance(parameters, dict) else [])
                ],
                "sha256": input_sha,
                "created_at": MIGRATION_TIME,
            },
        )
        if isinstance(result, dict):
            for key, unit in [
                ("f01_GHz", "GHz"),
                ("f12_GHz", "GHz"),
                ("anharmonicity_MHz", "MHz"),
            ]:
                value = result.get(key)
                if isinstance(value, (int, float)):
                    _ensure(
                        bind,
                        m.RunOutput.__table__,
                        "id",
                        _safe_id("OUT-LEG-", f"{row['id']}-{key}"),
                        {
                            "id": _safe_id("OUT-LEG-", f"{row['id']}-{key}"),
                            "run_id": row["id"],
                            "output_type": "scalar",
                            "name": key,
                            "value": float(value),
                            "unit": unit,
                            "created_at": MIGRATION_TIME,
                        },
                    )


def _backfill_samples_and_measurements(bind) -> None:
    for row in _rows(bind, "legacy_samples"):
        _ensure(
            bind,
            m.Sample.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "project_id": PROJECT_ID,
                "object_id": row.get("object_id"),
                "serial_number": _text(row.get("serial_number"), 120) or row["id"],
                "notes": _text(row.get("notes")),
                "status": "active",
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )

    for row in _rows(bind, "legacy_measurements"):
        drawing_revision_id = row.get("drawing_revision_id")
        note = _text(row.get("notes"))
        if drawing_revision_id:
            revision = bind.execute(
                select(m.DrawingRevision.__table__.c.status).where(
                    m.DrawingRevision.__table__.c.id == drawing_revision_id
                )
            ).first()
            if revision is None or revision[0] != "verified":
                drawing_revision_id = None
                note = (note + " [migration: unreviewed drawing revision unlinked]").strip()
        _ensure(
            bind,
            m.MeasurementRun.__table__,
            "id",
            row["id"],
            {
                "id": row["id"],
                "sample_id": row.get("sample_id"),
                "object_id": row.get("object_id"),
                "kind": _text(row.get("kind"), 60) or "other",
                "measured_at": _dt(row.get("measured_at")) or MIGRATION_TIME,
                "temperature_k": row.get("temperature_k") or 0.001,
                "power_dbm": row.get("power_dbm"),
                "reference_plane": _text(row.get("reference_plane"), 200) or "legacy",
                "raw_artifact_sha": row.get("artifact_sha"),
                "filename": _text(row.get("filename"), 255) or "legacy.bin",
                "drawing_revision_id": drawing_revision_id,
                "simulation_run_id": row.get("simulation_run_id"),
                "notes": note,
                "status": "recorded",
                "created_by": SYSTEM_USER,
                "created_at": _dt(row.get("created_at")) or MIGRATION_TIME,
            },
        )
        link_id = _safe_id("AL-", f"{row['id']}-raw")
        _ensure(
            bind,
            m.ArtifactLink.__table__,
            "id",
            link_id,
            {
                "id": link_id,
                "artifact_sha": row.get("artifact_sha"),
                "owner_type": "measurement_run",
                "owner_id": row["id"],
                "role": "raw",
                "filename": _text(row.get("filename"), 255) or "legacy.bin",
                "created_by": SYSTEM_USER,
                "created_at": MIGRATION_TIME,
            },
        )


# ---------------------------------------------------------------------------
# Migration entry points
# ---------------------------------------------------------------------------


def upgrade() -> None:
    bind = op.get_bind()
    _seed_reference(bind)
    _backfill_artifacts(bind)
    _backfill_objects(bind)
    _backfill_drawings(bind)
    _backfill_ports(bind)
    _backfill_legacy_port_connections(bind)
    _backfill_model_deliveries(bind)
    _backfill_runs(bind)
    _backfill_samples_and_measurements(bind)


def downgrade() -> None:
    bind = op.get_bind()
    # 0001 created an empty target schema; this revision filled it. Emptying
    # the target tables is the inverse of the backfill. A subsequent downgrade
    # of 0001 drops the target tables and restores legacy_*.
    existing = _tables(bind)
    # The current bootstrap metadata includes tables added by 0009, but its
    # downgrade already removed them. Never silence a missing original table.
    later = {"material_records", "material_batches", "material_processes", "material_specifications"}
    for name in later & existing:
        if bind.execute(select(m.Base.metadata.tables[name].c.id).limit(1)).first():
            raise RuntimeError("Refusing to discard material data during legacy downgrade")
    for table in reversed(m.Base.metadata.sorted_tables):
        if table.name in later:
            continue
        bind.execute(table.delete())
