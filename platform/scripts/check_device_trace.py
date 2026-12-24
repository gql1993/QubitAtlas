"""Verify local QubitAtlas trace JSON files with only the Python standard library."""

from hashlib import sha256
import json
from pathlib import Path
import sys


def verify(raw):
    report = json.loads(raw)
    digest = report.pop("sha256")
    content = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if sha256(content.encode()).hexdigest() != digest or report["schema"] != "sq01-device-trace-v1":
        raise ValueError("追溯记录摘要或版本不符")
    oid = report["object"]["id"]
    trace = report["trace"]
    if (report["project_id"] != "PRJ-SQ01" or trace["object_id"] != oid
            or trace["pages"] != [s["page"] for s in report["sheets"]]
            or any(oid not in [o["id"] for o in s["objects"]] for s in report["sheets"])
            or trace["run_ids"] != [s["id"] for s in report["runs"]]
            or any(oid not in s["object_ids"] for s in report["runs"])
            or trace["measurement_ids"] != [m["id"] for m in report["measurements"]]
            or any(oid != m["object_id"] for m in report["measurements"] + report["bindings"])):
        raise ValueError("器件、图纸或记录索引不一致")
    return oid


if __name__ == "__main__":
    files = [Path(p) for p in sys.argv[1:]] or sorted(Path.cwd().glob("SQ01-OBJ-*-trace.json"))
    if not files:
        raise SystemExit("请传入追溯 JSON 或在解压目录运行")
    for path in files:
        try:
            print("OK", verify(path.read_bytes()), path.name)
        except (ValueError, TypeError, KeyError, OSError, AttributeError) as exc:
            raise SystemExit(f"{path.name} {exc}")
