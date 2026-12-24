"""Alembic baseline and backfill smoke tests for SQLite databases."""

from __future__ import annotations

import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.models import Base as LegacyBase


PLATFORM_DIR = Path(__file__).resolve().parents[1]


def _alembic_config(db_path: Path, monkeypatch) -> Config:
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("PLATFORM_DATABASE_URL", url)
    config = Config(str(PLATFORM_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PLATFORM_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def _create_legacy_db(db_path: Path) -> None:
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    LegacyBase.metadata.create_all(engine)
    sha = "b" * 64
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO object_nodes "
                "(id, parent_id, level, kind, name, status, summary) VALUES "
                "('qc', NULL, 0, '整机', 'QC', '参考', ''), "
                "('qpu', 'qc', 1, '分系统', 'QPU', '参考', '')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO artifacts "
                "(sha256, filename, media_type, byte_size, created_at) "
                "VALUES (:sha, 'timing.dxf', 'application/dxf', 12, '2026-12-09 10:00:00')"
            ),
            {"sha": sha},
        )
        connection.execute(
            text(
                "INSERT INTO drawings "
                "(id, number, title, kind, object_id, source_hint, status, tool_route, "
                " current_revision, candidate_revision, created_at) "
                "VALUES ('DWG-LEG-1', 'LEG-1', 'Legacy timing', 'test_timing', 'qc', "
                " 'legacy', 'candidate_review', 'test', NULL, 'REV-LEG-1', "
                " '2026-12-09 10:00:00')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO drawing_revisions "
                "(id, drawing_id, parent_revision_id, change_id, source_revision, "
                " artifact_sha, filename, notes, status, created_at) "
                "VALUES ('REV-LEG-1', 'DWG-LEG-1', NULL, NULL, 'A', :sha, "
                " 'timing.dxf', 'legacy', 'candidate_unverified', '2026-12-09 10:00:00')"
            ),
            {"sha": sha},
        )
        connection.execute(
            text(
                "INSERT INTO port_connections "
                "(id, from_object_id, to_object_id, from_port, to_port, medium, status) "
                "VALUES ('XY-LEG-1', 'qc', 'qpu', 'QC.OUT', 'QPU.IN', '微波', '待工程核验')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO model_deliveries "
                "(id, from_object_id, to_object_id, output, input, condition, status) "
                "VALUES ('DEL-LEG-1', 'qc', 'qpu', 'Ic [A]、Rn [Ω]', 'EJ_eff(Φ)', "
                " 'test condition', '待标定'), "
                "('DEL-LEG-2', 'qpu', 'qc', 'f01 [GHz]、非谐性', '整机预算', "
                " 'test condition', '待标定')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO samples "
                "(id, object_id, serial_number, notes, created_at) "
                "VALUES ('SMP-LEG-1', 'qpu', 'serial-1', '', '2026-12-09 10:00:00')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO measurements "
                "(id, sample_id, object_id, kind, measured_at, temperature_k, power_dbm, "
                " reference_plane, artifact_sha, filename, drawing_revision_id, "
                " simulation_run_id, notes, created_at) "
                "VALUES ('MEA-LEG-1', 'SMP-LEG-1', 'qpu', 'rabi', '2026-12-09T10:30:00+00:00', "
                " 0.018, -112, 'QPU input', :sha, 'timing.dxf', 'REV-LEG-1', NULL, '', "
                " '2026-12-09 10:30:00')"
            ),
            {"sha": sha},
        )
    engine.dispose()


def _count(connection, table: str) -> int:
    return connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()


def test_empty_database_upgrades_to_target_schema(tmp_path, monkeypatch):
    db_path = tmp_path / "empty.db"
    config = _alembic_config(db_path, monkeypatch)

    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "alembic_version" in tables
    assert "objects" in tables
    assert "impact_items" in tables
    assert "test_recipes" in tables
    assert "legacy_object_nodes" not in tables
    assert len(tables) == 61  # 60 target tables + alembic_version
    assert {"material_specifications", "material_processes", "material_batches", "material_records"} <= tables
    with engine.connect() as connection:
        assert _count(connection, "projects") == 1
        assert _count(connection, "configurations") == 3
        assert _count(connection, "principals") == 1
        assert _count(connection, "objects") == 0
        assert _count(connection, "material_records") == 0
    engine.dispose()


def test_impact_override_columns_roundtrip(tmp_path, monkeypatch):
    db_path = tmp_path / "impact_override.db"
    config = _alembic_config(db_path, monkeypatch)
    expected = {
        "original_classification",
        "overridden_by",
        "overridden_at",
        "override_note",
    }

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    columns = {
        column["name"] for column in inspect(engine).get_columns("impact_items")
    }
    assert expected <= columns
    engine.dispose()

    command.downgrade(config, "0007_audit_immutable")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    columns = {
        column["name"] for column in inspect(engine).get_columns("impact_items")
    }
    assert not (expected & columns)
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    columns = {
        column["name"] for column in inspect(engine).get_columns("impact_items")
    }
    assert expected <= columns
    engine.dispose()


def test_existing_mvp_database_is_preserved_and_backfilled(tmp_path, monkeypatch):
    db_path = tmp_path / "existing.db"
    _create_legacy_db(db_path)

    config = _alembic_config(db_path, monkeypatch)
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "legacy_object_nodes" in tables
    assert "objects" in tables
    with engine.connect() as connection:
        # Legacy data remains intact.
        assert _count(connection, "legacy_object_nodes") == 2
        assert _count(connection, "legacy_drawing_revisions") == 1

        # Target tables are backfilled.
        assert _count(connection, "objects") == 2
        assert _count(connection, "object_revisions") == 2
        assert _count(connection, "drawings") == 1
        assert _count(connection, "drawing_revisions") == 1
        assert _count(connection, "artifacts") == 1
        assert _count(connection, "ports") == 2
        assert _count(connection, "port_revisions") == 2
        assert _count(connection, "connections") == 1
        assert _count(connection, "model_contracts") == 2
        assert _count(connection, "delivery_edges") == 2
        assert _count(connection, "samples") == 1
        assert _count(connection, "measurement_runs") == 1
        assert _count(connection, "artifact_links") >= 2

        outputs = json.loads(
            connection.execute(
                text(
                    "SELECT outputs FROM model_contract_revisions "
                    "WHERE id = 'MCREV-LEG-qc-0001'"
                )
            ).scalar_one()
        )
        by_name = {entry["name"]: entry for entry in outputs}
        assert by_name["Ic"]["unit"] == "A"
        assert by_name["Ic"]["quantity"] == "current"
        assert by_name["Rn"]["unit"] == "Ω"
        assert by_name["Rn"]["quantity"] == "resistance"
        assert all(entry["adjudication_status"] == "pending" for entry in outputs)

        inputs = json.loads(
            connection.execute(
                text(
                    "SELECT inputs FROM model_contract_revisions "
                    "WHERE id = 'MCREV-LEG-qpu-0001'"
                )
            ).scalar_one()
        )
        assert inputs[0]["name"] == "EJ_eff"
        assert inputs[0]["quantity"] == "energy"

        conditions = json.loads(
            connection.execute(
                text(
                    "SELECT conditions FROM model_contract_revisions "
                    "WHERE id = 'MCREV-LEG-qc-0001'"
                )
            ).scalar_one()
        )
        assert conditions["source"] == "legacy_model_delivery"
        assert conditions["calibrated"] is False

        # qpu is both a "to" contract (DEL-LEG-1) and a "from" contract
        # (DEL-LEG-2); both sides must be present after the merge.
        qpu_outputs = json.loads(
            connection.execute(
                text(
                    "SELECT outputs FROM model_contract_revisions "
                    "WHERE id = 'MCREV-LEG-qpu-0001'"
                )
            ).scalar_one()
        )
        qpu_by_name = {entry["name"]: entry for entry in qpu_outputs}
        assert set(qpu_by_name) == {"f01", "非谐性"}
        assert qpu_by_name["f01"]["unit"] == "GHz"
        assert qpu_by_name["f01"]["quantity"] == "frequency"

        qc_inputs = json.loads(
            connection.execute(
                text(
                    "SELECT inputs FROM model_contract_revisions "
                    "WHERE id = 'MCREV-LEG-qc-0001'"
                )
            ).scalar_one()
        )
        assert any(entry["name"] == "整机预算" for entry in qc_inputs)

        status = connection.execute(
            text("SELECT status FROM drawing_revisions WHERE id = 'REV-LEG-1'")
        ).scalar_one()
        assert status == "candidate"

        connection_id = connection.execute(
            text("SELECT status FROM connections WHERE id = 'CONN-LEG-XY-LEG-1'")
        ).scalar_one()
        assert connection_id == "recorded"

        # A measurement may only keep a verified drawing revision.
        linked = connection.execute(
            text("SELECT drawing_revision_id FROM measurement_runs WHERE id = 'MEA-LEG-1'")
        ).scalar_one()
        assert linked is None
    engine.dispose()


def test_downgrade_restores_legacy_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "downgrade.db"
    _create_legacy_db(db_path)

    config = _alembic_config(db_path, monkeypatch)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "object_nodes" in tables
    assert "objects" not in tables
    with engine.connect() as connection:
        assert _count(connection, "object_nodes") == 2
        assert _count(connection, "drawings") == 1
        assert _count(connection, "drawing_revisions") == 1
    engine.dispose()
