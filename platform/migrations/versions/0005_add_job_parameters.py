"""Add the persisted job parameter snapshot.

Revision ID: 0005_add_job_parameters
Revises: 0004_structure_model_deliveries
Create Date: 2026-12-11

Fresh databases already get the column from the target metadata; this revision
adds it to databases created before the job API was introduced.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

from app.v2.models import JSONType


revision = "0005_add_job_parameters"
down_revision = "0004_structure_model_deliveries"
branch_labels = None
depends_on = None


def _has_parameters(bind) -> bool:
    return "parameters" in {
        column["name"] for column in inspect(bind).get_columns("jobs")
    }


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_parameters(bind):
        op.add_column(
            "jobs",
            sa.Column(
                "parameters",
                JSONType,
                nullable=False,
                server_default=sa.text("'{}'"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_parameters(bind):
        op.drop_column("jobs", "parameters")
