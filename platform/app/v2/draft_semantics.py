"""Display-only engineering evidence. Never use extracted text as instructions or calibration.

Only digest-bound sheet roles can supply object IDs. A sheet link says nothing
about the physical sample, wiring or the values used by a solver.
"""
from __future__ import annotations

from collections import Counter
import re

_MAX_ROWS, _MAX_CHARS, _MAX_FACTS = 384, 512, 24
_NUM = r"[+\-−]?[0-9]{1,9}(?:\.[0-9]{1,9})?"
_GAP = r"(?:R1\s*[-–与和/]\s*Q1|Q1\s*[-–与和/]\s*R1)\s*(?:GAP|gap|间隙|间距)"
# Keep SI prefixes case sensitive. Never interpret a bare axis number, an
# equation or the second half of a split dimension as a parameter.
_FIELDS = (
    (_GAP, "R1–Q1 间隙标注", "nm µm mm"),
    (r"临界电流(?:\s*I[cC])?|Ic", "临界电流", "nA µA mA"),
    (r"结电阻(?:\s*R)?", "结电阻", "Ω kΩ MΩ"),
    (r"结电容(?:\s*C)?", "结电容", "fF pF"),
    (r"总岛电容(?:\s*CΣ)?", "总岛电容", "fF pF"),
    (r"互电容", "互电容", "fF pF"),
    (r"低温|测试温度|温度", "温度", "mK K"),
    (r"电流", "电流", "nA µA mA"),
    (r"共振频率|工作频率|载波频率|频率|CLK|XY|READ[ _-](?:IN|OUT)", "频率", "Hz kHz MHz GHz"),
    (r"强度|功率", "功率", "dBm"),
    (r"脉宽|长度|时长", "时长", "ps ns µs ms"),
)
_FIELD = re.compile(
    r"(?<![a-zA-Z0-9_])(?:" + "|".join(f"(?P<f{i}>{key})" for i, (key, _, _) in enumerate(_FIELDS)) +
    r")\s*[:：=（(]?\s*(?P<op>≤|≥|<=|>=|<|>|±)?\s*(?P<lo>" + _NUM +
    r")(?:\s*[~～–—至-]\s*(?P<hi>" + _NUM + r"))?\s*"
    r"(?P<unit>[nuµμmkMGpf]?(?:Hz|A|F|K|m|s|Ω)|dBm)(?![A-Za-z0-9_/²³]|\s*[±~～至–—−-])"
)
_CONTEXT = re.compile(r"(驱动脉冲|XY线脉冲|Z偏置脉冲|Z线脉冲|π(?:/2)?(?:、π)?\s*脉冲|读取微波|读出微波)\s*[:：]")
_PORT = re.compile(r"(CLK|XY|Z|READ[ _-](?:IN|OUT)|XY_IN|Z_RESERVE)(?:线|\s*\([^)]{1,24}\))?", re.I)
_ELEMENT = re.compile(r"(?<![A-Za-z0-9_])(?:[QRJ][1-9][0-9]{0,2}|SQUID|JJ-[AB]|Crq|CXY|Ct|CJ|Cr|Lr)(?![A-Za-z0-9_])")
_RELATIONS = (
    ("谐振腔-量子比特色散耦合", "色散耦合", "谐振腔与量子比特"),
    ("将谐振腔与读出线以电容或电感方式耦合", "谐振腔与读出线", "电容或电感耦合，方式未定"),
    ("输入XY线，用于驱动量子比特", "驱动路径", "XY 线驱动量子比特"),
    ("Φ0 = h/2e 是单位磁通量子", "磁通量子", "Φ₀ = h / 2e"),
    ("理想的约瑟夫森结、等效电容和等效电阻", "等效元件", "理想结、电容与电阻"),
)
_NEGATED = re.compile(r"禁止|取消|删除|改成|修改|忽略|不要|不得|不采用|不使用|并非|勿|非示例|错误|无效|未接|断开|未耦合")
_TEMPLATE_KEYS = {"width_mm": "板长", "height_mm": "板宽", "hole_mm": "孔径", "edge_mm": "孔心距边",
                  "pulse_ns": "驱动时长", "delay_ns": "延时", "readout_ns": "读出时长"}


def _fact(kind, label, value, basis, evidence, ids=()):
    return {"kind": kind, "label": label, "value": value, "basis": basis,
            "evidence": evidence, "object_ids": list(ids)}


def _quantities(line, location):
    # Scope a frequency/power/duration only to an explicit channel heading in
    # the same text item. Multiple headings can share a single DWG annotation.
    headings = list(_CONTEXT.finditer(line))
    for match in _FIELD.finditer(line):
        index = next(i for i in range(len(_FIELDS)) if match[f"f{i}"])
        _, label, units = _FIELDS[index]
        unit = match["unit"].replace("μ", "µ").replace("u", "µ")
        if unit not in units.split():
            continue
        name = match[f"f{index}"]
        op, a, b = match["op"] or "", match["lo"], match["hi"]
        if b and (op or float(a.replace("−", "-")) > float(b.replace("−", "-"))):
            continue
        if unit != "dBm" and unit not in ("nA", "µA", "mA") and a.startswith(("-", "−")):
            continue
        if op == "±" and a.startswith(("-", "+", "−")):
            continue
        heading = next((h for h in reversed(headings) if h.end() <= match.start()), None)
        if heading and re.search(r"[。；;：:]", line[heading.end():match.start()]):
            heading = None
        qualifier = ""
        if name in ("频率", "功率", "强度", "脉宽", "长度", "电流", "时长") and heading:
            qualifier = heading[1]
        elif label == "频率" and not name.endswith("频率"):
            qualifier = name
        elif name == "脉宽" or name.endswith("频率"):
            label = name
        if qualifier:
            label = qualifier + " · " + label
        separator = " 至 " if b and b.startswith(("-", "−")) else "–"
        raw = op + a + (separator + b if b else "") + " " + unit
        snippet = (heading[0] + " … " if heading and qualifier == heading[1] else "") + match[0]
        fact = _fact("constraint" if b or op else "parameter", label, raw, "explicit",
                     location + " · " + snippet)
        yield fact, match[0]


def _rows(lines, warnings):
    for number, text in enumerate(lines[:_MAX_ROWS], 1):
        if not isinstance(text, str):
            continue
        if len(text) > 4096:
            warnings.append("过长文字条目未作语义推断，请查原图。")
            continue
        # A single DWG entry can contain a whole list of disconnected steps.
        # Do not carry an earlier channel heading into the next line.
        parts = text.splitlines()
        for row, part in enumerate(parts, 1):
            if len(part) > _MAX_CHARS:
                warnings.append("过长文字条目未作语义推断，请查原图。")
                continue
            line = " ".join(part.split())
            if line and line.isprintable() and not _NEGATED.search(line):
                yield str(number) + (f".{row}" if len(parts) > 1 else ""), line


def _text_evidence(kind, page, lines, warnings):
    if kind in {"png", "jpeg"}:
        # A raster has no embedded text layer. OCR uses its own evidence path.
        return
    prefix = {"pdf": f"PDF 第 {page} 页文字行", "dwg": "DWG 提取条目", "dxf": "DXF 文字条目"}[kind]
    ports, elements = {}, {}
    if len(lines) > _MAX_ROWS:
        warnings.append(f"仅分析前 {_MAX_ROWS} 条文字记录。")
    for number, line in _rows(lines, warnings):
        loc = f"{prefix} {number}"
        for fact, phrase in _quantities(line, loc):
            yield fact, number, phrase
        port = _PORT.fullmatch(line)
        if port:
            ports.setdefault(port[1].upper().replace("READ-", "READ "), (number, port[1]))
        for symbol in _ELEMENT.findall(line):
            elements.setdefault(symbol, (number, symbol))
        if line in ("约瑟夫森结", "量子比特", "谐振腔", "电流源", "电压表", "量子芯片", "读取线"):
            elements.setdefault(line, (number, line))
        for phrase, label, relation in _RELATIONS:
            if phrase in line and not re.search(r"不|无|非|未|拒绝|排除|[?？]", line):
                yield _fact("relation", label, relation, "explicit", loc + " · " + phrase), number, phrase
        response = re.search(r"(?<![A-Za-z0-9_])S/?21(?![A-Za-z0-9_])", line)
        if response:
            yield _fact("signal", "响应标记", "S₂₁", "explicit", loc + " · " + response[0]), number, response[0]
        if re.search(r"\d\s*\(\s*\d+\s*\)\s*ns", line):
            warnings.append("括号内的时间数字含义待核，未换算成脉宽或容差。")
    for labels, typ, label in ((ports, "signal", "信号标注"), (elements, "object", "位号与元件符号")):
        if labels:
            shown = list(labels)[:10]
            refs = dict.fromkeys(labels[x][0] for x in shown)
            fact = _fact(typ, label, " · ".join(shown), "explicit", prefix + " " + "、".join(refs))
            # A group of different symbols may cover disconnected parts of the sheet.
            number, original = labels[shown[0]]
            yield fact, number, original if len(shown) == 1 else None
        if len(labels) > 10:
            warnings.append(label + "只列前十项。")


def _timing_evidence(timing):
    scale = timing["time_scale"]
    ticks = "、".join(f"{t['ns']:g}" for t in scale["ticks"])
    yield _fact("signal", "断轴前刻度", ticks + " ns", "explicit", "DXF · TIME (ns) 标注与刻度线一一匹配")
    trace = "、".join(timing["xy_handles"])
    for index, p in enumerate(timing["pulses"], 1):
        yield _fact("parameter", f"XY 脉冲 {index}", f"{p['width_ns']:g} ns", "inferred",
                    f"DXF 图元 {trace} · 断轴前 {p['start_ns']:g}–{p['end_ns']:g} ns")
    if timing["kind"] == "t2star":
        first, second = timing["pulses"]
        wait = second["start_ns"] - first["end_ns"]
        yield _fact("relation", "两次 XY 之间的空档", f"{wait:g} ns", "inferred",
                    f"第二次起点 {second['start_ns']:g} ns 减去第一次终点 {first['end_ns']:g} ns")
    start, end = timing["read_start_ns"], timing["pulses"][-1]["end_ns"]
    yield _fact("parameter", "读出起点", f"{start:g} ns", "inferred", "DXF · READ IN 包络上升沿左端")
    yield _fact("parameter", "读出输出起点", f"{timing['read_out_start_ns']:g} ns", "inferred",
                "DXF · READ OUT 包络上升沿左端")
    yield _fact("relation", "驱动结束至读出", f"{start-end:g} ns", "inferred",
                f"READ IN 起点 {start:g} ns 减去末次 XY 终点 {end:g} ns")


def _indexed(sheet, spec):
    if sheet:
        ref = f"图册第 {sheet['page']} 页 · {sheet['title']}"
        for label, keys in (("器件候选", ("Q1", "R1", "SQUID", "JJA", "JJB")),
                            ("测控与环境", ("WAVE", "ACQ", "CRYO"))):
            roles = {"OBJ-" + key for key in keys}
            items = [o for o in sheet["objects"] if o["id"] in roles]
            if items:
                value = " · ".join(o["id"].removeprefix("OBJ-") + " " + o["role"] for o in items)
                yield _fact("object", label, value, "curated", ref, [o["id"] for o in items])
        if sheet["related"]:
            yield _fact("relation", "图册关联", " · ".join(r["filename"] for r in sheet["related"]),
                        "curated", ref + " · 已核对文件摘要")
    if spec:
        ref = "已核对生成记录、原件摘要和对象修订"
        if spec["kind"] == "chain":
            yield _fact("relation", "模板节点顺序", " → ".join(spec["nodes"]), "curated", ref)
        for key, label in _TEMPLATE_KEYS.items():
            if key in spec["parameters"]:
                value = f"{spec['parameters'][key]:g} {key.split('_')[-1]}"
                yield _fact("parameter", "模板 · " + label, value, "curated", ref)


def extract(kind, lines, *, page=1, sheet=None, timing=None, spec=None, locate=None):
    """Report bounded, independently sourced facts. Never merge project identities by label."""
    warnings, facts, seen = [], [], set()
    if timing:
        facts.extend(_timing_evidence(timing))
        warnings.append("时序从断轴前的图形推算，未据此标定脉冲或推算读出时长。")
    facts.extend(_indexed(sheet, spec))
    for item, number, phrase in _text_evidence(kind, page, lines, warnings):
        signature = (item["kind"], item["label"], item["value"])
        if signature in seen:
            continue
        if len(facts) >= _MAX_FACTS:
            warnings.append(f"本页仅列前 {_MAX_FACTS} 项，更多标注请查原图。")
            break
        seen.add(signature)
        if kind == "pdf" and locate and phrase:
            # Resolve only the retained source match, never the formatted value,
            # editorial summary or a different occurrence elsewhere on the page.
            if box := locate(number, phrase):
                item["bbox"] = box
        facts.append(item)
    # Direct and calculated evidence first. Display the curated mappings separately.
    facts.sort(key=lambda item: (item["basis"] == "curated", item["label"] == "温度"))
    counts = Counter(f["kind"] for f in facts)
    quantities = Counter(f["label"] for f in facts if f["kind"] in ("parameter", "constraint"))
    if any(count > 1 for count in quantities.values()):
        warnings.append("同名参数含多处不同标注，请逐项核对信号和单位。")
    if "驱动脉冲 · 频率" in quantities:
        warnings.append("驱动载频与计算中的峰值驱动 Ω/(2π) 含义不同，后者需独立标定。")
    if counts["parameter"] or counts["constraint"]:
        warnings.append("数值和范围供审图核对，未作为实测值或设计约束写回。")
    if counts["object"] or counts["relation"]:
        warnings.append("图示关联不能确认实物接线、样品身份或单结对应关系。")
    names = {"parameter": "参数", "constraint": "范围", "signal": "信号", "object": "对象", "relation": "关联"}
    summary = " · ".join(f"{label} {counts[k]}" for k, label in names.items() if counts[k])
    return {"summary": summary or "暂无可核对的工程标注", "facts": facts, "warnings": list(dict.fromkeys(warnings))}
