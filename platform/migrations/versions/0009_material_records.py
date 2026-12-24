"""Project material specifications, processes, batches, and object revision history.

Revision ID: 0009_material_records
Revises: 0008_impact_override

The bootstrap migration and local development mode both use create_all(). The
upgrade below also handles a genuine earlier database without these four tables.
No specifications, lots, measurements or decisions are seeded.
"""
from alembic import op
import sqlalchemy as sa


revision = "0009_material_records"
down_revision = "0008_impact_override"
branch_labels = None
depends_on = None

TABLES = ("material_specifications", "material_processes", "material_batches", "material_records")


def _ref(name, target, optional=False):
    return sa.Column(name, sa.String(80), sa.ForeignKey(target + ".id"), nullable=optional)


def _create(name, *items):
    columns = [
        *items, sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]
    inspector = sa.inspect(op.get_bind())
    if name not in inspector.get_table_names():
        op.create_table(name, *columns)
        return
    # Avoid stamping an unrelated, incompatible table as migrated.
    actual = {c["name"] for c in inspector.get_columns(name)}
    expected = {c.name for c in columns if isinstance(c, sa.Column)}
    if (actual != expected or inspector.get_pk_constraint(name)["constrained_columns"] != ["id"]):
        raise RuntimeError("Unexpected existing table: " + name)
    uniques = {tuple(c["column_names"]) for c in inspector.get_unique_constraints(name)}
    for item in columns:
        if isinstance(item, sa.UniqueConstraint) and tuple(item.info["fields"]) not in uniques:
            raise RuntimeError("Missing uniqueness protection: " + name)


def _unique(name, *fields):
    return sa.UniqueConstraint(*fields, name=name, info={"fields": fields})


def upgrade():
    _create("material_specifications",
        _ref("project_id", "projects"),
        sa.Column("spec_no", sa.String(120)),
        sa.Column("material", sa.String(200), nullable=False),
        sa.Column("grade", sa.String(200)),
        _unique("uq_material_spec_no", "project_id", "spec_no"),
        sa.CheckConstraint("length(trim(material)) > 0"))
    _create("material_processes",
        _ref("project_id", "projects"),
        sa.Column("process_no", sa.String(120)),
        sa.Column("process", sa.Text, nullable=False),
        _unique("uq_material_process_no", "project_id", "process_no"),
        sa.CheckConstraint("length(trim(process)) > 0"))
    _create("material_batches",
        _ref("project_id", "projects"),
        _ref("spec_id", "material_specifications"),
        sa.Column("batch_no", sa.String(120), nullable=False),
        _unique("uq_material_batch", "project_id", "spec_id", "batch_no"),
        sa.CheckConstraint("length(trim(batch_no)) > 0"))
    _create("material_records",
        _ref("project_id", "projects"),
        _ref("object_id", "objects"),
        _ref("revision_id", "object_revisions"),
        _ref("spec_id", "material_specifications"),
        _ref("process_id", "material_processes", True),
        _ref("batch_id", "material_batches", True),
        sa.Column("layer_order", sa.Integer),
        sa.Column("position", sa.String(200)),
        _ref("sample_id", "samples", True),
        sa.Column("witness", sa.String(200)),
        sa.Column("source", sa.Text),
        sa.Column("inspection_status", sa.String(20), nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("action", sa.String(20), nullable=False),
        _ref("supersedes_id", "material_records", True),
        sa.Column("reason", sa.Text),
        _ref("actor_id", "principals"),
        _unique("uq_material_successor", "supersedes_id"),
        sa.CheckConstraint("layer_order IS NULL OR layer_order >= 0"),
        sa.CheckConstraint("inspection_status IN ('unverified','pending','received','failed')"),
        sa.CheckConstraint("inspection_status IN ('unverified','pending') OR "
                           "(source IS NOT NULL AND length(trim(source)) > 0)"),
        sa.CheckConstraint("(action = 'add' AND supersedes_id IS NULL) OR "
                           "(action IN ('correct','withdraw') AND supersedes_id IS NOT NULL "
                           "AND supersedes_id <> id AND reason IS NOT NULL AND length(trim(reason)) > 0)"))
    existing = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("material_records")}
    for name, fields in [
        ("idx_material_object_revision", ["object_id", "revision_id", "created_at"]),
        ("idx_material_batch", ["batch_id"]), ("idx_material_sample", ["sample_id"]),
    ]:
        if name not in existing:
            op.create_index(name, "material_records", fields)


def downgrade():
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    for name in TABLES:
        if name in existing and bind.execute(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1)).first():
            raise RuntimeError("Refusing to discard material records. Archive and reconcile them before downgrade.")
    for name in reversed(TABLES):
        if name in existing:
            op.drop_table(name)
