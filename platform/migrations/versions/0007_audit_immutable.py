"""Make audit_events append-only at the database level.

Revision ID: 0007_audit_immutable
Revises: 0006_add_release_job_id
Create Date: 2026-12-11

SQLite uses BEFORE UPDATE/DELETE triggers with RAISE(ABORT). PostgreSQL uses a
plpgsql trigger function. Application code already only inserts audit events;
this migration makes accidental updates and deletes fail loudly.
"""

from __future__ import annotations

from alembic import op


revision = "0007_audit_immutable"
down_revision = "0006_add_release_job_id"
branch_labels = None
depends_on = None


SQLITE_UPGRADE = [
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_update
    BEFORE UPDATE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_delete
    BEFORE DELETE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only');
    END
    """,
]

SQLITE_DOWNGRADE = [
    "DROP TRIGGER IF EXISTS trg_audit_events_no_update",
    "DROP TRIGGER IF EXISTS trg_audit_events_no_delete",
]

POSTGRES_UPGRADE = [
    """
    CREATE OR REPLACE FUNCTION forbid_audit_mutation() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'audit_events is append-only';
    END;
    $$ LANGUAGE plpgsql
    """,
    """
    DROP TRIGGER IF EXISTS trg_audit_events_no_update ON audit_events;
    CREATE TRIGGER trg_audit_events_no_update
    BEFORE UPDATE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION forbid_audit_mutation()
    """,
    """
    DROP TRIGGER IF EXISTS trg_audit_events_no_delete ON audit_events;
    CREATE TRIGGER trg_audit_events_no_delete
    BEFORE DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION forbid_audit_mutation()
    """,
]

POSTGRES_DOWNGRADE = [
    "DROP TRIGGER IF EXISTS trg_audit_events_no_update ON audit_events",
    "DROP TRIGGER IF EXISTS trg_audit_events_no_delete ON audit_events",
    "DROP FUNCTION IF EXISTS forbid_audit_mutation()",
]


def upgrade() -> None:
    bind = op.get_bind()
    statements = SQLITE_UPGRADE if bind.dialect.name == "sqlite" else POSTGRES_UPGRADE
    for statement in statements:
        bind.exec_driver_sql(statement)


def downgrade() -> None:
    bind = op.get_bind()
    statements = (
        SQLITE_DOWNGRADE if bind.dialect.name == "sqlite" else POSTGRES_DOWNGRADE
    )
    for statement in statements:
        bind.exec_driver_sql(statement)
