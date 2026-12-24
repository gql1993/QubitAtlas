"""Compile the target metadata against the PostgreSQL dialect.

This does not connect to a server. It catches DDL constructs that SQLite
accepts but PostgreSQL rejects before the CI postgres job runs.
"""

from __future__ import annotations

from sqlalchemy import create_mock_engine

from app.v2.models import Base


def test_target_schema_compiles_for_postgresql():
    statements: list[str] = []

    def dump(sql, *multiparams, **params):
        statements.append(str(sql.compile(dialect=engine.dialect)).strip())

    engine = create_mock_engine("postgresql+psycopg://", dump)
    Base.metadata.create_all(engine, checkfirst=False)

    tables = [statement for statement in statements if statement.startswith("CREATE TABLE")]
    assert len(tables) == 60
    assert any("CREATE TABLE material_records" in statement and "uq_material_successor" in statement
               for statement in tables)
    assert sum("JSONB" in statement for statement in statements) > 0
    assert any("CREATE UNIQUE INDEX" in statement for statement in statements)
    assert any("CREATE INDEX" in statement for statement in statements)
    assert any("CREATE TABLE objects" in statement for statement in statements)
    assert any("CREATE TABLE audit_events" in statement for statement in statements)
