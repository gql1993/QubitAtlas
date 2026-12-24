"""Verified platform templates can be revised using the same source/plan/receipt workflow."""

from hashlib import sha256
import json

import pytest

from app.v2 import draft_template_edit as templates
from test_drawing_drafts import BASE, CHAIN, EDITOR, TARGET, client, counts, file_url, preview, save
from test_drawing_edits import BASE as EDITS, PROJECT, plan_request, post

PLATE = dict(kind="plate", title="四孔底板", nodes=[],
             parameters={"width_mm": 40, "height_mm": 25, "hole_mm": 4, "edge_mm": 5})
TIMING = dict(kind="timing", title="矩形时序", nodes=[],
              parameters={"pulse_ns": 40, "delay_ns": 90, "readout_ns": 500})


def original(c, spec):
    raw = preview(c, spec=spec)
    saved = save(c, raw)
    assert saved.status_code == 201, saved.text
    source = post(c, "recognize", {**PROJECT, "page": 1, "revision_id": saved.json()["revision_id"]})
    assert source["mode"] == "template" and source["record"]["spec"] == spec
    assert source["dxf_sha256"] == raw["sha256"]
    return source


@pytest.mark.parametrize("spec,prompt,label,after", [
    (CHAIN, "在 Q1 后添加隔离器", "信号链路", "输入 → Q1 → 隔离器 → 采集卡"),
    (TIMING, "脉宽改成 64 ns", "驱动脉宽", "64 ns"),
    (PLATE, "孔径改成 3.2 mm", "孔径", "3.2 mm"),
])
def test_template_revise_and_repeat(client, spec, prompt, label, after):
    c = client
    source = original(c, spec)
    baseline = counts(c)
    plan = post(c, "plan", plan_request(source, prompt))
    diff, = plan["intent"]["changed"]
    assert diff["label"] == label and diff["after"] == after
    result = post(c, "execute", {**PROJECT, "plan_id": plan["plan_id"]})
    raw = c.get(file_url(result, "json"), headers=EDITOR).content
    receipt = json.loads(raw)
    assert sha256(raw).hexdigest() == result["report_sha256"]
    assert receipt["feedback"]["changes"] == [diff]
    assert receipt["feedback"]["kind"] == "template"
    assert receipt["feedback"]["before"] == spec
    assert receipt["after_sha256"] != source["dxf_sha256"] == receipt["before_sha256"]
    assert counts(c) == baseline
    saved = save(c, result)
    assert saved.status_code == 201, saved.text
    assert saved.json()["status"] == "candidate"
    rid = saved.json()["revision_id"]
    recipe = c.get(f"{BASE}/revisions/{rid}", params=PROJECT, headers=EDITOR).json()
    assert recipe["edit"] == receipt and recipe["report_sha256"] == result["report_sha256"]
    reloaded = post(c, "recognize", {**PROJECT, "revision_id": rid, "page": 1})
    assert reloaded["record"]["spec"] == receipt["feedback"]["after"]
    assert reloaded["mode"] == "template"
    assert post(c, "recognize", source["source"])["fingerprint"] == source["fingerprint"]


def test_template_reject_noop_invalid_geometry_and_stale_source(client):
    c = client
    source = original(c, PLATE)
    for prompt in ("孔径改成 4 mm", "孔径改成 20 mm", "删除隔离器", "不要将孔径改成 6 mm",
                   "孔径从 8 mm 改成 6 mm", "孔径改成 6 mm，并将孔数改为 8"):
        r = c.post(EDITS + "/plan", headers=EDITOR, json=plan_request(source, prompt))
        assert r.status_code == 422
    assert not c.app.state.edit_plans
    body = plan_request(source, "孔径改成 3.5 mm")
    body["fingerprint"] = "a" * 64
    assert c.post(EDITS + "/plan", headers=EDITOR, json=body).status_code == 409


def _context(spec):
    return {"record": {"spec": spec}, "source": PROJECT, "object_id": TARGET["object_id"]}


@pytest.mark.parametrize("spec,prompt", [
    (TIMING, "不要把驱动脉宽改成 32 ns"),
    (TIMING, "驱动脉宽从 45 ns 改为 32 ns"),
    (TIMING, "驱动脉宽由 0.041 微秒改为 32 ns"),
    (TIMING, "保持脉宽 32 ns，延时改为 80 ns"),
    (TIMING, "读出窗口改到 400 ns，并修改驱动频率"),
    (TIMING, "脉宽 35 ns，延迟从 60 ns 改为 100 ns"),
    (TIMING, "脉宽 35 ns，取消"),
    (PLATE, "别把孔径改为 5 mm"),
    (PLATE, "请勿把孔径改为 5 mm"),
    (PLATE, "孔径改成 6 mm，并将孔数改为 8"),
    (PLATE, "孔径改为 6 mm，增加一个安装槽"),
    (PLATE, "孔径改为 6 mm 或 5"),
    (PLATE, "孔径从 8 mm 改为 6 mm"),
    (PLATE, "标题改为四孔板，并修改孔径为 5 mm"),
    (CHAIN, "不要改为 输入 → 输出"),
    (CHAIN, "把 Q1 改为 Q2，并删除采集卡"),
    (CHAIN, "在 Q1 后添加隔离器并移除采集卡"),
])
def test_unverified_or_partial_instruction_never_reaches_model(spec, prompt, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("invalid edit was forwarded to the model")

    monkeypatch.setattr(templates.draft_assist, "_model", unexpected)
    with pytest.raises(ValueError):
        templates.intent(prompt, _context(spec), True)


@pytest.mark.parametrize("spec,prompt,expected", [
    (TIMING, "请把驱动脉宽从 0.04 μs 改为 32 ns，读出延迟改到 0.12 微秒",
     {"pulse_ns": 32, "delay_ns": 120}),
    (TIMING, "把读出脉宽由 500 ns 改成 0.6 μs，其余参数保持不变", {"readout_ns": 600}),
    (TIMING, "Rabi 时序图，脉宽 32 ns、延迟 0 纳秒、读出 1 微秒",
     {"pulse_ns": 32, "delay_ns": 0, "readout_ns": 1000}),
    (PLATE, "把孔径从 4000 微米改到 3.2 mm，孔中心距边改为 6 毫米",
     {"hole_mm": 3.2, "edge_mm": 6}),
    (PLATE, "四孔封装底板，宽 45 mm，高 35 mm", {"width_mm": 45, "height_mm": 35}),
    (PLATE, "四孔底板改成 50×30 mm，孔径 3 mm",
     {"width_mm": 50, "height_mm": 30, "hole_mm": 3}),
])
def test_checked_originals_and_multiple_parameters(spec, prompt, expected):
    result = templates.intent(prompt, _context(spec))
    assert result["spec"]["parameters"] == {**spec["parameters"], **expected}
    assert len(result["changed"]) == len(expected)


@pytest.mark.parametrize("prompt,key,expected", [
    ("将图名修改为 Q2 测控图", "title", "Q2 测控图"),
    ("将图名改成 Q1 修改版", "title", "Q1 修改版"),
    ("把 Q1 改为 Q2", "nodes", ["输入", "Q2", "采集卡"]),
    ("在 Q1 后添加采样保持器", "nodes", ["输入", "Q1", "采样保持器", "采集卡"]),
    ("删除 Q1", "nodes", ["输入", "采集卡"]),
    ("链路为输入 → Q1 → 低温放大器 → 采集卡", "nodes", ["输入", "Q1", "低温放大器", "采集卡"]),
])
def test_title_and_node_edits(prompt, key, expected):
    assert templates.intent(prompt, _context(CHAIN))["spec"][key] == expected


def test_model_must_agree_with_all_checked_parameters(monkeypatch):
    predicted = {**TIMING, "parameters": {**TIMING["parameters"], "pulse_ns": 32}}
    monkeypatch.setattr(templates.draft_assist, "_model", lambda *args: predicted)
    assert templates.intent("脉宽改为 32 ns", _context(TIMING), True)["spec"] == predicted
    predicted["parameters"]["delay_ns"] = 60
    with pytest.raises(ValueError, match="独立解析"):
        templates.intent("脉宽改为 32 ns", _context(TIMING), True)
