"""Manage a project-local portable PostgreSQL 16 instance (Windows helper).

CI uses the PostgreSQL service from ``.github/workflows/ci.yml``; this script is
for a workstation without PostgreSQL installed. It downloads the official EDB
binaries into an ASCII temp directory (PostgreSQL's Windows tools mishandle some
non-ASCII project paths), initializes a throw-away cluster on port 55432, and
can run the migration rehearsal plus the functional smoke test.

Usage (from ``platform/``):

    python scripts/postgres_local.py setup
    python scripts/postgres_local.py start
    python scripts/postgres_local.py rehearsal
    python scripts/postgres_local.py stop
    python scripts/postgres_local.py status
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
DOWNLOAD_URL = (
    "https://get.enterprisedb.com/postgresql/"
    "postgresql-16.16-1-windows-x64-binaries.zip"
)
PORT = 55432
DATABASE_URL = f"postgresql+psycopg://postgres@127.0.0.1:{PORT}/postgres"


def root_dir() -> Path:
    configured = os.getenv("PLATFORM_POSTGRES_HOME")
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "quantum-pg16"


def bin_dir() -> Path:
    return root_dir() / "pgsql" / "bin"


def data_dir() -> Path:
    return root_dir() / "data"


def _run(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=True, **kwargs)


def setup(force: bool = False) -> None:
    root = root_dir()
    binaries = bin_dir() / "initdb.exe"
    if binaries.is_file() and not force:
        print(f"PostgreSQL binaries already present: {root}")
        return
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "postgresql-binaries.zip"
    print(f"Downloading {DOWNLOAD_URL}")
    urllib.request.urlretrieve(DOWNLOAD_URL, archive)
    print(f"Extracting into {root}")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(root)
    archive.unlink(missing_ok=True)
    if not binaries.is_file():
        raise SystemExit("extraction finished but initdb.exe was not found")
    print(f"PostgreSQL ready: {binaries}")


def _initialized() -> bool:
    return (data_dir() / "PG_VERSION").is_file()


def start() -> None:
    if not (bin_dir() / "initdb.exe").is_file():
        setup()
    if not _initialized():
        data_dir().parent.mkdir(parents=True, exist_ok=True)
        _run(
            [
                str(bin_dir() / "initdb.exe"),
                "-D",
                str(data_dir()),
                "-U",
                "postgres",
                "-A",
                "trust",
                "-E",
                "UTF8",
                "--locale=C",
            ],
            capture_output=True,
            text=True,
        )
    _run(
        [
            str(bin_dir() / "pg_ctl.exe"),
            "-D",
            str(data_dir()),
            "-l",
            str(data_dir() / "server.log"),
            "-o",
            f"-p {PORT} -c listen_addresses=127.0.0.1",
            "-w",
            "start",
        ]
    )
    print(f"PostgreSQL listening on 127.0.0.1:{PORT}")


def stop() -> None:
    if not _initialized():
        print("No local cluster to stop.")
        return
    _run(
        [
            str(bin_dir() / "pg_ctl.exe"),
            "-D",
            str(data_dir()),
            "-m",
            "fast",
            "-w",
            "stop",
        ]
    )


def status() -> None:
    if not _initialized():
        print("not initialized")
        return
    result = subprocess.run(
        [
            str(bin_dir() / "pg_ctl.exe"),
            "-D",
            str(data_dir()),
            "status",
        ],
        capture_output=True,
        text=True,
    )
    print(result.stdout.strip() or result.stderr.strip())
    raise SystemExit(0 if result.returncode == 0 else 1)


def rehearsal(skip_smoke: bool = False) -> None:
    start()
    env = os.environ.copy()
    env["PLATFORM_POSTGRES_URL"] = DATABASE_URL
    env["PLATFORM_V2_DATA_DIR"] = str(root_dir() / "smoke-data")
    try:
        _run(
            [sys.executable, str(PLATFORM_DIR / "scripts" / "postgres_rehearsal.py")],
            env=env,
        )
        if not skip_smoke:
            _run(
                [sys.executable, str(PLATFORM_DIR / "scripts" / "postgres_smoke.py")],
                env=env,
            )
    finally:
        stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage a local portable PostgreSQL 16 for rehearsal."
    )
    parser.add_argument(
        "command",
        choices=["setup", "start", "stop", "status", "rehearsal"],
    )
    parser.add_argument(
        "--skip-smoke", action="store_true", help="rehearsal only runs migrations"
    )
    parser.add_argument(
        "--force-setup", action="store_true", help="re-download before starting"
    )
    args = parser.parse_args(argv)

    if args.command == "setup":
        setup(force=args.force_setup)
    elif args.command == "start":
        if args.force_setup:
            setup(force=True)
        start()
    elif args.command == "stop":
        stop()
    elif args.command == "status":
        status()
    else:
        if args.force_setup:
            setup(force=True)
        rehearsal(skip_smoke=args.skip_smoke)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
