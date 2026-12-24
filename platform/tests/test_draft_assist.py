"""Drawing instructions, controlled edits and the opt-in model boundary."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread

import pytest

from app.v2.draft_assist import assist, capabilities


CHAIN = "画测量链路：微波源 → 衰减器 → Q1 → 放大器 → 采集卡"
TIMING = "画 Rabi 时序图，脉宽 40 ns，延迟 100 ns，读出 0.5 μs"
PLATE = "画 40×30 mm 四孔封装底板，孔径 4 mm，孔中心距边 5 mm"
LAYOUT = "基于 A01 补绘版图，把 R1 与 Q1 的间隙改成 160 微米"


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    for var in ("QUBITATLAS_DRAFT_MODEL_URL", "QUBITATLAS_DRAFT_MODEL", "QUBITATLAS_DRAFT_MODEL_KEY"):
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize("text, kind, expected", [
    (CHAIN, "chain", {}),
    (TIMING, "timing", {"pulse_ns": 40, "delay_ns": 100, "readout_ns": 500}),
    (PLATE, "plate", {"width_mm": 40, "height_mm": 30, "hole_mm": 4, "edge_mm": 5}),
    (LAYOUT, "layout", {"gap_um": 160}),
    ("A01 试改，R1→Q1 的间距设为 150 um", "layout", {"gap_um": 150}),
    ("A01 R1-Q1 间隙从 130 微米改到 0.192 毫米", "layout", {"gap_um": 192}),
    ("画 Rabi 时序，驱动 30 ns，读出延迟 80 纳秒，读出脉宽 1.5 微秒", "timing",
     {"pulse_ns": 30, "delay_ns": 80, "readout_ns": 1500}),
    ("画 Rabi 时序图，驱动时长 20 ns、等待时间 10 ns、读出窗口 1 μs。", "timing",
     {"pulse_ns": 20, "delay_ns": 10, "readout_ns": 1000}),
    ("四孔底板长 4 cm，宽 2 cm，孔径 3000 微米，边距 0.6 cm", "plate",
     {"width_mm": 40, "height_mm": 20, "hole_mm": 3, "edge_mm": 6}),
    ("画四孔底板，宽 45 mm，高 35 mm，孔径 4 mm，孔中心到板边距离 7 mm", "plate",
     {"width_mm": 45, "height_mm": 35, "hole_mm": 4, "edge_mm": 7}),
])
def test_offline_draft(text, kind, expected):
    result = assist(text)
    assert result["engine"] == "local_classifier" and result["notes"]
    spec = result["spec"]
    assert spec["kind"] == kind and spec["title"]
    assert spec["parameters"] == expected
    assert spec["nodes"] == (["微波源", "衰减器", "Q1", "放大器", "采集卡"] if kind == "chain" else [])


def test_chain_edits_keep_current_order_and_title():
    original = assist("画一条测量链路，微波源 -> Q1 -> 采集卡")["spec"]
    updated = assist("在 Q1 后添加隔离器", original)["spec"]
    assert original["nodes"] == ["微波源", "Q1", "采集卡"]
    assert updated["nodes"] == ["微波源", "Q1", "隔离器", "采集卡"]
    updated = assist("把 Q1 改为 Q2", updated)["spec"]
    updated = assist("删除隔离器", updated)["spec"]
    updated = assist("将图名修改为 Q2 测控图", updated)["spec"]
    assert updated["nodes"] == ["微波源", "Q2", "采集卡"]
    assert updated["title"] == "Q2 测控图"
    assert assist("画 Q2 的测量框图")["spec"]["nodes"][2] == "Q2"
    assert assist("画测量链路，节点依次为信号源、Q1、HEMT")["spec"]["nodes"] == ["信号源", "Q1", "HEMT"]
    with pytest.raises(ValueError):
        assist("在未知节点后添加隔离器", original)


@pytest.mark.parametrize("text", [
    "测量链路 微波源→衰减器→Q1→采集卡",
    "画测量链路图：从微波源开始，依次连接衰减器、Q1、采集卡",
    "绘制 Q1 测量链路图，从微波源到衰减器，再到 Q1，最后到采集卡",
])
def test_natural_chain_instructions(text):
    start = assist(text)["spec"]
    assert start["nodes"] == ["微波源", "衰减器", "Q1", "采集卡"]
    changed = assist("在 Q1 后面增加一个隔离器", start)["spec"]
    assert changed["nodes"] == ["微波源", "衰减器", "Q1", "隔离器", "采集卡"]
    repeated = assist("请在 Q1 前插入一只衰减器", changed)["spec"]
    with pytest.raises(ValueError, match="同名"):
        assist("删除衰减器", repeated)


@pytest.mark.parametrize("prompt, edit, key, value", [
    (TIMING, "脉宽改成 0.064 µs", "pulse_ns", 64),
    (PLATE, "把孔径改成 3.2 mm", "hole_mm", 3.2),
    (PLATE, "把宽改成 33 mm", "height_mm", 33),
    (PLATE, "把长改成 44 mm", "width_mm", 44),
    (LAYOUT, "间距改成 175 µm", "gap_um", 175),
    (LAYOUT, "改成 180 微米", "gap_um", 180),
])
def test_edit_keeps_other_values(prompt, edit, key, value):
    original = assist(prompt)["spec"]
    updated = assist(edit, {**original, "object_id": "private"})["spec"]
    assert updated == {**original, "parameters": {**original["parameters"], key: value}}
    assert original["parameters"][key] != value


@pytest.mark.parametrize("prompt", [
    "", "x" * 2001, "绘制任意一款芯片版图", "画小猫", "画 T2 echo 时序图", "Rabi 脉宽 20 mm",
    "画三孔封装底板，孔径 5 mm", "Rabi 时序，延迟 -50 ns", "画底板 孔径 1 mm 孔径 2 mm",
    "A01 版图，R2 与 Q2 间隙 100 微米", "A01 版图线宽 100 微米", "A → → B",
    "A01 版图，R1-Q1 间隙增加 100μm", "A01 版图，线距 200μm", "A01 孔径为 90μm",
    "Rabi 时序，延迟 50 ns，其他 42 ns", "A01 R1-Q1 间距 100 微米，建议 120 微米",
    "A -> B -> C -> D -> E -> F -> G -> H -> I",
])
def test_unsupported_requests_do_not_silently_become_templates(prompt):
    with pytest.raises(ValueError):
        assist(prompt)


@pytest.mark.parametrize("url", [
    "", "http://example.org:8080/v1/chat/completions", "http://127.0.0.1:80/other",
    "http://localhost:bad/v1/chat/completions", "http://localhost:80/v1/chat/completions?url=test",
    "http://user@127.0.0.1:80/v1/chat/completions",
])
def test_no_model_and_non_loopback(monkeypatch, url):
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL_URL", url)
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL", "example")
    assert capabilities() == {"model_available": False, "model_name": ""}
    with pytest.raises(ValueError, match="未配置"):
        assist(TIMING, use_model=True)


def test_loopback_model(monkeypatch):
    requests = []
    expected = assist(PLATE)["spec"]
    reply = json.dumps(expected)
    status = 200

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers["Authorization"], body))
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/forbidden")
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        runner = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        runner.start()
        try:
            endpoint = f"http://localhost:{server.server_port}/v1/chat/completions"
            monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL_URL", endpoint)
            monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL", "local-test")
            monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL_KEY", "local-key")
            assert capabilities() == {"model_available": True, "model_name": "local-test"}
            current = {**assist(PLATE)["spec"], "object_id": "sensitive", "source": "private"}
            assert not requests
            result = assist("画底板", current, use_model=True)
            assert result["engine"] == "local_model" and result["spec"] == expected
            path, header, request = requests[0]
            assert path == "/v1/chat/completions" and header == "Bearer local-key"
            assert request["model"] == "local-test"
            assert json.loads(request["messages"][1]["content"]) == {"prompt": "画底板", "current": expected}
            duplicate = json.dumps(expected).replace('"width_mm":', '"width_mm":1,"width_mm":')
            for reply in ("not JSON", "{}", duplicate, json.dumps({**expected, "cmd": "ignore"}),
                          json.dumps({**expected, "parameters": {"width_mm": True}}), "x"*66000):
                with pytest.raises(ValueError):
                    assist(PLATE, use_model=True)
            status = 307
            with pytest.raises(ValueError, match="本机模型"):
                assist(PLATE, use_model=True)
            assert len(requests) == 8
        finally:
            server.shutdown()
            runner.join()
