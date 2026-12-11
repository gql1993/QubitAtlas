"""Audit events must reject updates and deletes at the database level."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, func, select, update
from sqlalchemy.orm import sessionmaker

from app.v2.models import AuditEvent


PLATFORM_DIR = Path(__file__).resolve().parents[1]


def _alembic_config(db_path: Path, monkeypatch) -> Config:
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("PLATFORM_DATABASE_URL", url)
    config = Config(str(PLATFORM_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PLATFORM_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def test_audit_events_reject_update_and_delete(tmp_path, monkeypatch):
    db_path = tmp_path / "audit.db"
    config = _alembic_config(db_path, monkeypatch)
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as session:
        session.add(
            AuditEvent(
                id="EVT-IMMUTABLE-1",
                actor_id="USR-SYSTEM",
                action="test_event",
                entity_type="test",
                entity_id="X",
                result="success",
            )
        )
        session.commit()

    with factory() as session:
        with pytest.raises(Exception):
            session.execute(
                update(AuditEvent)
                .where(AuditEvent.id == "EVT-IMMUTABLE-1")
                .values(action="tampered")
            )
            session.commit()
        session.rollback()

    with factory() as session:
        with pytest.raises(Exception):
            session.execute(
                delete(AuditEvent).where(AuditEvent.id == "EVT-IMMUTABLE-1")
            )
            session.commit()
        session.rollback()

    with factory() as session:
        count = session.scalar(select(func.count()).select_from(AuditEvent))
        assert count == 1
        event = session.get(AuditEvent, "EVT-IMMUTABLE-1")
        assert event is not None
        assert event.action == "test_event"
    engine.dispose()
