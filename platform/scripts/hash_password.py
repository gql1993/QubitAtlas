"""Generate a PBKDF2 password hash for PLATFORM_V2_USERS.

Usage (from ``platform/``):

    python scripts/hash_password.py
    # or read the password from stdin:
    "s3cret" | python scripts/hash_password.py --stdin

The hash is safe to put in the JSON value of PLATFORM_V2_USERS:

    {"alice": {"principal_id": "USR-ALICE", "roles": ["reviewer"],
               "password_hash": "pbkdf2_sha256$..."}}
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.auth import hash_password  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stdin", action="store_true", help="read the password from stdin"
    )
    args = parser.parse_args(argv)
    if args.stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Password: ")
        confirm = getpass.getpass("Confirm: ")
        if password != confirm:
            print("passwords do not match", file=sys.stderr)
            return 1
    if not password:
        print("password must not be empty", file=sys.stderr)
        return 1
    print(hash_password(password))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
