"""Diff and redraw a server-verified chain, rectangular timing sheet or four-hole plate."""
from __future__ import annotations

import re
import unicodedata

from . import draft_assist, draft_cad
from .device_solver import digest
from .drawing_drafts import Spec, Target, _validate

_LABELS = {
    "width_mm": "长", "height_mm": "宽", "edge_mm": "孔中心距边", "hole_mm": "孔径",
    "pulse_ns": "驱动脉宽", "delay_ns": "延迟", "readout_ns": "读出时长",
}

_STOP = re.compile(
    r"不(?:要|可|能|许|必|用|需|改|动|换|变|做|再|执行)|[无毋]须|无需|禁止|取消|撤[回销]|"
    r"暂缓|放弃|勿|别(?=把|将|在|改|动|删|调|加|插|换|设)|仅查看|只(?:看|读|预览)|"
    r"\b(?:no|not|never|don['’]t)\b", re.I)
_ACTION = re.compile(r"删除|移除|去掉|插入|添加|新增|替换|修改(?!版)|更名|改[成到为]|调[整至到]|设置|保持(?!器)|保留|取消")
_REMAINDER = "只支持明确的模板参数修改，请去掉其他要求，逐项给出参数和目标值。"


def _check_dimensions(text, source, proposed):
    """Account for every requested dimension, including any stated previous value."""
    kind = source["kind"]
    number, unit = draft_assist._NUMBER, draft_assist._UNIT
    previous = source["parameters"]
    expected = {}

    def assign(key, value, suffix):
        converted = draft_assist._convert(value, suffix, key.split("_")[-1])
        if key in expected and expected[key] != converted:
            raise ValueError("同一参数给出了不同目标值。")
        expected[key] = converted

    if kind == "plate":
        size = re.search(rf"({number})\s*({unit})?\s*[×x*]\s*({number})\s*({unit})?", text, re.I)
        if size:
            width, wu, height, hu = size.groups("")
            assign("width_mm", width, wu or hu)
            assign("height_mm", height, hu or wu)
            text = text[:size.start()] + " " + text[size.end():]
        # The drafting parser accepts either 长 × 宽 or 宽 × 高.
        if "高" in text and "宽" in text and "长" not in text:
            text = text.replace("宽", "长")

    old = rf"(?:从\s*({number})\s*({unit})?\s*(?=改|调|到|至))?"
    for key, label in draft_assist._FIELDS[kind].items():
        pattern = rf"(?:{label})\s*{old}{draft_assist._SET}({number})\s*({unit})?"

        def checked(match):
            before, bu, after, au = match.groups("")
            if before and draft_assist._convert(before, bu, key.split("_")[-1]) != previous[key]:
                raise ValueError(f"{_LABELS[key]}的原值与底图不符，请核对后重试。")
            assign(key, after, au)
            return " "

        text = re.sub(pattern, checked, text, flags=re.I)

    # A generation prompt can omit details. A revision must not silently drop a
    # clause, an extra number or a change to a field the template cannot express.
    names = (r"四孔|4孔|封装|底板|安装板|平板|板|尺寸|大小|长[×x*]宽"
             if kind == "plate" else r"Rabi|拉比|矩形|时序图?|XY")
    rest = re.sub(rf"(?:{names}|请|麻烦|帮我|帮忙|只|仅|把|将|的|并且|以及|同时|并|和|与|再|"
                  r"然后|画|绘制|重绘|修改|调整|改成|改为|设置为|设为|[,;、:\s])", "", text, flags=re.I)
    if rest or not expected or {**previous, **expected} != proposed["parameters"]:
        raise ValueError(_REMAINDER)


def _local_intent(prompt, source):
    text = " ".join(unicodedata.normalize("NFKC", prompt).split()).strip(" 。")
    fixed = r"(?:其余|其他|其它)(?:参数|尺寸|设置)?(?:保持)?不变"
    text = re.sub(rf"^{fixed}\s*[,;]\s*|[,;]?\s*{fixed}$", "", text)
    if not text or _STOP.search(text) or _STOP.search(text.replace(" ", "")):
        raise ValueError("请使用明确的改图指令，含否定、取消或只读要求时不生成修改方案。")
    title = re.match(r"^(?:把|将)?(?:标题|图名)", text)
    if not title and source["kind"] != "chain":
        text = re.sub(r"由(?=\s*[0-9.])", "从", text)
    result = draft_assist.assist(text, source)
    proposed = result["spec"]
    if proposed["kind"] != source["kind"]:
        raise ValueError("不能把原图改成其他图种。请在新增图纸中另行起稿。")
    if title:
        if _ACTION.search(proposed["title"]) or re.search(r"[,;、].*\d", proposed["title"]):
            raise ValueError("请单独修改图名，其他要求请另行提交。")
    elif source["kind"] == "chain":
        if any(_ACTION.search(node) or re.search(r"[,;、]", node) for node in proposed["nodes"]):
            raise ValueError("请一次修改一个节点，或用箭头列出完整链路。")
    else:
        _check_dimensions(text, source, proposed)
    return result


def _fields(spec):
    result = {"图纸名称": spec["title"]}
    if spec["kind"] == "chain":
        result["信号链路"] = " → ".join(spec["nodes"])
    for name, value in spec["parameters"].items():
        result[_LABELS[name]] = f"{value:.10g} {name.split('_')[-1]}"
    return result


def intent(prompt, context, use_model=False):
    source = context["record"]["spec"]
    checked = _local_intent(prompt, source)
    result = draft_assist.assist(prompt, source, True) if use_model else checked
    spec = Spec.model_validate(result["spec"])
    if use_model and checked["spec"] != spec.model_dump():
        raise ValueError("模型改图与本机独立解析不符，请明确目标参数。")
    target = Target(project_id=context["source"]["project_id"], object_id=context["object_id"])
    _validate(spec, target, "")
    proposed = spec.model_dump()
    old, new = _fields(source), _fields(proposed)
    changed = [dict(label=k, before=v, after=new[k]) for k, v in old.items() if v != new[k]]
    if not changed:
        raise ValueError("未识别到有效变化，请指定不同于原图的目标参数。")
    fixed = ["所属对象", "图种"] + [k for k, v in old.items() if v == new[k]]
    return dict(mode="template", engine=result["engine"],
                model=draft_assist.capabilities()["model_name"] if use_model else None,
                spec=proposed, changed=changed, unit="", label=changed[0]["label"],
                before=changed[0]["before"], target=changed[0]["after"],
                fixed="保持" + "、".join(fixed) + "不变。使用当前图框重新出图。",
                validation="回读 DXF 核对模板参数。未执行性能仿真。")


def apply(context, intent, number):
    source = context["record"]["spec"]
    proposed = intent["spec"]
    render = draft_cad.render_draft(dict(**proposed, object_id=context["object_id"], number=number))
    changes = [f"{row['label']} {row['before']} → {row['after']}" for row in intent["changed"]]
    report = dict(kind="template", before=source, after=proposed, changes=intent["changed"],
                  warnings=["依据已核对的模板参数重新绘制，图框与位置可能调整。请人工确认，不作加工或实测依据。"])
    report["sha256"] = digest(report)
    return render, report, changes, {"frame_sha256": render["reference_sha256"]}, proposed
