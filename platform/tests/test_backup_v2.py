"""SQLite backup/restore helpers for the V0.2 platform."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.v2.backup import (
    backup_sqlite,
    load_manifest,
    restore_sqlite,
    sqlite_path,
)


def _make_db(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        connection.execute("INSERT INTO items (name) VALUES ('SQ-01')")
        connection.commit()
    finally:
        connection.close()


def test_sqlite_backup_and_restore(tmp_path):
    source = tmp_path / "source.db"
    _make_db(source)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "artifact.bin").write_bytes(b"artifact-bytes")

    out = tmp_path / "backup"
    manifest = backup_sqlite(
        f"sqlite:///{source.as_posix()}", out, data_dir=data_dir
    )
    assert manifest["kind"] == "sqlite"
    assert manifest["database_bytes"] > 0
    assert manifest["data_files"] == 1
    assert manifest["data_bytes"] == len(b"artifact-bytes")
    assert (out / "database.sqlite3").is_file()
    assert load_manifest(out / "manifest.json")["database_sha256"] == manifest[
        "database_sha256"
    ]

    target = tmp_path / "restored" / "platform_v2.db"
    report = restore_sqlite(
        out / "manifest.json",
        target,
        restore_data_dir=tmp_path / "restored_data",
    )
    assert report["database_sha256"] == manifest["database_sha256"]
    connection = sqlite3.connect(target)
    try:
        assert connection.execute("SELECT name FROM items").fetchone() == ("SQ-01",)
    finally:
        connection.close()
    assert (tmp_path / "restored_data" / "artifact.bin").read_bytes() == b"artifact-bytes"

    with pytest.raises(FileExistsError):
        restore_sqlite(out / "manifest.json", target)
    assert restore_sqlite(
        out / "manifest.json", target, force=True
    )["restored"] == str(target)


def test_restore_rejects_tampered_backup(tmp_path):
    source = tmp_path / "source.db"
    _make_db(source)
    out = tmp_path / "backup"
    backup_sqlite(f"sqlite:///{source.as_posix()}", out)
    (out / "database.sqlite3").write_bytes(b"tampered")

    with pytest.raises(ValueError, match="digest"):
        restore_sqlite(out / "manifest.json", tmp_path / "target.db")
    assert not (tmp_path / "target.db").exists()


def test_sqlite_path_validation():
    with pytest.raises(ValueError):
        sqlite_path("sqlite:///:memory:")
    with pytest.raises(ValueError):
        sqlite_path("postgresql://db.example/platform")
    assert sqlite_path("sqlite:///data/platform_v2.sqlite3") == Path(
        "data/platform_v2.sqlite3"
    )
