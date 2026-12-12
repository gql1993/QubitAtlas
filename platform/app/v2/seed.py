"""Seed the SQ-01 golden-case fixture into the target schema."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from . import models as m


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURE = ROOT / "design" / "fixtures" / "sq01-golden-cases.json"
SYSTEM_USER = "USR-SYSTEM"
DUMMY_SHA = "a" * 64
DEFAULT_MEASURED_AT = datetime(2026, 12, 9, 2, 30, tzinfo=timezone.utc)


def load_fixture(path: str | Path | None = None) -> dict[str, Any]:
    fixture_path = Path(path) if path else DEFAULT_FIXTURE
    with fixture_path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _add_principal(session: Session, principal_id: str, username: str, name: str) -> None:
    if session.get(m.Principal, principal_id) is None:
        session.add(
            m.Principal(
                id=principal_id,
                username=username,
                display_name=name,
                source="local",
                status="active",
            )
        )


def ensure_reference(session: Session) -> None:
    """Insert the minimum project/configuration/identity reference data."""

    _add_principal(session, SYSTEM_USER, "system", "平台系统")
    if session.get(m.Project, "PRJ-SQ01") is None:
        session.add(
            m.Project(
                id="PRJ-SQ01",
                code="SQ01",
                name="SQ-01 单比特样例工程",
                status="active",
            )
        )
    for config_id, name, state in [
        ("CFG-SQ01-DESIGN", "SQ-01 设计态", "design"),
        ("CFG-SQ01-MFG", "SQ-01 制造态", "manufacturing"),
        ("CFG-SQ01-TEST", "SQ-01 测试态", "test"),
    ]:
        if session.get(m.Configuration, config_id) is None:
            session.add(
                m.Configuration(
                    id=config_id,
                    project_id="PRJ-SQ01",
                    name=name,
                    state=state,
                    status="active",
                )
            )
    for role_id, name in [
        ("architect", "系统架构师"),
        ("chip_designer", "芯片设计方"),
        ("sim_engineer", "仿真工程师"),
        ("test_engineer", "测试工程师"),
        ("reviewer", "审核人"),
        ("admin", "管理员"),
    ]:
        if session.get(m.Role, role_id) is None:
            session.add(m.Role(id=role_id, name=name))
    session.commit()


def seed_golden_cases(
    session: Session, fixture: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = fixture or load_fixture()

    ensure_reference(session)
    _add_principal(session, "USR-ARCH", "architect", "系统架构师")
    _add_principal(session, "USR-REVIEWER", "reviewer", "审核人")

    project = data["project"]

    if session.get(m.Artifact, DUMMY_SHA) is None:
        session.add(
            m.Artifact(
                sha256=DUMMY_SHA,
                byte_size=1024,
                media_type="application/octet-stream",
            )
        )

    # Objects and one current revision per object.
    for item in data["objects"]:
        session.add(
            m.Object(
                id=item["id"],
                project_id=project["id"],
                parent_id=item["parent_id"],
                level=item["level"],
                kind=item["kind"],
                name=item["name"],
                configuration_id="CFG-SQ01-DESIGN",
                lifecycle_status="active",
            )
        )
        revision_id = f"OREV-{item['id']}"
        session.add(
            m.ObjectRevision(
                id=revision_id,
                object_id=item["id"],
                revision_no=1,
                name=item["name"],
                summary=None,
                attributes={},
                status="current",
                created_by=SYSTEM_USER,
            )
        )
        session.flush()
        obj = session.get(m.Object, item["id"])
        if obj:
            obj.current_revision_id = revision_id

    # Requirements.
    for item in data["requirements"]:
        session.add(
            m.Requirement(
                id=item["id"],
                project_id=project["id"],
                owner_object_id=item["owner_object_id"],
                title=item["title"],
                status="active",
                current_revision_id=item["current_revision_id"],
            )
        )
        revision = item["revision"]
        session.add(
            m.RequirementRevision(
                id=revision["id"],
                requirement_id=item["id"],
                revision_no=1,
                target_min=revision.get("target_min"),
                target_max=revision.get("target_max"),
                target_value=revision.get("target_value"),
                unit=revision["unit"],
                condition=revision.get("condition"),
                acceptance_rule=revision.get("acceptance_rule"),
                status="current",
                created_by=SYSTEM_USER,
            )
        )

    # Model contracts and revisions.
    for item in data["model_contracts"]:
        session.add(
            m.ModelContract(
                id=item["id"],
                owner_object_id=item["owner_object_id"],
                name=item["name"],
                current_revision_id=item["current_revision_id"],
                status="active",
            )
        )
    for revision in data.get("model_contract_revisions", []):
        session.add(
            m.ModelContractRevision(
                id=revision["id"],
                contract_id=revision["contract_id"],
                revision_no=revision["revision_no"],
                inputs=revision.get("inputs", []),
                outputs=revision.get("outputs", []),
                calibration_status=revision.get("calibration_status", "uncalibrated"),
                status=revision.get("status", "current"),
                created_by=SYSTEM_USER,
            )
        )
    # Delivery edges carry real foreign keys to contract revisions; flush the
    # revisions first so PostgreSQL enforces a deterministic insert order.
    session.flush()

    for edge in data["delivery_edges"]:
        session.add(
            m.DeliveryEdge(
                id=edge["id"],
                from_contract_revision_id=edge["from_contract_revision_id"],
                to_contract_revision_id=edge["to_contract_revision_id"],
                condition=edge.get("condition"),
                status=edge.get("status", "verified"),
                created_by=SYSTEM_USER,
                verified_by=SYSTEM_USER,
                verified_at=DEFAULT_MEASURED_AT,
            )
        )

    for edge in data["dependency_edges"]:
        session.add(
            m.DependencyEdge(
                id=edge["id"],
                project_id=project["id"],
                source_type=edge["source_type"],
                source_id=edge["source_id"],
                source_revision=edge.get("source_revision"),
                target_type=edge["target_type"],
                target_id=edge["target_id"],
                target_revision=edge.get("target_revision"),
                edge_type=edge["edge_type"],
                field_scope=edge["field_scope"],
                status=edge.get("status", "active"),
                created_by=SYSTEM_USER,
            )
        )

    # Ports and one current revision each.
    for item in data["ports"]:
        revision_id = f"PREV-{item['id']}"
        session.add(
            m.Port(
                id=item["id"],
                object_id=item["object_id"],
                name=item["name"],
                current_revision_id=revision_id,
                status="active",
            )
        )
        session.add(
            m.PortRevision(
                id=revision_id,
                port_id=item["id"],
                revision_no=1,
                direction=item["direction"],
                medium=item["medium"],
                quantity=item["quantity"],
                unit=item["unit"],
                reference_plane=item["reference_plane"],
                status="current",
                created_by=SYSTEM_USER,
                reviewed_by=SYSTEM_USER,
                reviewed_at=DEFAULT_MEASURED_AT,
            )
        )

    session.flush()
    for item in data.get("connections", []):
        from_port = session.get(m.Port, item["from_port_id"])
        to_port = session.get(m.Port, item["to_port_id"])
        if from_port and to_port:
            session.add(
                m.Connection(
                    id=item["id"],
                    from_port_revision_id=from_port.current_revision_id,
                    to_port_revision_id=to_port.current_revision_id,
                    status="verified",
                    created_by=SYSTEM_USER,
                    verified_by=SYSTEM_USER,
                    verified_at=DEFAULT_MEASURED_AT,
                )
            )
    for item in data.get("internal_transfers", []):
        from_port = session.get(m.Port, item["from_port_id"])
        to_port = session.get(m.Port, item["to_port_id"])
        if from_port and to_port:
            session.add(
                m.InternalTransfer(
                    id=item["id"],
                    from_port_revision_id=from_port.current_revision_id,
                    to_port_revision_id=to_port.current_revision_id,
                    model_kind=item["model_kind"],
                    value=item.get("value"),
                    uncertainty=item.get("uncertainty"),
                    status="verified",
                    created_by=SYSTEM_USER,
                    verified_by=SYSTEM_USER,
                    verified_at=DEFAULT_MEASURED_AT,
                )
            )

    # Design deliveries and their current revisions.
    for item in data["design_deliveries"]:
        session.add(
            m.DesignDelivery(
                id=item["id"],
                project_id=project["id"],
                object_id=item["object_id"],
                name=item["name"],
                current_revision_id=item["current_revision_id"],
                status=item.get("status", "verified"),
            )
        )
        session.add(
            m.DesignDeliveryRevision(
                id=item["current_revision_id"],
                delivery_id=item["id"],
                revision_no=1,
                external_revision="A",
                units="mm",
                status="verified",
                created_by=SYSTEM_USER,
                reviewed_by=SYSTEM_USER,
                reviewed_at=DEFAULT_MEASURED_AT,
            )
        )

    # Drawings and their current revisions.
    for item in data["drawings"]:
        session.add(
            m.Drawing(
                id=item["id"],
                project_id=project["id"],
                number=item["number"],
                title=item["title"],
                kind=item["kind"],
                object_id=item["object_id"],
                tool_route="test",
                status=item.get("status", "published"),
                current_revision_id=item["current_revision_id"],
            )
        )
        session.add(
            m.DrawingRevision(
                id=item["current_revision_id"],
                drawing_id=item["id"],
                revision_no=1,
                source_revision="A",
                artifact_sha=DUMMY_SHA,
                filename="dummy.dwg",
                status="verified",
                created_by=SYSTEM_USER,
                reviewed_by=SYSTEM_USER,
                reviewed_at=DEFAULT_MEASURED_AT,
            )
        )

    # Test recipes.
    for item in data["recipes"]:
        session.add(
            m.TestRecipe(
                id=item["id"],
                project_id=project["id"],
                name=item["id"],
                object_id=item["object_id"],
                kind=item["kind"],
                current_revision_id=item["current_revision_id"],
                status="active",
            )
        )
    for revision in data.get("test_recipe_revisions", []):
        session.add(
            m.TestRecipeRevision(
                id=revision["id"],
                recipe_id=revision["recipe_id"],
                revision_no=revision["revision_no"],
                content=revision.get("content", {}),
                drawing_revision_id=revision.get("drawing_revision_id"),
                status=revision.get("status", "current"),
                created_by=SYSTEM_USER,
            )
        )
    session.flush()

    # Simulation runs.
    for item in data["simulation_runs"]:
        session.add(
            m.SimulationRun(
                id=item["id"],
                project_id=project["id"],
                object_id=item["object_id"],
                contract_revision_id=item.get("contract_revision_id"),
                kind=item["kind"],
                parameters={},
                units={},
                solver=item["solver"],
                solver_version=item["solver_version"],
                input_sha256=item["input_sha256"],
                status=item["status"],
                calibration_status=item.get("calibration_status", "uncalibrated"),
            )
        )

    # Samples and measurements.
    for item in data.get("samples", []):
        session.add(
            m.Sample(
                id=item["id"],
                project_id=item["project_id"],
                object_id=item["object_id"],
                serial_number=item["serial_number"],
                status=item.get("status", "active"),
            )
        )
    # Measurements carry foreign keys to samples and simulation runs.
    session.flush()
    for item in data.get("measurements", []):
        session.add(
            m.MeasurementRun(
                id=item["id"],
                sample_id=item["sample_id"],
                object_id=item["object_id"],
                kind=item["kind"],
                measured_at=item.get("measured_at", DEFAULT_MEASURED_AT),
                temperature_k=item["temperature_k"],
                power_dbm=item.get("power_dbm"),
                reference_plane=item["reference_plane"],
                raw_artifact_sha=DUMMY_SHA,
                filename="raw.csv",
                simulation_run_id=item.get("simulation_run_id"),
                status=item.get("status", "recorded"),
                created_by=SYSTEM_USER,
            )
        )

    # Reference benchmark cases (approved solver regression baselines).
    for item in data.get("benchmark_cases", []):
        approved = item.get("status", "draft") == "approved"
        session.add(
            m.BenchmarkCase(
                id=item["id"],
                project_id=project["id"],
                name=item["name"],
                object_id=item["object_id"],
                model_kind=item["model_kind"],
                inputs=item.get("inputs", {}),
                reference_outputs=item.get("reference_outputs", {}),
                tolerance=item.get("tolerance", {}),
                status=item.get("status", "draft"),
                approved_by=SYSTEM_USER if approved else None,
                approved_at=DEFAULT_MEASURED_AT if approved else None,
            )
        )

    # Baseline and items.
    baseline = data.get("baseline")
    if baseline:
        session.add(
            m.InputBaseline(
                id=baseline["id"],
                project_id=project["id"],
                configuration_id=baseline["configuration_id"],
                state=baseline["state"],
                status="frozen",
                frozen_by=SYSTEM_USER,
                frozen_at=DEFAULT_MEASURED_AT,
            )
        )
        session.flush()
        for item in baseline.get("items", []):
            session.add(
                m.BaselineItem(
                    id=f"BLI-{baseline['id']}-{item['entity_id']}",
                    baseline_id=baseline["id"],
                    entity_type=item["entity_type"],
                    entity_id=item["entity_id"],
                    revision_id=item.get("revision_id") or item["entity_id"],
                    role=None,
                )
            )

    # Change requests for the four golden cases.
    for case in data["cases"]:
        change = case["change"]
        session.add(
            m.ChangeRequest(
                id=change["id"],
                project_id=project["id"],
                change_type=change["change_type"],
                entity_type=change["entity_type"],
                entity_id=change["entity_id"],
                base_revision_id=change.get("base_revision_id"),
                scope=change["scope"],
                reason=change["reason"],
                status="draft",
                created_by=SYSTEM_USER,
            )
        )

    session.commit()
    return data
