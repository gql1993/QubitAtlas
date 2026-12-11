"""Backup and restore helpers for the V0.2 platform database.

SQLite backups use the online backup API, so a running development server can
be copied without stopping it. PostgreSQL backups shell out to ``pg_dump`` and
``pg_restore`` with an argument vector (never a shell). Every backup writes a
manifest with the SHA-256 digest; restore verifies the digest before writing.

The module is intentionally independent of the ORM so it also works on an empty
or legacy database.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _redacted_url(database_url: str) -> str:
    parts = urlsplit(database_url)
    if parts.password is None:
        return database_url
    netloc = f"{parts.username or ''}:***@{parts.hostname or ''}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def sqlite_path(database_url: str) -> Path:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise ValueError("not a sqlite:/// database URL")
    raw = database_url[len(prefix):]
    if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
        raise ValueError("in-memory databases cannot be backed up")
    return Path(raw)


def _schema_revision(path: Path) -> str | None:
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            row = connection.execute(
                "SELECT version_num FROM alembic_version LIMIT 1"
            ).fetchone()
            return str(row[0]) if row else None
        finally:
            connection.close()
    except sqlite3.Error:
        return None


def _directory_stats(path: Path) -> tuple[int, int]:
    files = 0
    size = 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            size += item.stat().st_size
    return files, size


def _write_manifest(out_dir: Path, manifest: dict[str, Any]) -> Path:
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def backup_sqlite(
    database_url: str,
    out_dir: str | Path,
    *,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    source_path = sqlite_path(database_url)
    if not source_path.is_file():
        raise FileNotFoundError(f"database does not exist: {source_path}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "database.sqlite3"

    source = sqlite3.connect(str(source_path))
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    manifest: dict[str, Any] = {
        "format": "platform-v2-backup/1",
        "kind": "sqlite",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database_url": _redacted_url(database_url),
        "database_file": target.name,
        "database_sha256": sha256_file(target),
        "database_bytes": target.stat().st_size,
        "schema_revision": _schema_revision(target),
        "data_dir": None,
    }
    if data_dir is not None:
        source_data = Path(data_dir)
        if source_data.is_dir():
            destination_data = out / "data"
            if destination_data.exists():
                shutil.rmtree(destination_data)
            shutil.copytree(source_data, destination_data)
            files, size = _directory_stats(destination_data)
            manifest["data_dir"] = "data"
            manifest["data_files"] = files
            manifest["data_bytes"] = size
    _write_manifest(out, manifest)
    return manifest


def load_manifest(manifest_path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if data.get("format") != "platform-v2-backup/1":
        raise ValueError("unsupported backup manifest format")
    return data


def restore_sqlite(
    manifest_path: str | Path,
    target_path: str | Path,
    *,
    force: bool = False,
    restore_data_dir: str | Path | None = None,
) -> dict[str, Any]:
    manifest_path = Path(manifest_path)
    manifest = load_manifest(manifest_path)
    if manifest.get("kind") != "sqlite":
        raise ValueError("manifest is not a SQLite backup")
    backup_file = manifest_path.parent / manifest["database_file"]
    if not backup_file.is_file():
        raise FileNotFoundError(f"backup database missing: {backup_file}")
    expected = manifest["database_sha256"]
    actual = sha256_file(backup_file)
    if actual != expected:
        raise ValueError("backup digest mismatch; refusing to restore")

    target = Path(target_path)
    if target.exists() and not force:
        raise FileExistsError(f"target exists; pass force=True to replace: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_file, target)
    if sha256_file(target) != expected:
        raise ValueError("restored database digest mismatch")

    restored_data = None
    if restore_data_dir is not None and manifest.get("data_dir"):
        destination = Path(restore_data_dir)
        if destination.exists():
            if not force:
                raise FileExistsError(
                    f"data directory exists; pass force=True to replace: {destination}"
                )
            shutil.rmtree(destination)
        shutil.copytree(manifest_path.parent / manifest["data_dir"], destination)
        restored_data = str(destination)
    return {
        "restored": str(target),
        "database_sha256": expected,
        "schema_revision": manifest.get("schema_revision"),
        "data_dir": restored_data,
    }


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise FileNotFoundError(f"{name} is not available on PATH")
    return path


def backup_postgres(
    database_url: str, out_dir: str | Path
) -> dict[str, Any]:
    pg_dump = _require_tool("pg_dump")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "database.dump"
    subprocess.run(
        [
            pg_dump,
            "--format=custom",
            "--no-owner",
            "--file",
            str(target),
            database_url,
        ],
        check=True,
        capture_output=True,
    )
    manifest = {
        "format": "platform-v2-backup/1",
        "kind": "postgres",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database_url": _redacted_url(database_url),
        "database_file": target.name,
        "database_sha256": sha256_file(target),
        "database_bytes": target.stat().st_size,
        "data_dir": None,
    }
    _write_manifest(out, manifest)
    return manifest


def restore_postgres(
    manifest_path: str | Path,
    database_url: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    if not force:
        raise ValueError("PostgreSQL restore is destructive; pass force=True")
    pg_restore = _require_tool("pg_restore")
    manifest_path = Path(manifest_path)
    manifest = load_manifest(manifest_path)
    if manifest.get("kind") != "postgres":
        raise ValueError("manifest is not a PostgreSQL backup")
    backup_file = manifest_path.parent / manifest["database_file"]
    if not backup_file.is_file():
        raise FileNotFoundError(f"backup file missing: {backup_file}")
    expected = manifest["database_sha256"]
    if sha256_file(backup_file) != expected:
        raise ValueError("backup digest mismatch; refusing to restore")
    subprocess.run(
        [
            pg_restore,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--dbname",
            database_url,
            str(backup_file),
        ],
        check=True,
        capture_output=True,
    )
    return {
        "restored": _redacted_url(database_url),
        "database_sha256": expected,
    }
