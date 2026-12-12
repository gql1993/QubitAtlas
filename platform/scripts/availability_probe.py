"""Sample ``/v1/ready`` and compute uptime for availability evidence.

The 30-day 99.5% target needs real elapsed time. Run the probe as a scheduled
task (Windows Task Scheduler, systemd timer, or a CI/cron host) for the target
window, then generate the report:

    python scripts/availability_probe.py probe \
        --url http://127.0.0.1:8766/v1/ready \
        --interval 60 --out availability.jsonl

    python scripts/availability_probe.py report --file availability.jsonl

``probe --count N`` is useful for drills; ``--count 0`` runs until interrupted.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.availability import compute_report, probe_once  # noqa: E402


def probe(
    url: str,
    interval: float,
    count: int,
    out: Path,
    timeout: float,
) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    try:
        while count == 0 or written < count:
            record = probe_once(url, timeout=timeout)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
            written += 1
            print(
                f"{record['timestamp']} ok={record['ok']} "
                f"status={record['status']} latency_ms={record['latency_ms']}"
            )
            if count == 0 or written < count:
                time.sleep(max(interval, 0.1))
    except KeyboardInterrupt:
        print("probe interrupted")
    return 0


def report(path: Path) -> dict:
    records = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return compute_report(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    probe_parser = sub.add_parser("probe", help="sample an endpoint into JSONL")
    probe_parser.add_argument(
        "--url", default="http://127.0.0.1:8766/v1/ready"
    )
    probe_parser.add_argument("--interval", type=float, default=60.0)
    probe_parser.add_argument(
        "--count", type=int, default=0, help="0 means run until interrupted"
    )
    probe_parser.add_argument("--timeout", type=float, default=10.0)
    probe_parser.add_argument("--out", default="availability.jsonl")
    report_parser = sub.add_parser("report", help="compute uptime from JSONL")
    report_parser.add_argument("--file", default="availability.jsonl")
    args = parser.parse_args(argv)

    if args.command == "probe":
        return probe(
            args.url,
            args.interval,
            args.count,
            Path(args.out),
            args.timeout,
        )
    print(json.dumps(report(Path(args.file)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
