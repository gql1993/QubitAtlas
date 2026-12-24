"""Export one local read of the six-device SQ-01 workbench. No database writes."""

import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from app.v2.device_trace import report
from scripts.check_device_trace import verify


def export(dest, port):
    headers = {}
    if token := os.environ.get("QUBITATLAS_CAD_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    conn = HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        conn.request("GET", "/v1/device?project_id=PRJ-SQ01", headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"工程数据读取失败 HTTP {response.status}")
        ctx = json.loads(response.read())
    finally:
        conn.close()
    if len(ctx.get("trace", {})) != 6:
        raise ValueError("缺少器件或追溯信息，请核对服务和 SQ-01 数据")
    files = {"check_device_trace.py": Path(__file__).with_name("check_device_trace.py").read_bytes()}
    lines = ["# SQ-01 工程追溯清单", "", "从同一次工程工作台读取生成。每行可进入本机服务查看当前版本。"
             "清单中的图纸和测次按修订及摘要引用，原件需另外核对。", "",
             "| 器件 | 直接关联图页与配图 | 版图 | 参数 | 仿真 | 实测 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for oid, summary in ctx["trace"].items():
        item = report(ctx, oid)
        raw = (json.dumps(item, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
        if verify(raw) != oid:
            raise ValueError("追溯记录索引错误")
        files[f"SQ01-{oid}-trace.json"] = raw
        name = f"[{oid}](http://127.0.0.1:{port}/ui/#device/{oid}/trace)"
        cells = [s["summary"].replace("|", r"\|").replace("\n", " ") for s in summary["stages"]]
        lines.append("| " + " | ".join([name, *cells]) + " |")
    lines += ["", "## Q1 的测量与设计依据", ""]
    for sheet in ctx["sheets"]:
        if sheet["page"] in ctx["trace"]["OBJ-Q1"]["pages"]:
            names = "、".join(d["filename"] for d in sheet["related"])
            lines.append(f"- 第 {sheet['page']} 页　{sheet['title']}" + (f"　{names}" if names else ""))
    lines += ["", "## 下一步", "", ctx["trace"]["OBJ-Q1"]["next_action"], ""]
    for s in ctx["trace"]["OBJ-Q1"]["stages"]:
        lines.append(f"- **{s['title']}**　{s['detail']}")
    lines += ["", "## 复核范围", "",
              "解压后运行 `python -X utf8 check_device_trace.py`。工具核对记录摘要和器件索引。"
              "摘要无法证明原件真实性，请另行保管外部 ZIP 摘要。A01 为补绘稿。"
              "每条仿真仍须在工作台下载输入快照复算。拟合对照属于探索性分析。"
              "本包涉及内部设计与来源信息。", ""]
    files["README.md"] = "\n".join(lines).encode()
    files["SQ01-Q1-spectroscopy-template.csv"] = (
        "# object_id=OBJ-Q1\r\n# kind=spectroscopy\r\n# sample_serial=\r\n# measured_at=\r\n"
        "# temperature_k=\r\n# power_dbm=\r\n# reference_plane=\r\n# flux_phi0=\r\nfrequency_ghz,amplitude\r\n"
    ).encode()
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "SQ01-device-trace.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED) as output:
        for name, payload in files.items():
            output.writestr(name, payload)
    digest = sha256(archive.read_bytes()).hexdigest()
    (dest / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(digest, archive)


if __name__ == "__main__":
    opts = argparse.ArgumentParser(description=__doc__)
    opts.add_argument("dest", type=Path)
    opts.add_argument("--port", type=int, default=8766)
    args = opts.parse_args()
    export(args.dest, args.port)
