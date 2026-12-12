"""Import an SQ-01 measurement CSV into the V0.2 database.

The file format is documented in ``app/v2/measurement_import.py``. The raw file
is stored content-addressed and linked to the measurement run.

Examples (from ``platform/``):

    python scripts/import_measurement_v2.py --file data/sq01_run.csv
    python scripts/import_measurement_v2.py --synthetic-demo --file demo.csv

``--synthetic-demo`` writes a clearly labelled synthetic sweep. It is for
pipeline/E2E drills only and must not be presented as a real measurement.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.exc import OperationalError  # noqa: E402

from app.storage import ArtifactStore  # noqa: E402
from app.v2.db import create_engine_for_url, make_session_factory  # noqa: E402
from app.v2.measurement_import import (  # noqa: E402
    parse_measurement_csv,
    synthetic_spectroscopy_csv,
)

DEFAULT_URL = "sqlite:///data/platform_v2.sqlite3"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", help="measurement CSV to import")
    parser.add_argument(
        "--synthetic-demo",
        action="store_true",
        help="generate a labelled synthetic sweep instead of reading a real file",
    )
    parser.add_argument("--project", default="PRJ-SQ01")
    parser.add_argument("--object", default=None, help="measurement target object")
    parser.add_argument(
        "--sample-object",
        default=None,
        help="level-2 object for a newly created sample (default: OBJ-CHIP)",
    )
    parser.add_argument("--notes", default=None)
    parser.add_argument(
        "--database-url",
        default=os.getenv("PLATFORM_V2_DATABASE_URL") or DEFAULT_URL,
    )
    parser.add_argument(
        "--data-dir",
        default=os.getenv("PLATFORM_V2_DATA_DIR", "data"),
    )
    args = parser.parse_args(argv)

    if args.synthetic_demo:
        raw = synthetic_spectroscopy_csv()
        filename = "synthetic_spectroscopy.csv"
        if args.file:
            Path(args.file).write_bytes(raw)
        print(
            "SYNTHETIC DEMO DATA — this is not a real SQ-01 measurement.",
            file=sys.stderr,
        )
    else:
        if not args.file:
            parser.error("--file is required unless --synthetic-demo is used")
        path = Path(args.file)
        if not path.is_file():
            parser.error(f"measurement file not found: {path}")
        raw = path.read_bytes()
        filename = path.name

    parsed = parse_measurement_csv(raw, filename)
    engine = create_engine_for_url(args.database_url)
    sessions = make_session_factory(engine)
    store = ArtifactStore(Path(args.data_dir))
    try:
        with sessions() as session:
            from app.v2.measurement_import import import_measurement

            measurement = import_measurement(
                session,
                store,
                parsed,
                project_id=args.project,
                object_id=args.object,
                sample_object_id=args.sample_object,
                notes=args.notes,
            )
            report = {
                **parsed.summary(),
                "measurement_id": measurement.id,
                "sample_id": measurement.sample_id,
                "object_id": measurement.object_id,
                "measured_at": measurement.measured_at.isoformat(),
                "raw_artifact_sha": measurement.raw_artifact_sha,
                "synthetic": parsed.synthetic,
            }
    except OperationalError as exc:
        print(
            "database schema is missing; run migrations or seed_v2_demo.py first:\n"
            f"{exc}",
            file=sys.stderr,
        )
        return 2
    finally:
        engine.dispose()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
