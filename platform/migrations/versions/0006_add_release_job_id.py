"""Link drawing releases to the CAD job that produced their PDF.

Revision ID: 0006_add_release_job_id
Revises: 0005_add_job_parameters
Create Date: 2026-12-11
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0006_add_release_job_id"
down_revision = "0005_add_job_parameters"
branch_labels = None
depends_on = None


def _has_job_id(bind) -> bool:
    return "job_id" in {
        column["name"] for column in inspect(bind).get_columns("drawing_releases")
    }


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_job_id(bind):
        with op.batch_alter_table("drawing_releases") as batch:
            batch.add_column(
                sa.Column("job_id", sa.String(length=80), nullable=True)
            )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_job_id(bind):
        with op.batch_alter_table("drawing_releases") as batch:
            batch.drop_column("job_id")
