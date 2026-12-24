"""Exercise the actual stdio client, bridge and local HTTP service using an isolated exchange folder."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters


async def run(folder, example):
    env = {"QUBITATLAS_CAD_EXCHANGE": str(folder)}
    for name in ("QUBITATLAS_CAD_PORT", "QUBITATLAS_CAD_TOKEN"):
        if name in os.environ:
            env[name] = os.environ[name]
    spec = StdioServerParameters(command=sys.executable, args=[
        "-X", "utf8", str(Path(__file__).with_name("qubitatlas_cad_mcp.py").resolve())
    ], env=env)
    async with Client(spec, read_timeout_seconds=45) as c:
        async def invoke(name, args=None):
            reply = await c.call_tool("sq01_cad_"+name, args or {})
            if reply.is_error or not reply.structured_content:
                raise RuntimeError(f"{name} failed: {reply.content}")
            return reply.structured_content

        names = sorted(t.name for t in (await c.list_tools()).tools)
        assert names == ["sq01_cad_check", "sq01_cad_compare_return", "sq01_cad_draft",
                         "sq01_cad_info", "sq01_cad_trial"]
        preview = await invoke("draft", {"kind": "timing", "title": "Rabi 试绘", "object_id": "OBJ-WAVE",
                              "nodes": [], "parameters": {"pulse_ns": 40, "delay_ns": 100, "readout_ns": 500}})
        assert not preview["saved"] and "/ui/#drawings/new/" in preview["preview_url"]
        assert preview["checks"] and len(preview["sha256"]) == 64
        missing = await c.call_tool("sq01_cad_compare_return", {})
        assert missing.is_error and "return.dxf" in missing.content[0].text
        baseline = await invoke("info")
        check = await invoke("check")
        assert check["status"] == "match" and len(check["layers"]) == 10
        assert check["checks"]["different_layers"] == 0
        rejected = await c.call_tool("sq01_cad_trial", {"gap_um": 999})
        assert rejected.is_error and "50" in rejected.content[0].text and not list(folder.iterdir())
        trial = await invoke("trial", {"gap_um": 160})
        archive = Path(trial.pop("local_archive"))
        assert archive.parent == folder and sha256(archive.read_bytes()).hexdigest() == trial["trial_id"]
        with ZipFile(archive) as z:
            assert not z.testzip()
            for filename, digest in trial["sha256"].items():
                assert sha256(z.read(filename)).hexdigest() == digest
            (folder/"return.dxf").write_bytes(z.read(trial["trial"]+".dxf"))
        back = await invoke("compare_return")
        assert back["status"] == "changed" and trial["gap_checked_nm"] == 160000
        changed = [row for row in back["layers"] if not row["match"]]
        assert changed == trial["layer_differences"] and [d["layer"] for d in changed] == ["D904_R1"]
        assert trial["checks"]["different_layers"] == 0
        assert back["blocks_preserved"] and back["ports_preserved"] and back["dimensions_preserved"]
        final = await invoke("check")
        assert final["status"] == "match" and final["reference_sha256"] == check["reference_sha256"]
        assert final["manifest_sha256"] == baseline["manifest_sha256"] == trial["manifest_sha256"]
        if example:
            example.parent.mkdir(exist_ok=True, parents=True)
            example.write_bytes(archive.read_bytes())
        return {"tested_at_utc": datetime.now(timezone.utc).isoformat(), "sdk": version("mcp"),
                "transport": "stdio", "tool_names": names, "reference": baseline, "roundtrip": check,
                "trial": trial, "return_comparison": back, "out_of_range_rejected": True, "baseline_unchanged": True}


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--report", type=Path)
    options.add_argument("--example", type=Path)
    args = options.parse_args()
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled.")
    with TemporaryDirectory() as root:
        result = asyncio.run(run(Path(root), args.example))
    if args.report:
        args.report.parent.mkdir(exist_ok=True, parents=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print("MCP stdio OK", result["tool_names"])
    print("Trial differences", result["trial"]["layer_differences"])
