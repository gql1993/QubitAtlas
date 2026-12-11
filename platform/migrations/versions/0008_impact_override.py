"""Record engineer overrides on impact items.

Revision ID: 0008_impact_override
Revises: 0007_audit_immutable
Create Date: 2026-12-11

An override keeps the generated classification, the engineer's replacement,
the actor, the timestamp and the note so reviewers can distinguish the rule
engine result from a human judgement. ``classification`` always holds the
effective value; ``original_classification`` is null until an override occurs.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "0008_impact_override"
down_revision = "0007_audit_immutable"
branch_labels = None
depends_on = None


COLUMNS = [
    ("original_classification", sa.String(20)),
    ("overridden_by", sa.String(80)),
    ("overridden_at", sa.DateTime(timezone=True)),
    ("override_note", sa.Text),
]


def _existing_columns(bind) -> set[str]:
    return {
        column["name"]
        for column in inspect(bind).get_columns("impact_items")
    }


def upgrade() -> None:
    # Fresh databases already get these columns from the target metadata;
    # only databases created before the override API need the ALTER.
    bind = op.get_bind()
    existing = _existing_columns(bind)
    missing = [(name, type_) for name, type_ in COLUMNS if name not in existing]
    if not missing:
        return
    with op.batch_alter_table("impact_items") as batch:
        for name, type_ in missing:
            batch.add_column(sa.Column(name, type_))


def downgrade() -> None:
    bind = op.get_bind()
    existing = _existing_columns(bind)
    present = [name for name, _ in COLUMNS if name in existing]
    if not present:
        return
    with op.batch_alter_table("impact_items") as batch:
        for name in present:
            batch.drop_column(name)
