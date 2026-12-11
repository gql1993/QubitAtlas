"""Register existing drawing files as unverified candidates in local data."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import create_app  # noqa: E402


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = [
    ("TEST-D-001", "rabi_timing.dxf", "application/dxf"),
    ("TEST-D-002", "原理图6.dwg", "application/acad"),
]


def main() -> None:
    client = TestClient(create_app())
    for drawing_id, filename, media_type in EXAMPLES:
        source = ROOT / filename
        if not source.is_file():
            print(f"跳过：未找到 {source}")
            continue
        content = source.read_bytes()
        sha = hashlib.sha256(content).hexdigest()
        detail = client.get(f"/api/drawings/{drawing_id}")
        detail.raise_for_status()
        if any(revision["artifact_sha"] == sha for revision in detail.json()["revisions"]):
            print(f"已登记：{filename}（{sha[:12]}…）")
            continue
        response = client.post(
            f"/api/drawings/{drawing_id}/revisions",
            data={"source_revision": "workspace-import-2026-12-09", "notes": "工作区原始文件；单位、尺寸与来源未核验"},
            files={"file": (filename, content, media_type)},
        )
        response.raise_for_status()
        print(f"候选文件已登记：{filename}（{sha[:12]}…）")


if __name__ == "__main__":
    main()
