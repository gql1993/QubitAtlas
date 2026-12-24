"""Bounded local MCP bridge for the SQ-01 A01 compatibility bench.

Run with the optional requirements-mcp environment. The host can only call
predefined operations on the loopback V0.2 API. Never print on stdout.
"""

from __future__ import annotations

from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from secrets import token_hex
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import StrictInt

PORT = int(os.environ.get("QUBITATLAS_CAD_PORT", "8766"))
PROJECT = "PRJ-SQ01"
HOME = Path(os.environ.get("QUBITATLAS_CAD_EXCHANGE", Path(__file__).resolve().parents[1]/"tmp"/"cad-agent-exchange"))
LIMIT = 2 * 1024**2
server = MCPServer(
    "qubitatlas-cad",
    instructions="本机 SQ-01 草图与 A01 联调。新图用 sq01_cad_draft，返回预览链接供工程师打开。无保存、签发或审批权限。",
    log_level="WARNING",
)


def _call(route, *, payload=None, content_type="application/json", download=False):
    headers = {"Content-Type": content_type}
    token = os.environ.get("QUBITATLAS_CAD_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    conn = HTTPConnection("127.0.0.1", PORT, timeout=25)
    try:
        method = "POST" if payload is not None else "GET"
        url = "/v1/drawing-drafts/preview" if route == "draft" else "/v1/device/cad/" + route
        if route not in ("trial", "draft"):
            url += "?project_id=" + PROJECT
        conn.request(method, url, body=payload, headers=headers)
        res = conn.getresponse()
        if res.status != 200:
            reason = {401: "请配置本机 API 身份", 403: "当前用户没有试改权限",
                      409: "对象或基线不可用", 422: "请核对图种、对象、参数和单位"}
            raise ToolError(f"CAD API HTTP {res.status}，{reason.get(res.status, '请求未完成')}")
        raw = res.read(LIMIT+1)
        if len(raw) > LIMIT:
            raise ToolError("本地 API 响应超出范围")
        return raw if download else json.loads(raw)
    except OSError as exc:
        raise ToolError("无法连接本机 QubitAtlas V0.2 服务") from exc
    finally:
        conn.close()


@server.tool(structured_output=True)
def sq01_cad_draft(kind: Literal["chain", "timing", "plate", "layout"], title: str,
                   object_id: str, nodes: list[str], parameters: dict[str, float]) -> dict[str, Any]:
    """用明确参数起草 SQ-01 图纸，仅返回临时预览链接和核对摘要。浏览器应使用同一身份和项目。

    chain 测量链路用 2–8 个节点，parameters 为空字典。其他图种 nodes 为空列表。
    timing 用 pulse_ns、delay_ns、readout_ns。plate 用 width_mm、height_mm、hole_mm、edge_mm。
    layout 限 OBJ-Q1、OBJ-R1 或 OBJ-CHIP 的 A01 间隙 gap_um，整数 50–250，排除 130。
    """
    data = {"project_id": PROJECT, "object_id": object_id, "spec": {
        "kind": kind, "title": title, "nodes": nodes, "parameters": parameters}}
    raw = json.dumps(data, allow_nan=False).encode()
    if len(raw) > 8192:
        raise ToolError("请缩短图名、节点和参数")
    report = _call("draft", payload=raw)
    key = report["preview_id"]
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise ToolError("草图预览标识无效")
    return {"preview_url": f"http://127.0.0.1:{PORT}/ui/#drawings/new/{key}",
            "sha256": report["sha256"], "checks": report["checks"], "saved": False}


@server.tool(structured_output=True)
def sq01_cad_info() -> dict[str, Any]:
    """读取 A01 参考版、可用层、端口、单位和工具版本，不返回原图内容。"""
    return _call("info")


@server.tool(structured_output=True)
def sq01_cad_check() -> dict[str, Any]:
    """用 ezdxf 重新保存 A01 到内存，检查 DXF 块、端口、尺寸和 KLayout 图层。"""
    return _call("check")


@server.tool(structured_output=True)
def sq01_cad_trial(gap_um: StrictInt) -> dict[str, Any]:
    """试改 R1–Q1 间隙，仅接受 50 到 250 整数微米，排除 130。生成独立 DXF、GDS 和报告 ZIP。"""
    if type(gap_um) is not int or not 50 <= gap_um <= 250 or gap_um == 130:
        raise ToolError("间隙须为 50 到 250 的整数微米且与基线 130 不同")
    report = _call("trial", payload=json.dumps({"project_id": PROJECT, "gap_um": gap_um}).encode())
    digest = report["trial_id"]
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ToolError("试改包标识无效")
    raw = _call("trial/"+digest, download=True)
    if sha256(raw).hexdigest() != digest or not raw.startswith(b"PK\x03\x04"):
        raise ToolError("下载的试改包摘要不一致")
    HOME.mkdir(exist_ok=True, parents=True)
    file = HOME / f"SQ01-A01-trial-{gap_um}um-{digest[:16]}.zip"
    try:
        with file.open("xb") as target:
            target.write(raw)
    except FileExistsError:
        if file.is_symlink() or file.stat().st_size != len(raw) or sha256(file.read_bytes()).hexdigest() != digest:
            raise ToolError("试改包路径已被占用，未覆盖已有文件")
    return {**report, "local_archive": str(file)}


@server.tool(structured_output=True)
def sq01_cad_compare_return() -> dict[str, Any]:
    """检查交换目录内固定的 return.dxf 文件与 A01 之间的差异。只核对，不入库。"""
    file = HOME / "return.dxf"
    if file.is_symlink() or not file.is_file():
        raise ToolError("请将待核对的平面图另存为交换目录中的 return.dxf")
    with file.open("rb") as f:
        raw = f.read(LIMIT+1)
    if not 0 < len(raw) <= LIMIT:
        raise ToolError("仅接受非空且不超过 2 MiB 的 DXF 文件")
    boundary = token_hex(24)
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="return.dxf"\r\n'
        f'Content-Type: application/dxf\r\n\r\n'
    ).encode() + raw + f"\r\n--{boundary}--\r\n".encode()
    return _call("compare", payload=body, content_type="multipart/form-data; boundary="+boundary)


if __name__ == "__main__":
    server.run(transport="stdio")
