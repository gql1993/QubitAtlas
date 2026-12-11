"""Verify the 0002 backfill before any legacy tables are dropped.

Revision ID: 0003_verify_backfill
Revises: 0002_backfill_legacy
Create Date: 2026-12-11

This revision does not modify data. It fails the migration if the target tables
lost legacy rows, point at missing files, or link measurements to unverified
drawing revisions. Legacy tables stay in place; deleting them remains a
separate, explicitly approved operation.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import func, inspect, select, text

from app.v2 import models as m


revision = "0003_verify_backfill"
down_revision = "0002_backfill_legacy"
branch_labels = None
depends_on = None


def _count(bind, table) -> int:
    return bind.execute(select(func.count()).select_from(table)).scalar_one()


def _scalar_ids(bind, statement) -> list[str]:
    return [str(row[0]) for row in bind.execute(statement).all()]


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    issues: list[str] = []

    # 1. Legacy rows must not be lost.
    legacy_pairs = [
        ("legacy_object_nodes", m.Object),
        ("legacy_drawings", m.Drawing),
        ("legacy_drawing_revisions", m.DrawingRevision),
        ("legacy_artifacts", m.Artifact),
        ("legacy_samples", m.Sample),
        ("legacy_measurements", m.MeasurementRun),
    ]
    for legacy_name, target_model in legacy_pairs:
        if legacy_name not in tables:
            continue
        legacy_count = bind.execute(
            text(f"SELECT COUNT(*) FROM {legacy_name}")
        ).scalar_one()
        target_count = _count(bind, target_model.__table__)
        if target_count < legacy_count:
            issues.append(
                f"{legacy_name}: legacy={legacy_count}, target={target_count}"
            )

    if "legacy_port_connections" in tables:
        legacy_connections = bind.execute(
            text("SELECT COUNT(*) FROM legacy_port_connections")
        ).scalar_one()
        target_connections = _count(bind, m.Connection.__table__)
        if target_connections < legacy_connections:
            issues.append(
                "legacy_port_connections: target has fewer connections than legacy"
            )

    # 2. Every object must point at an existing current revision.
    missing_object_revision = _scalar_ids(
        bind,
        select(m.Object.id).where(
            (m.Object.current_revision_id.is_(None))
            | (~m.Object.current_revision_id.in_(select(m.ObjectRevision.id)))
        ),
    )
    if missing_object_revision:
        issues.append(f"objects without current revision: {missing_object_revision[:5]}")

    # 3. Every drawing revision must have its source artifact.
    missing_artifacts = _scalar_ids(
        bind,
        select(m.DrawingRevision.id).where(
            ~m.DrawingRevision.artifact_sha.in_(select(m.Artifact.sha256))
        ),
    )
    if missing_artifacts:
        issues.append(f"drawing revisions with missing artifacts: {missing_artifacts[:5]}")

    # 4. Every connection must point at existing port revisions.
    missing_connection_revisions = _scalar_ids(
        bind,
        select(m.Connection.id).where(
            (~m.Connection.from_port_revision_id.in_(select(m.PortRevision.id)))
            | (~m.Connection.to_port_revision_id.in_(select(m.PortRevision.id)))
        ),
    )
    if missing_connection_revisions:
        issues.append(
            f"connections with missing revisions: {missing_connection_revisions[:5]}"
        )

    # 5. Every measurement must have its raw artifact.
    missing_raw = _scalar_ids(
        bind,
        select(m.MeasurementRun.id).where(
            ~m.MeasurementRun.raw_artifact_sha.in_(select(m.Artifact.sha256))
        ),
    )
    if missing_raw:
        issues.append(f"measurements with missing raw artifacts: {missing_raw[:5]}")

    # 6. Measurements may only reference verified drawing revisions.
    unverified_links = _scalar_ids(
        bind,
        select(m.MeasurementRun.id)
        .join(
            m.DrawingRevision,
            m.DrawingRevision.id == m.MeasurementRun.drawing_revision_id,
        )
        .where(m.DrawingRevision.status != "verified"),
    )
    if unverified_links:
        issues.append(
            f"measurements linked to unverified drawings: {unverified_links[:5]}"
        )

    if issues:
        raise RuntimeError(
            "0003 backfill verification failed:\n- " + "\n- ".join(issues)
        )

    print("0003 backfill verification passed")


def downgrade() -> None:
    # Verification-only revision.
    pass
