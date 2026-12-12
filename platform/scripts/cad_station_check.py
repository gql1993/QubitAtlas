"""Validate the configured CAD adapter on a workstation.

Run on the Windows CAD station after setting the adapter environment variables:

    python scripts/cad_station_check.py status
    python scripts/cad_station_check.py render --source sample.dxf --output out.pdf

``status`` prints the adapter payload and returns nonzero when the executable or
argument vector is missing. ``render`` actually invokes the configured tool; the
adapter fails closed if no non-empty PDF is produced, so this is a safe way to
prove a Core Console / wrapper setup end to end.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.cad import (  # noqa: E402
    CadAdapterUnavailable,
    CadExecutionError,
    cad_adapter_payload,
    get_cad_adapter,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show adapter availability")
    render = sub.add_parser("render", help="invoke the configured CAD tool")
    render.add_argument("--source", required=True)
    render.add_argument("--output", required=True)
    args = parser.parse_args(argv)

    payload = cad_adapter_payload()
    if args.command == "status":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["available"] else 1

    source = Path(args.source)
    output = Path(args.output)
    if not source.is_file():
        print(f"source file not found: {source}", file=sys.stderr)
        return 2
    output.parent.mkdir(parents=True, exist_ok=True)
    adapter = get_cad_adapter()
    try:
        result = adapter.render_pdf(source, output)
    except CadAdapterUnavailable as exc:
        print(f"adapter unavailable: {exc}", file=sys.stderr)
        return 1
    except CadExecutionError as exc:
        print(f"CAD execution failed: {exc}", file=sys.stderr)
        if exc.returncode is not None:
            print(f"returncode: {exc.returncode}", file=sys.stderr)
        if exc.stdout:
            print(f"stdout:\n{exc.stdout}", file=sys.stderr)
        if exc.stderr:
            print(f"stderr:\n{exc.stderr}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "adapter": payload,
                "source": str(source),
                "output": str(output),
                **result,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
