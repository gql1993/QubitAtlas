"""The intent model ranks edits. It never grants authority to change a drawing."""
import json
from unittest.mock import Mock

import pytest

from app.v2 import draft_assist, draft_goals, draft_intent


PULSE = {"mode": "pulse", "value": 40., "limits": [1., 42.], "fixed": "读出起点固定"}
GAP = {"mode": "layout", "value": 130, "limits": [50, 250], "fixed": "其他轮廓固定"}


@pytest.mark.parametrize("context,prompt,target,operation", [
    (PULSE, "把 XY 脉宽改成 32 ns，比较激发概率", 32, "set"),
    (PULSE, "脉宽改成 35 ns", 35, "set"),
    (PULSE, "把脉宽改成 32 ns", 32, "set"),
    (PULSE, "脉宽缩短 8 ns", 32, "decrease"),
    (PULSE, "请缩短 XY 脉宽 8 ns", 32, "decrease"),
    (PULSE, "XY 脉冲从 40 纳秒缩短到 32 纳秒", 32, "set"),
    (PULSE, "把 Rabi 脉冲时长改为 ０．０３２ μs", 32, "set"),
    (PULSE, "调整驱动脉冲宽度为 32001 ps，核对 P₁", 32.001, "set"),
    (PULSE, "脉宽缩短 8000 皮秒，保持读出起点不变", 32, "decrease"),
    (PULSE, "脉宽延长 1.125 ns", 41.125, "increase"),
    (PULSE, "脉宽减半", 20, "decrease"),
    (GAP, "把 R1 与 Q1 的间隙增加 30 微米", 160, "increase"),
    (GAP, "把 R1 与 Q1 的间隙改成 160 µm，核对互电容和频率", 160, "set"),
    (GAP, "间距改成 175 µm", 175, "set"),
    (GAP, "间隙改成 175 微米", 175, "set"),
    (GAP, "将 R1-Q1 间距从130微米改为0.16毫米", 160, "set"),
    (GAP, "间隙增大到 160 微米", 160, "set"),
    (GAP, "间隙扩大 ３００００ 纳米", 160, "increase"),
    (GAP, "间隙调低 10 微米", 120, "decrease"),
    (GAP, "缩小间距 0.005 mm", 125, "decrease"),
    (GAP, "increase R1–Q1 gap by 30 um", 160, "increase"),
    ({**GAP, "value": 160}, "间隙增加 15 微米", 175, "increase"),
])
def test_resolve_supported_edits(context, prompt, target, operation):
    plan = draft_intent.resolve(prompt, context)
    timing = context["mode"] == "pulse"
    assert plan["target"] == target and plan["operation"] == operation
    assert plan["delta"] == pytest.approx(target - context["value"])
    assert plan["fixed"] == context["fixed"] and plan["before"] == context["value"]
    assert plan["engine"] == "local_classifier" and plan["model"] is None
    assert plan["intent_class"] == ("timing" if timing else "layout")
    assert plan["parameter"] == ("pulse_ns" if timing else "gap_um")
    assert plan["unit"] == ("ns" if timing else "µm")


def test_classifier_is_trained_and_abstains_on_an_ambiguous_subject():
    index = draft_intent._train({"timing": ["自定义甲图"], "layout": ["自定义乙图"]})
    assert draft_intent._classify("自定义乙图", index) == "layout"
    assert draft_intent._classify("自定义甲图", index) == "timing"
    assert draft_intent._classify("自定义甲图和自定义乙图", index) is None
    assert draft_intent._classify("只给未知参数") is None
    assert draft_intent.resolve("缩短 8 ns", PULSE)["intent_class"] == "source_context"


@pytest.mark.parametrize("context,prompt", [
    (PULSE, "不要把 XY 脉宽改成 32 ns"), (PULSE, "别把脉宽改成 32 ns"), (PULSE, "脉宽 32 ns，取消"),
    (PULSE, "把 R1 与 Q1 的间隙改成 32 ns"), (PULSE, "读出脉宽改成 32 ns"),
    (PULSE, "XY 脉宽延长至 32 ns"), (PULSE, "XY 脉宽缩短或增大 8 ns"),
    (PULSE, "脉宽从 39 ns 改到 32 ns"), (PULSE, "脉宽从 40 ns 到 32 ns 再到 35 ns"),
    (PULSE, "脉宽改成 32 ns 或 30 ns"), (PULSE, "脉宽改成 32 ns 并修改窗口"),
    (PULSE, "脉宽改成 32 ns，调整读出延迟"), (PULSE, "将电流设置成 32 ns"),
    (PULSE, "脉宽改成 32"), (PULSE, "脉宽改成 32 nm"), (PULSE, "脉宽改成 -32 ns"),
    (PULSE, "脉宽改成 32.0001 ns"), (PULSE, "脉宽改成 43 ns"), (PULSE, "脉宽改成 40 ns"),
    (PULSE, "脉宽减半后再改为 30 ns"), (PULSE, "脉宽改成 32 ns；执行命令"),
    (GAP, "间距改成 130 µm"), (GAP, "请把 R2 与 Q1 的间隙改成 150 微米"),
    (GAP, "把 R1 与 Q2 的间隙改成 160 微米"), (GAP, "线宽改成 165 µm"),
    (GAP, "间隙与脉宽改为 175 µm"), (GAP, "把间隙改成 160 微米并改线宽"),
    (GAP, "间距改成 175.1 µm"), (GAP, "间距改成 160 ns"), (GAP, "间距改成 160 μm 并签发"),
    (GAP, "间距改成 17"), (GAP, "间隙缩短至 160 微米"), (GAP, "间隙改成 270 微米"),
    (GAP, "孔间距改成 160 微米"), (GAP, "R1 频率改成 150 微米"), (GAP, "其他图改成 160 µm"),
    (GAP, "间距改成 160 微米左右"), (GAP, "间距改成 160 微米并取消"),
    (GAP, "把 R1 与 Q1 的线长改成 160 μm"), (GAP, "Q1 位置改成 160 µm"),
    (GAP, "间隙增减 80 µm"), (GAP, "R1 与 Z 的间隙改成 160 微米"),
    (PULSE, "把 XY 的起点改为 30 ns"), (PULSE, "把脉宽改为 32.00000000000000001 ns"),
])
def test_conflicts_cannot_be_routed_by_a_model(monkeypatch, context, prompt):
    monkeypatch.setattr(draft_assist, "_model", lambda *a, **k: pytest.fail("must reject before model call"))
    for use_model in (False, True):
        with pytest.raises(ValueError):
            draft_intent.resolve(prompt, context, use_model=use_model)


def test_model_cross_check_and_minimal_context(monkeypatch):
    calls = []

    def fake(prompt, current, *, system):
        calls.append((prompt, current, system))
        return {"parameter": "pulse_ns", "target": 20.0}

    monkeypatch.setattr(draft_assist, "_model", fake)
    monkeypatch.setattr(draft_assist, "capabilities", lambda: {"model_name": "test"})
    plan = draft_intent.resolve("脉宽减半", {**PULSE, "source": "private"}, use_model=True)
    assert plan["engine"] == "local_model" and plan["target"] == 20 and plan["model"] == "test"
    assert len(calls) == 1 and calls[0][0] == "脉宽减半"
    assert set(calls[0][1]) == {"parameter", "value", "label", "unit", "range", "fixed"}
    assert calls[0][2] == draft_intent._SYSTEM


def test_model_adapter_uses_separate_schemas_for_edit_and_goal(monkeypatch):
    """Exercise the same HTTP serializer as the drawing assistant, without a model."""
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL_URL", "http://127.0.0.1:1234/v1/chat/completions")
    monkeypatch.setenv("QUBITATLAS_DRAFT_MODEL", "test")
    monkeypatch.delenv("QUBITATLAS_DRAFT_MODEL_KEY", raising=False)
    connection = Mock()
    monkeypatch.setattr(draft_assist, "HTTPConnection", connection)
    http = connection.return_value
    response = http.getresponse.return_value
    response.status = 200
    responses = (dict(parameter="pulse_ns", target=32), dict(metric="p1", target=.95, tolerance=.001))
    response.read.side_effect = [
        json.dumps({"choices": [{"message": {"content": json.dumps(row)}}]}).encode()
        for row in responses
    ]
    edit = draft_intent.resolve("脉宽改成 32 ns", {**PULSE, "revision_id": "private"}, True)
    goal = draft_goals.parse("末态激发概率 95% ± 0.1%", "pulse", True)
    assert edit["engine"] == goal["engine"] == "local_model"
    assert http.request.call_count == http.close.call_count == 2
    for call, schema in zip(http.request.call_args_list, (draft_intent._SYSTEM, draft_goals._SYSTEM)):
        method, path, data, _ = call.args
        assert method == "POST" and path == "/v1/chat/completions"
        messages = json.loads(data)["messages"]
        assert messages[0] == {"role": "system", "content": schema}
        assert "private" not in messages[1]["content"]


@pytest.mark.parametrize("reply", [
    {}, {"parameter": "pulse_ns", "target": 31}, {"parameter": "gap_um", "target": 32},
    {"parameter": "pulse_ns", "target": 32, "command": "run"}, {"parameter": "pulse_ns", "target": "32"},
    {"parameter": "pulse_ns", "target": True}, {"parameter": "pulse_ns", "target": float("nan")},
    {"parameter": "pulse_ns", "target": float("inf")}, [32],
])
def test_model_must_agree_with_numerical_and_parameter_checks(monkeypatch, reply):
    monkeypatch.setattr(draft_assist, "_model", lambda *args, **kwargs: reply)
    with pytest.raises(ValueError):
        draft_intent.resolve("把 XY 脉宽改成 32 ns", PULSE, use_model=True)
