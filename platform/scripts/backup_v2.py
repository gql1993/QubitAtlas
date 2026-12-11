"""Backup and restore the V0.2 database.

Examples (run from ``platform/``):

    python scripts/backup_v2.py backup --out backups/2026-12-11 --include-data
    python scripts/backup_v2.py restore --manifest backups/2026-12-11/manifest.json \
        --database-url sqlite:///restored/platform_v2.sqlite3 --force

PostgreSQL backups require ``pg_dump``/``pg_restore`` on PATH. Restore is
intentionally destructive for PostgreSQL and requires ``--force``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.backup import (  # noqa: E402
    backup_postgres,
    backup_sqlite,
    restore_postgres,
    restore_sqlite,
    sqlite_path,
)

DEFAULT_URL = "sqlite:///data/platform_v2.sqlite3"


def _database_url(explicit: str | None) -> str:
    return (
        explicit
        or os.getenv("PLATFORM_V2_DATABASE_URL")
        or DEFAULT_URL
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backup and restore the V0.2 platform database."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    backup_parser = sub.add_parser("backup", help="write a database backup")
    backup_parser.add_argument("--database-url", default=None)
    backup_parser.add_argument("--out", required=True)
    backup_parser.add_argument("--data-dir", default="data")
    backup_parser.add_argument(
        "--include-data",
        action="store_true",
        help="also copy the artifact data directory",
    )

    restore_parser = sub.add_parser("restore", help="restore a database backup")
    restore_parser.add_argument("--manifest", required=True)
    restore_parser.add_argument(
        "--database-url",
        required=True,
        help="target database URL; restore refuses to run without an explicit target",
    )
    restore_parser.add_argument("--data-dir", default=None)
    restore_parser.add_argument(
        "--force", action="store_true", help="replace an existing target"
    )

    args = parser.parse_args(argv)

    if args.command == "backup":
        url = _database_url(args.database_url)
        if url.startswith("sqlite:///"):
            report = backup_sqlite(
                url,
                args.out,
                data_dir=args.data_dir if args.include_data else None,
            )
        elif url.startswith(("postgresql://", "postgresql+")):
            report = backup_postgres(url, args.out)
        else:
            raise ValueError(f"unsupported database URL: {url}")
    else:
        url = args.database_url
        if url.startswith("sqlite:///"):
            report = restore_sqlite(
                args.manifest,
                sqlite_path(url),
                force=args.force,
                restore_data_dir=args.data_dir,
            )
        elif url.startswith(("postgresql://", "postgresql+")):
            report = restore_postgres(args.manifest, url, force=args.force)
        else:
            raise ValueError(f"unsupported database URL: {url}")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        FileNotFoundError,
        FileExistsError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
