"""Target SQLAlchemy models for the V0.2 detailed design.

The authoritative PostgreSQL DDL lives in ``design/schema.sql``. These models
are intentionally dialect-neutral so the same tests can run on SQLite during
development and on PostgreSQL in production.

Notable simplifications versus the PostgreSQL DDL:

* Circular "head pointer" columns (``current_revision_id`` etc.) are plain
  columns here; the PostgreSQL DDL adds the deferred foreign keys separately.
* SHA-256 checks use ``length(sha256) = 64`` instead of a POSIX regex so SQLite
  can create the table.
* PostgreSQL JSONB is used through a dialect variant; SQLite stores JSON text.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


JSONType = JSON().with_variant(JSONB, "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class IdMixin:
    id: Mapped[str] = mapped_column(String(80), primary_key=True)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )


class UpdatedAtMixin:
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        nullable=False,
    )


# ---------------------------------------------------------------------------
# Projects, configurations, identity and governance
# ---------------------------------------------------------------------------


class Project(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "projects"

    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (CheckConstraint("status IN ('active','archived')"),)


class Configuration(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "configurations"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        UniqueConstraint("project_id", "name", "state", name="uq_configuration_scope"),
        CheckConstraint("state IN ('design','manufacturing','test')"),
        CheckConstraint("status IN ('active','frozen','archived')"),
    )


class Principal(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "principals"

    username: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="local")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        CheckConstraint("source IN ('local','ldap','sso')"),
        CheckConstraint("status IN ('active','disabled')"),
    )


class Role(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class RoleAssignment(IdMixin, Base):
    __tablename__ = "role_assignments"

    principal_id: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"), nullable=False)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"))
    scope: Mapped[str] = mapped_column(String(40), nullable=False, default="project")
    granted_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("scope IN ('global','project')"),
        CheckConstraint(
            "(scope = 'global' AND project_id IS NULL) "
            "OR (scope = 'project' AND project_id IS NOT NULL)"
        ),
        Index(
            "uq_role_assignment_active",
            "principal_id",
            "role_id",
            text("COALESCE(project_id, '')"),
            unique=True,
            sqlite_where=text("revoked_at IS NULL"),
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


# ---------------------------------------------------------------------------
# Engineering structure
# ---------------------------------------------------------------------------


class ObjectDefinition(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "object_definitions"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (CheckConstraint("status IN ('active','deprecated')"),)


class Object(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "objects"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("objects.id"))
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    definition_id: Mapped[str | None] = mapped_column(ForeignKey("object_definitions.id"))
    configuration_id: Mapped[str] = mapped_column(ForeignKey("configurations.id"), nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    current_revision_id: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        CheckConstraint("level BETWEEN 0 AND 5"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id"),
        CheckConstraint("lifecycle_status IN ('draft','active','frozen','deprecated')"),
        Index("idx_objects_parent", "parent_id"),
        Index("idx_objects_project_level", "project_id", "level"),
        Index("idx_objects_configuration", "configuration_id"),
    )


class ObjectRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "object_revisions"

    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("object_revisions.id"))
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    effective_condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("object_id", "revision_no", name="uq_object_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("status IN ('candidate','current','superseded','rejected')"),
        Index("idx_object_revisions_object", "object_id", "created_at"),
    )


class BomItem(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "bom_items"

    configuration_id: Mapped[str] = mapped_column(ForeignKey("configurations.id"), nullable=False)
    parent_object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    child_object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    serial_number: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        CheckConstraint("quantity >= 0"),
        CheckConstraint("parent_object_id <> child_object_id"),
        CheckConstraint("status IN ('active','replaced','retired')"),
        Index("idx_bom_configuration", "configuration_id"),
        Index("idx_bom_parent", "parent_object_id"),
        Index("idx_bom_child", "child_object_id"),
    )


# ---------------------------------------------------------------------------
# Requirements
# ---------------------------------------------------------------------------


class Requirement(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "requirements"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    owner_object_id: Mapped[str | None] = mapped_column(ForeignKey("objects.id"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    source_ref: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    current_revision_id: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        CheckConstraint("status IN ('draft','active','retired')"),
        Index("idx_requirements_project", "project_id"),
        Index("idx_requirements_owner", "owner_object_id"),
    )


class RequirementRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "requirement_revisions"

    requirement_id: Mapped[str] = mapped_column(ForeignKey("requirements.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("requirement_revisions.id"))
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    target_value: Mapped[float | None] = mapped_column(Float)
    target_min: Mapped[float | None] = mapped_column(Float)
    target_max: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    acceptance_rule: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("requirement_id", "revision_no", name="uq_requirement_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("target_min IS NULL OR target_max IS NULL OR target_min <= target_max"),
        CheckConstraint(
            "target_value IS NOT NULL OR target_min IS NOT NULL OR target_max IS NOT NULL"
        ),
        CheckConstraint("status IN ('candidate','current','superseded','rejected')"),
    )


class RequirementAllocation(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "requirement_allocations"

    requirement_revision_id: Mapped[str] = mapped_column(
        ForeignKey("requirement_revisions.id"), nullable=False
    )
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    allocation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        CheckConstraint("allocation_type IN ('target','derived','verification')"),
        CheckConstraint("status IN ('active','retired')"),
    )


# ---------------------------------------------------------------------------
# Ports, connections and internal transfers
# ---------------------------------------------------------------------------


class Port(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "ports"

    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String(80))
    candidate_revision_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        UniqueConstraint("object_id", "name", name="uq_port_object_name"),
        CheckConstraint("status IN ('active','retired')"),
        Index("idx_ports_object", "object_id"),
    )


class PortRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "port_revisions"

    port_id: Mapped[str] = mapped_column(ForeignKey("ports.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("port_revisions.id"))
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)
    medium: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[str] = mapped_column(String(80), nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_plane: Mapped[str] = mapped_column(String(200), nullable=False)
    temperature_min_k: Mapped[float | None] = mapped_column(Float)
    temperature_max_k: Mapped[float | None] = mapped_column(Float)
    power_min_dbm: Mapped[float | None] = mapped_column(Float)
    power_max_dbm: Mapped[float | None] = mapped_column(Float)
    impedance_ohm: Mapped[float | None] = mapped_column(Float)
    frequency_min_hz: Mapped[float | None] = mapped_column(Float)
    frequency_max_hz: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("port_id", "revision_no", name="uq_port_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("direction IN ('input','output','bidirectional')"),
        CheckConstraint("temperature_min_k IS NULL OR temperature_min_k >= 0"),
        CheckConstraint("temperature_max_k IS NULL OR temperature_max_k >= 0"),
        CheckConstraint(
            "temperature_min_k IS NULL OR temperature_max_k IS NULL "
            "OR temperature_min_k <= temperature_max_k"
        ),
        CheckConstraint(
            "power_min_dbm IS NULL OR power_max_dbm IS NULL OR power_min_dbm <= power_max_dbm"
        ),
        CheckConstraint("frequency_min_hz IS NULL OR frequency_min_hz >= 0"),
        CheckConstraint("frequency_max_hz IS NULL OR frequency_max_hz >= 0"),
        CheckConstraint(
            "frequency_min_hz IS NULL OR frequency_max_hz IS NULL "
            "OR frequency_min_hz <= frequency_max_hz"
        ),
        CheckConstraint("impedance_ohm IS NULL OR impedance_ohm > 0"),
        CheckConstraint("status IN ('candidate','current','superseded','rejected')"),
        Index("idx_port_revisions_port", "port_id", "created_at"),
    )


class Connection(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "connections"

    from_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    to_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="recorded")
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    verified_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("from_port_revision_id <> to_port_revision_id"),
        CheckConstraint("status IN ('recorded','verified','stale','rejected')"),
        Index("idx_connections_from", "from_port_revision_id"),
        Index("idx_connections_to", "to_port_revision_id"),
        Index("idx_connections_status", "status"),
    )


class InternalTransfer(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "internal_transfers"

    from_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    to_port_revision_id: Mapped[str] = mapped_column(
        ForeignKey("port_revisions.id"), nullable=False
    )
    model_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    uncertainty: Mapped[float | None] = mapped_column(Float)
    model_version: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="recorded")
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    verified_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("from_port_revision_id <> to_port_revision_id"),
        CheckConstraint("model_kind IN ('attenuation_db','gain_db','delay_ns','mapping')"),
        CheckConstraint("model_kind = 'mapping' OR value IS NOT NULL"),
        CheckConstraint("uncertainty IS NULL OR uncertainty >= 0"),
        CheckConstraint("status IN ('recorded','verified','stale','rejected')"),
    )


# ---------------------------------------------------------------------------
# Model contracts and delivery edges
# ---------------------------------------------------------------------------


class ModelContract(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "model_contracts"

    owner_object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String(80))
    candidate_revision_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        CheckConstraint("status IN ('active','retired')"),
        Index("idx_contracts_owner", "owner_object_id"),
    )


class ModelContractRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "model_contract_revisions"

    contract_id: Mapped[str] = mapped_column(ForeignKey("model_contracts.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_contract_revisions.id")
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    inputs: Mapped[list[Any]] = mapped_column(
        JSONType, default=list, server_default=text("'[]'"), nullable=False
    )
    outputs: Mapped[list[Any]] = mapped_column(
        JSONType, default=list, server_default=text("'[]'"), nullable=False
    )
    conditions: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    uncertainty: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    solver_method: Mapped[str | None] = mapped_column(String(120))
    calibration_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="uncalibrated"
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("contract_id", "revision_no", name="uq_contract_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("calibration_status IN ('uncalibrated','partial','calibrated')"),
        CheckConstraint("status IN ('candidate','current','superseded','rejected')"),
        Index("idx_contract_revisions_contract", "contract_id", "created_at"),
    )


class DeliveryEdge(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "delivery_edges"

    from_contract_revision_id: Mapped[str] = mapped_column(
        ForeignKey("model_contract_revisions.id"), nullable=False
    )
    to_contract_revision_id: Mapped[str] = mapped_column(
        ForeignKey("model_contract_revisions.id"), nullable=False
    )
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="recorded")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    verified_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("from_contract_revision_id <> to_contract_revision_id"),
        CheckConstraint("status IN ('recorded','verified','stale','rejected')"),
        Index("idx_delivery_edges_from", "from_contract_revision_id"),
        Index("idx_delivery_edges_to", "to_contract_revision_id"),
    )


# ---------------------------------------------------------------------------
# Parameter dictionary
# ---------------------------------------------------------------------------


class ParameterDictionary(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "parameter_dictionary"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(120), nullable=False)
    dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    canonical_unit: Mapped[str] = mapped_column(String(40), nullable=False)
    definition: Mapped[str | None] = mapped_column(Text)
    source_ref: Mapped[str | None] = mapped_column(Text)
    applicable_condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    adjudication_status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    adjudicated_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    adjudicated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("parameter_dictionary.id"))

    __table_args__ = (
        UniqueConstraint(
            "project_id", "symbol", "canonical_name", name="uq_parameter_symbol_name"
        ),
        CheckConstraint("adjudication_status IN ('pending','confirmed','conflict','retired')"),
        Index("idx_parameter_dictionary_project", "project_id"),
    )


class ParameterValue(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "parameter_values"

    parameter_id: Mapped[str] = mapped_column(
        ForeignKey("parameter_dictionary.id"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    revision_id: Mapped[str | None] = mapped_column(String(80))
    original_value: Mapped[str | None] = mapped_column(Text)
    original_unit: Mapped[str | None] = mapped_column(String(40))
    canonical_value: Mapped[float | None] = mapped_column(Float)
    canonical_unit: Mapped[str | None] = mapped_column(String(40))
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    source_ref: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")

    __table_args__ = (
        CheckConstraint("status IN ('candidate','confirmed','rejected')"),
        Index("idx_parameter_values_entity", "entity_type", "entity_id"),
    )


# ---------------------------------------------------------------------------
# Tools, design deliveries and artifacts
# ---------------------------------------------------------------------------


class ToolManifest(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "tool_manifests"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(80), nullable=False)
    environment: Mapped[str | None] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(Text)
    capabilities: Mapped[list[Any]] = mapped_column(
        JSONType, default=list, server_default=text("'[]'"), nullable=False
    )
    input_schema: Mapped[str] = mapped_column(String(120), nullable=False)
    output_schema: Mapped[str] = mapped_column(String(120), nullable=False)
    error_codes: Mapped[list[Any] | None] = mapped_column(JSONType)
    owner: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_tool_name_version"),
        CheckConstraint("status IN ('active','disabled')"),
    )


class DesignDelivery(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "design_deliveries"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    tool_id: Mapped[str | None] = mapped_column(ForeignKey("tool_manifests.id"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String(80))
    candidate_revision_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")

    __table_args__ = (
        CheckConstraint("status IN ('draft','in_review','verified','rejected','superseded')"),
        Index("idx_deliveries_project", "project_id"),
        Index("idx_deliveries_object", "object_id"),
    )


class DesignDeliveryRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "design_delivery_revisions"

    delivery_id: Mapped[str] = mapped_column(ForeignKey("design_deliveries.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_delivery_revisions.id")
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    external_revision: Mapped[str] = mapped_column(String(120), nullable=False)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responsible: Mapped[str | None] = mapped_column(String(120))
    units: Mapped[str | None] = mapped_column(String(40))
    topcell: Mapped[str | None] = mapped_column(String(200))
    layer_table: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    port_list: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    diff_note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("delivery_id", "revision_no", name="uq_delivery_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("status IN ('candidate','verified','rejected','superseded')"),
        Index("idx_delivery_revisions_delivery", "delivery_id", "created_at"),
    )


class Artifact(Base):
    __tablename__ = "artifacts"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("length(sha256) = 64"),
        CheckConstraint("byte_size >= 0"),
    )


class DeliveryFile(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "delivery_files"

    delivery_revision_id: Mapped[str] = mapped_column(
        ForeignKey("design_delivery_revisions.id"), nullable=False
    )
    artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"), nullable=False)
    role: Mapped[str] = mapped_column(String(60), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "role IN ('gds','dwg','dxf','layer_table','port_list','pdf','other')"
        ),
        CheckConstraint("byte_size >= 0"),
        Index("idx_delivery_files_revision", "delivery_revision_id"),
        Index("idx_delivery_files_artifact", "artifact_sha"),
    )


# ---------------------------------------------------------------------------
# Change requests, drawings, test recipes and reviews
# ---------------------------------------------------------------------------


class ChangeRequest(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "change_requests"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    change_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    base_revision_id: Mapped[str | None] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    affected_refs: Mapped[list[Any] | None] = mapped_column(JSONType)
    route: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "change_type IN ('drawing','parameter','design_delivery','requirement','test_timing','other')"
        ),
        CheckConstraint(
            "status IN ('draft','awaiting_delivery','candidate_review','verified','rejected','closed')"
        ),
        Index("idx_change_requests_entity", "entity_type", "entity_id"),
        Index("idx_change_requests_status", "status", "created_at"),
        Index(
            "uq_one_active_change",
            "entity_type",
            "entity_id",
            unique=True,
            sqlite_where=text("status IN ('draft','awaiting_delivery','candidate_review')"),
            postgresql_where=text(
                "status IN ('draft','awaiting_delivery','candidate_review')"
            ),
        ),
    )


class Drawing(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "drawings"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    number: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    tool_route: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    current_revision_id: Mapped[str | None] = mapped_column(String(80))
    candidate_revision_id: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_drawing_number"),
        CheckConstraint(
            "status IN ('draft','editing','submitted','verified','signed','published',"
            "'superseded','withdrawn','rejected')"
        ),
        Index("idx_drawings_object", "object_id"),
        Index("idx_drawings_kind_status", "project_id", "kind", "status"),
    )


class DrawingRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "drawing_revisions"

    drawing_id: Mapped[str] = mapped_column(ForeignKey("drawings.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("drawing_revisions.id"))
    change_id: Mapped[str | None] = mapped_column(ForeignKey("change_requests.id"))
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source_revision: Mapped[str] = mapped_column(String(120), nullable=False)
    artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    tool_id: Mapped[str | None] = mapped_column(ForeignKey("tool_manifests.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("drawing_id", "revision_no", name="uq_drawing_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("status IN ('candidate','verified','rejected','superseded')"),
        Index("idx_drawing_revisions_drawing", "drawing_id", "created_at"),
        Index("idx_drawing_revisions_artifact", "artifact_sha"),
    )


class TestRecipe(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "test_recipes"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")
    current_revision_id: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        CheckConstraint("status IN ('active','retired')"),
        Index("idx_test_recipes_project", "project_id", "status"),
        Index("idx_test_recipes_object", "object_id"),
    )


class TestRecipeRevision(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "test_recipe_revisions"

    recipe_id: Mapped[str] = mapped_column(ForeignKey("test_recipes.id"), nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("test_recipe_revisions.id")
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    drawing_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("drawing_revisions.id")
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("recipe_id", "revision_no", name="uq_recipe_revision_no"),
        CheckConstraint("revision_no > 0"),
        CheckConstraint("status IN ('candidate','current','superseded','rejected')"),
        Index("idx_test_recipe_revisions_recipe", "recipe_id", "created_at"),
        Index("idx_test_recipe_revisions_drawing", "drawing_revision_id"),
    )


class ReviewRecord(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "review_records"

    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reviewer: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    checks: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("decision IN ('accept','reject','approve','return')"),
        Index("idx_review_records_entity", "entity_type", "entity_id"),
        Index("idx_review_records_reviewer", "reviewer", "created_at"),
    )


class CheckItem(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "check_items"

    review_id: Mapped[str] = mapped_column(ForeignKey("review_records.id"), nullable=False)
    check_code: Mapped[str] = mapped_column(String(60), nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONType)

    __table_args__ = (
        CheckConstraint("result IN ('pass','fail','na')"),
        Index("idx_check_items_review", "review_id"),
    )


# ---------------------------------------------------------------------------
# Baselines and releases
# ---------------------------------------------------------------------------


class InputBaseline(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "input_baselines"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    configuration_id: Mapped[str] = mapped_column(ForeignKey("configurations.id"), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    frozen_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("state IN ('design','manufacturing','test')"),
        CheckConstraint("status IN ('draft','frozen','superseded')"),
        CheckConstraint(
            "status <> 'frozen' OR (frozen_by IS NOT NULL AND frozen_at IS NOT NULL)"
        ),
        Index("idx_baselines_project", "project_id", "configuration_id", "status"),
    )


class BaselineItem(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "baseline_items"

    baseline_id: Mapped[str] = mapped_column(ForeignKey("input_baselines.id"), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    revision_id: Mapped[str] = mapped_column(String(80), nullable=False)
    artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    role: Mapped[str | None] = mapped_column(String(60))

    __table_args__ = (
        UniqueConstraint(
            "baseline_id", "entity_type", "entity_id", "revision_id",
            name="uq_baseline_item",
        ),
        Index("idx_baseline_items_baseline", "baseline_id"),
        Index("idx_baseline_items_entity", "entity_type", "entity_id"),
    )


class DrawingRelease(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "drawing_releases"

    drawing_id: Mapped[str] = mapped_column(ForeignKey("drawings.id"), nullable=False)
    source_revision_id: Mapped[str] = mapped_column(
        ForeignKey("drawing_revisions.id"), nullable=False
    )
    input_baseline_id: Mapped[str] = mapped_column(
        ForeignKey("input_baselines.id"), nullable=False
    )
    pdf_artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    pdf_filename: Mapped[str | None] = mapped_column(String(255))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    tool_id: Mapped[str | None] = mapped_column(ForeignKey("tool_manifests.id"))
    tool_version: Mapped[str | None] = mapped_column(String(80))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")

    __table_args__ = (
        CheckConstraint("status IN ('draft','signed','published','withdrawn','superseded')"),
        CheckConstraint(
            "status <> 'published' OR (pdf_artifact_sha IS NOT NULL "
            "AND approved_by IS NOT NULL AND approved_at IS NOT NULL)"
        ),
        Index("idx_drawing_releases_drawing", "drawing_id", "created_at"),
        Index("idx_drawing_releases_baseline", "input_baseline_id"),
        Index(
            "uq_release_source_active",
            "drawing_id",
            "source_revision_id",
            unique=True,
            sqlite_where=text("status IN ('signed','published')"),
            postgresql_where=text("status IN ('signed','published')"),
        ),
    )


class ReleaseManifest(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "release_manifests"

    baseline_id: Mapped[str] = mapped_column(ForeignKey("input_baselines.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("status IN ('draft','pending_sign','signed','published','withdrawn')"),
        CheckConstraint(
            "status <> 'published' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)"
        ),
        Index("idx_release_manifests_baseline", "baseline_id"),
    )


class ReleaseItem(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "release_items"

    manifest_id: Mapped[str] = mapped_column(ForeignKey("release_manifests.id"), nullable=False)
    item_type: Mapped[str] = mapped_column(String(60), nullable=False)
    item_ref_id: Mapped[str] = mapped_column(String(80), nullable=False)
    revision_id: Mapped[str | None] = mapped_column(String(80))
    artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    role: Mapped[str | None] = mapped_column(String(60))

    __table_args__ = (Index("idx_release_items_manifest", "manifest_id"),)


# ---------------------------------------------------------------------------
# Jobs, simulations and benchmarks
# ---------------------------------------------------------------------------


class Job(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "jobs"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(60), nullable=False)
    tool_id: Mapped[str | None] = mapped_column(ForeignKey("tool_manifests.id"))
    input_baseline_id: Mapped[str | None] = mapped_column(ForeignKey("input_baselines.id"))
    input_sha256: Mapped[str | None] = mapped_column(String(64))
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued")
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(Text)
    log_artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    requested_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','completed','failed','blocked','reviewed','published','cancelled')"
        ),
        Index("idx_jobs_status", "status", "created_at"),
        Index("idx_jobs_tool", "tool_id"),
    )


class SimulationRun(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "simulation_runs"

    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    contract_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_contract_revisions.id")
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    units: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    solver: Mapped[str] = mapped_column(String(80), nullable=False)
    solver_version: Mapped[str] = mapped_column(String(80), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    calibration_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="uncalibrated"
    )
    error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('queued','running','completed','failed','blocked')"),
        CheckConstraint("calibration_status IN ('uncalibrated','partial','calibrated')"),
        Index("idx_simulation_runs_object", "object_id", "created_at"),
        Index("idx_simulation_runs_status", "status", "created_at"),
        Index("idx_simulation_runs_input", "input_sha256"),
    )


class RunInputSnapshot(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "run_input_snapshots"

    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), nullable=False)
    baseline_id: Mapped[str | None] = mapped_column(ForeignKey("input_baselines.id"))
    items: Mapped[list[Any]] = mapped_column(
        JSONType, default=list, server_default=text("'[]'"), nullable=False
    )
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (Index("idx_run_snapshots_run", "run_id"),)


class RunOutput(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "run_outputs"

    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), nullable=False)
    output_type: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(40))
    uncertainty: Mapped[float | None] = mapped_column(Float)
    artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))

    __table_args__ = (Index("idx_run_outputs_run", "run_id"),)


class BenchmarkCase(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "benchmark_cases"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    model_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    reference_outputs: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    tolerance: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    tool_id: Mapped[str | None] = mapped_column(ForeignKey("tool_manifests.id"))
    tool_version: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('draft','approved','retired')"),
        Index("idx_benchmark_cases_project", "project_id"),
    )


class BenchmarkResult(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "benchmark_results"

    case_id: Mapped[str] = mapped_column(ForeignKey("benchmark_cases.id"), nullable=False)
    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), nullable=False)
    deviations: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        Index("idx_benchmark_results_case", "case_id"),
        Index("idx_benchmark_results_run", "run_id"),
    )


# ---------------------------------------------------------------------------
# Samples, measurements, fits and calibration
# ---------------------------------------------------------------------------


class Sample(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "samples"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    serial_number: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")

    __table_args__ = (
        UniqueConstraint("project_id", "serial_number", name="uq_sample_serial"),
        CheckConstraint("status IN ('active','retired')"),
        Index("idx_samples_project", "project_id"),
        Index("idx_samples_object", "object_id"),
    )


class MeasurementRun(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "measurement_runs"

    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    sample_id: Mapped[str] = mapped_column(ForeignKey("samples.id"), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    temperature_k: Mapped[float] = mapped_column(Float, nullable=False)
    power_dbm: Mapped[float | None] = mapped_column(Float)
    reference_plane: Mapped[str] = mapped_column(String(200), nullable=False)
    raw_artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    drawing_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey("drawing_revisions.id")
    )
    simulation_run_id: Mapped[str | None] = mapped_column(ForeignKey("simulation_runs.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="recorded")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('spectroscopy','s21','rabi','t1','t2','t2echo','other')"
        ),
        CheckConstraint("temperature_k > 0"),
        CheckConstraint("status IN ('recorded','parsed','fitted','verified','rejected')"),
        Index("idx_measurements_sample", "sample_id", "measured_at"),
        Index("idx_measurements_object", "object_id", "measured_at"),
        Index("idx_measurements_artifact", "raw_artifact_sha"),
    )


class MeasurementCondition(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "measurement_conditions"

    measurement_id: Mapped[str] = mapped_column(
        ForeignKey("measurement_runs.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(40))
    source: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("idx_measurement_conditions_measurement", "measurement_id"),)


class FitResult(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "fit_results"

    measurement_id: Mapped[str] = mapped_column(
        ForeignKey("measurement_runs.id"), nullable=False
    )
    parent_fit_id: Mapped[str | None] = mapped_column(ForeignKey("fit_results.id"))
    model_kind: Mapped[str] = mapped_column(String(60), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    units: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    uncertainty: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="candidate")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)

    __table_args__ = (
        CheckConstraint("status IN ('candidate','verified','rejected')"),
        Index("idx_fit_results_measurement", "measurement_id"),
    )


class CalibrationRecord(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "calibration_records"

    target_object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    parameter_id: Mapped[str] = mapped_column(
        ForeignKey("parameter_dictionary.id"), nullable=False
    )
    fit_id: Mapped[str | None] = mapped_column(ForeignKey("fit_results.id"))
    previous_value: Mapped[float | None] = mapped_column(Float)
    new_value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('draft','approved','rejected')"),
        Index("idx_calibration_target", "target_object_id"),
        Index("idx_calibration_fit", "fit_id"),
    )


# ---------------------------------------------------------------------------
# Artifact links, provenance, dependencies and impact
# ---------------------------------------------------------------------------


class ArtifactLink(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "artifact_links"

    artifact_sha: Mapped[str] = mapped_column(ForeignKey("artifacts.sha256"), nullable=False)
    owner_type: Mapped[str] = mapped_column(String(60), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(60), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))

    __table_args__ = (
        Index("idx_artifact_links_artifact", "artifact_sha"),
        Index("idx_artifact_links_owner", "owner_type", "owner_id"),
    )


class ProvenanceEdge(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "provenance_edges"

    output_type: Mapped[str] = mapped_column(String(60), nullable=False)
    output_id: Mapped[str] = mapped_column(String(80), nullable=False)
    output_revision: Mapped[str | None] = mapped_column(String(80))
    input_type: Mapped[str] = mapped_column(String(60), nullable=False)
    input_id: Mapped[str] = mapped_column(String(80), nullable=False)
    input_revision: Mapped[str | None] = mapped_column(String(80))
    artifact_sha: Mapped[str | None] = mapped_column(ForeignKey("artifacts.sha256"))
    relation: Mapped[str] = mapped_column(String(40), nullable=False)
    tool_version: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        CheckConstraint(
            "relation IN ('produced_from','derived_from','evidence_for','released_as')"
        ),
        Index("idx_provenance_output", "output_type", "output_id"),
        Index("idx_provenance_input", "input_type", "input_id"),
    )


class DependencyEdge(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "dependency_edges"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(60), nullable=False)
    source_id: Mapped[str] = mapped_column(String(80), nullable=False)
    source_revision: Mapped[str | None] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(60), nullable=False)
    target_id: Mapped[str] = mapped_column(String(80), nullable=False)
    target_revision: Mapped[str | None] = mapped_column(String(80))
    edge_type: Mapped[str] = mapped_column(String(60), nullable=False)
    field_scope: Mapped[str] = mapped_column(String(200), nullable=False)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="active")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "edge_type IN ('requirement_allocation','drawing_basis','interface_consumption',"
            "'model_delivery','test_evidence','simulation_dependency')"
        ),
        CheckConstraint("status IN ('active','retired')"),
        Index("idx_dependency_source", "source_type", "source_id"),
        Index("idx_dependency_target", "target_type", "target_id"),
        Index("idx_dependency_type", "edge_type"),
    )


class ImpactAssessment(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "impact_assessments"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    change_id: Mapped[str] = mapped_column(ForeignKey("change_requests.id"), nullable=False)
    baseline_id: Mapped[str | None] = mapped_column(ForeignKey("input_baselines.id"))
    field_diff: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, server_default=text("'{}'"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    created_by: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)
    confirmed_by: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('draft','calculated','confirmed','rejected')"),
        Index("idx_impact_assessments_change", "change_id"),
    )


class ImpactItem(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "impact_items"

    assessment_id: Mapped[str] = mapped_column(
        ForeignKey("impact_assessments.id"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(60), nullable=False)
    target_id: Mapped[str] = mapped_column(String(80), nullable=False)
    target_revision: Mapped[str | None] = mapped_column(String(80))
    classification: Mapped[str] = mapped_column(String(20), nullable=False)
    causal_path: Mapped[list[Any]] = mapped_column(
        JSONType, default=list, server_default=text("'[]'"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmation_note: Mapped[str | None] = mapped_column(Text)
    original_classification: Mapped[str | None] = mapped_column(String(20))
    overridden_by: Mapped[str | None] = mapped_column(String(80))
    overridden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    override_note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("classification IN ('recompute','review','valid')"),
        Index("idx_impact_items_assessment", "assessment_id"),
        Index("idx_impact_items_classification", "classification"),
    )


# ---------------------------------------------------------------------------
# Audit and outbox
# ---------------------------------------------------------------------------


class AuditEvent(IdMixin, Base):
    __tablename__ = "audit_events"

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    actor_id: Mapped[str | None] = mapped_column(String(80))
    actor_role: Mapped[str | None] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(80))
    before_revision: Mapped[str | None] = mapped_column(String(80))
    after_revision: Mapped[str | None] = mapped_column(String(80))
    result: Mapped[str] = mapped_column(String(20), nullable=False, default="success")
    reason: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(80))
    ip: Mapped[str | None] = mapped_column(String(80))
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONType)

    __table_args__ = (
        CheckConstraint("result IN ('success','failure')"),
        Index("idx_audit_occurred", "occurred_at"),
        Index("idx_audit_actor", "actor_id"),
        Index("idx_audit_entity", "entity_type", "entity_id"),
    )


class MaterialSpecification(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "material_specifications"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    spec_no: Mapped[str | None] = mapped_column(String(120))
    material: Mapped[str] = mapped_column(String(200), nullable=False)
    grade: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        UniqueConstraint("project_id", "spec_no", name="uq_material_spec_no"),
        CheckConstraint("length(trim(material)) > 0"),
    )


class MaterialProcess(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "material_processes"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    process_no: Mapped[str | None] = mapped_column(String(120))
    process: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "process_no", name="uq_material_process_no"),
        CheckConstraint("length(trim(process)) > 0"),
    )


class MaterialBatch(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "material_batches"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    spec_id: Mapped[str] = mapped_column(ForeignKey("material_specifications.id"), nullable=False)
    batch_no: Mapped[str] = mapped_column(String(120), nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "spec_id", "batch_no", name="uq_material_batch"),
        CheckConstraint("length(trim(batch_no)) > 0"),
    )


class MaterialRecord(IdMixin, CreatedAtMixin, Base):
    """Immutable material-use event. A correction or withdrawal points to one prior event."""

    __tablename__ = "material_records"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), nullable=False)
    revision_id: Mapped[str] = mapped_column(ForeignKey("object_revisions.id"), nullable=False)
    spec_id: Mapped[str] = mapped_column(ForeignKey("material_specifications.id"), nullable=False)
    process_id: Mapped[str | None] = mapped_column(ForeignKey("material_processes.id"))
    batch_id: Mapped[str | None] = mapped_column(ForeignKey("material_batches.id"))
    layer_order: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[str | None] = mapped_column(String(200))
    sample_id: Mapped[str | None] = mapped_column(ForeignKey("samples.id"))
    witness: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str | None] = mapped_column(Text)
    inspection_status: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("material_records.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(ForeignKey("principals.id"), nullable=False)

    __table_args__ = (
        UniqueConstraint("supersedes_id", name="uq_material_successor"),
        CheckConstraint("layer_order IS NULL OR layer_order >= 0"),
        CheckConstraint("inspection_status IN ('unverified','pending','received','failed')"),
        CheckConstraint("inspection_status IN ('unverified','pending') OR "
                        "(source IS NOT NULL AND length(trim(source)) > 0)"),
        CheckConstraint("(action = 'add' AND supersedes_id IS NULL) OR "
                        "(action IN ('correct','withdraw') AND supersedes_id IS NOT NULL "
                        "AND supersedes_id <> id AND reason IS NOT NULL AND length(trim(reason)) > 0)"),
        Index("idx_material_object_revision", "object_id", "revision_id", "created_at"),
        Index("idx_material_batch", "batch_id"),
        Index("idx_material_sample", "sample_id"),
    )


class OutboxEvent(IdMixin, Base):
    __tablename__ = "outbox_events"

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(60), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(80), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index(
            "idx_outbox_pending",
            "published_at",
            sqlite_where=text("published_at IS NULL"),
            postgresql_where=text("published_at IS NULL"),
        ),
    )
