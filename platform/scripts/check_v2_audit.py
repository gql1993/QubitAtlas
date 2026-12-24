"""Read-only SQLite inventory and optional V0.2 audit migration rehearsal.

    python -X utf8 scripts/check_v2_audit.py [--db data/platform_v2.sqlite3] [--rehearse]

Only a temporary clone may be migrated or challenged. Never issue Alembic
operations against an application URL or alter the source database.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.v2.seed import DUMMY_SHA  # noqa: E402

BEFORE_GUARDS = "0006_add_release_job_id"
GUARDS = {"trg_audit_events_no_update", "trg_audit_events_no_delete"}
MATERIAL_TABLES = {"material_specifications", "material_processes", "material_batches", "material_records"}
MATERIAL_INDEXES = {"idx_material_object_revision", "idx_material_batch", "idx_material_sample"}


def _ro(path: Path):
    conn = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    return closing(conn)


def _hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _metadata(db):
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    versioned = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
    ).fetchone()
    row = db.execute("SELECT version_num FROM alembic_version").fetchone() if versioned else None
    revision = row[0] if row else None
    triggers = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_events'"
    )}
    return {"revision": revision, "head": head, "at_head": revision == head,
            "missing_audit_triggers": sorted(GUARDS - triggers)}


def _schema(db):
    # A current create_all database has the same table and index definitions as
    # a clean 0006 bootstrap. Unknown layouts are not eligible for stamping.
    return {(kind, name): sql for kind, name, sql in db.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE type IN ('table','index','view') "
        "AND name NOT LIKE 'sqlite_%' AND tbl_name != 'alembic_version'"
    )}


def _inventory(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Foreign-key check failed")
    counts = {}
    for kind, name in sorted(_schema(db)):
        if kind == "table":
            quoted = name.replace('"', '""')
            counts[name] = db.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
    files = db.execute("SELECT sha256,byte_size FROM artifacts ORDER BY sha256").fetchall()
    return counts, files


def _copy(source, dest: Path):
    with closing(sqlite3.connect(dest)) as clone:
        source.backup(clone)


def _alembic(temp: Path, name: str, action: str, revision: str):
    # env.py reads PLATFORM_DATABASE_URL in preference to alembic.ini.
    # Both the temp directory and filename are entirely internal.
    url = "sqlite:///" + (temp / name).as_posix()
    subprocess.run(
        [sys.executable, "-m", "alembic", action, revision], check=True,
        env={**os.environ, "PLATFORM_DATABASE_URL": url, "PLATFORM_V2_DATABASE_URL": url},
        cwd=ROOT, stdout=sys.stderr,
    )


def _challenge(path: Path):
    # Only a record inserted for this probe inside a temporary transaction
    # is targeted. Nothing persists even if the protection is absent.
    key = "AUDIT-REHEARSAL-" + uuid4().hex
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN")
        try:
            db.execute(
                "INSERT INTO audit_events(id,action,result) VALUES(?, 'rehearsal', 'success')",
                (key,),
            )
            for sql in ("UPDATE audit_events SET action='other'", "DELETE FROM audit_events"):
                try:
                    db.execute(sql + " WHERE id=?", (key,))
                except sqlite3.IntegrityError as exc:
                    if "audit_events is append-only" not in str(exc):
                        raise
                else:
                    raise ValueError("Audit event mutation was not rejected")
        finally:
            db.rollback()
    return {"update_rejected": True, "delete_rejected": True}


def _restore_artifacts(source: Path, temp: Path, files):
    checked, dummy = 0, 0
    for digest, size in files:
        if digest == DUMMY_SHA:
            dummy += 1
            continue
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Invalid artifact digest")
        original = source / digest[:2] / digest
        backup = temp / "backup" / digest[:2] / digest
        restore = temp / "restore" / digest[:2] / digest
        for src, dst in ((original, backup), (backup, restore)):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            if dst.stat().st_size != size or _hash(dst) != digest:
                raise ValueError("Artifact size or SHA-256 mismatch: " + digest)
        checked += 1
    return {"restored_and_verified": checked, "excluded_placeholders": dummy}


def inspect(db_path: Path, rehearse: bool = False) -> dict:
    with tempfile.TemporaryDirectory(prefix="sq01-audit-") as td:
        temp = Path(td).resolve()
        backup, clone, restored = temp / "before.db", temp / "trial.db", temp / "restored.db"
        with _ro(db_path) as live:
            if not rehearse:
                return {"source": _metadata(live), "rehearsal": None}
            _copy(live, backup)
        with _ro(backup) as db:
            source = _metadata(db)
            counts, files = _inventory(db)
            schema = _schema(db)
            _copy(db, clone)
        artifacts = _restore_artifacts(db_path.parent / "artifacts", temp, files)
        method = "versioned_upgrade"
        if not source["revision"]:
            # Never run 0001 against the populated unversioned schema. It
            # recognizes similarly named tables as legacy MVP tables.
            _alembic(temp, "reference.db", "upgrade", BEFORE_GUARDS)
            with _ro(temp / "reference.db") as ref:
                reference = _schema(ref)
                # 0001 uses current metadata even when replayed to 0006. Accept
                # exactly two known create_all schemas, never arbitrary subsets.
                added = ({("table", name) for name in MATERIAL_TABLES}
                         | {("index", name) for name in MATERIAL_INDEXES})
                legacy = {key: sql for key, sql in reference.items() if key not in added}
                if not added <= reference.keys() or schema not in (reference, legacy):
                    raise ValueError("Unknown unversioned layout. No automatic stamp is safe.")
            _alembic(temp, clone.name, "stamp", BEFORE_GUARDS)
            method = "matching_create_all_clone_at_0006"
        _alembic(temp, clone.name, "upgrade", "head")
        added_tables = sorted(MATERIAL_TABLES - counts.keys())
        expected_counts = {**counts, **{name: 0 for name in added_tables}}
        with _ro(clone) as db:
            after = _metadata(db)
            if not after["at_head"] or after["missing_audit_triggers"]:
                raise ValueError("Migrated clone does not have the expected audit guards")
            if _inventory(db) != (expected_counts, files):
                raise ValueError("Migration changed business row counts or artifact metadata")
            _copy(db, restored)
        guards = _challenge(restored)
        with _ro(restored) as db:
            if _inventory(db) != (expected_counts, files) or _metadata(db) != after:
                raise ValueError("Restored database differs from the migration rehearsal")
        return {
            "source": source,
            "rehearsal": {
                "temporary_only": True, "method": method, "restored": after, **guards,
                "business_tables": len(counts), "business_rows": sum(counts.values()),
                "added_empty_tables": added_tables, "restored_business_tables": len(expected_counts),
                "audit_events": counts["audit_events"], "row_counts_match": True,
                "artifacts": artifacts,
            },
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "platform_v2.sqlite3")
    parser.add_argument("--rehearse", action="store_true")
    opts = parser.parse_args()
    result = inspect(opts.db.resolve(strict=True), opts.rehearse)
    print(json.dumps(result, indent=2))
    if not opts.rehearse and (not result["source"]["at_head"] or result["source"]["missing_audit_triggers"]):
        raise SystemExit(2)
