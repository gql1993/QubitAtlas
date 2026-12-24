"""PostgreSQL migration rehearsal.

Requires an empty database. Set:

    PLATFORM_POSTGRES_URL=postgresql+psycopg://postgres:postgres@localhost:5432/postgres

The script runs Alembic 0001->0009, checks the target table set and reference
rows, and verifies that the audit append-only trigger rejects an UPDATE. It is
safe to run against a throwaway CI database, not against a populated one.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError


PLATFORM_DIR = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = 61  # 60 target tables + alembic_version
MATERIAL_TABLES = {"material_specifications", "material_processes", "material_batches", "material_records"}


def main() -> int:
    url = os.getenv("PLATFORM_POSTGRES_URL", "").strip()
    if not url:
        print("PLATFORM_POSTGRES_URL is required", file=sys.stderr)
        return 2
    os.environ["PLATFORM_DATABASE_URL"] = url

    config = Config(str(PLATFORM_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PLATFORM_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")

    engine = create_engine(url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        version = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        projects = connection.execute(text("SELECT COUNT(*) FROM projects")).scalar_one()
        configs = connection.execute(
            text("SELECT COUNT(*) FROM configurations")
        ).scalar_one()
        principals = connection.execute(
            text("SELECT COUNT(*) FROM principals")
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO audit_events (id, action, entity_type, entity_id, result) "
                "VALUES ('EVT-PG-REHEARSAL', 'rehearsal', 'test', 'X', 'success')"
            )
        )

    trigger_blocked = False
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE audit_events SET action = 'tampered' "
                    "WHERE id = 'EVT-PG-REHEARSAL'"
                )
            )
    except DBAPIError:
        trigger_blocked = True

    report = {
        "ok": (
            len(tables) == EXPECTED_TABLES
            and MATERIAL_TABLES <= tables
            and version == "0009_material_records"
            and projects == 1
            and configs == 3
            and principals == 1
            and trigger_blocked
        ),
        "version": version,
        "table_count": len(tables),
        "expected_table_count": EXPECTED_TABLES,
        "projects": projects,
        "configurations": configs,
        "principals": principals,
        "audit_trigger_blocked_update": trigger_blocked,
    }
    engine.dispose()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
