"""Local CAD intent classification, parameter extraction and an opt-in loopback LLM.

Only drawing data crosses this boundary. Neither engine returns executable CAD
instructions. The drawing endpoint applies the same geometry checks to both.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from http.client import HTTPConnection, HTTPException
import json
import math
import os
import re
import unicodedata
from urllib.parse import urlsplit


_TITLES = {"chain": "量子比特测量链路图", "timing": "Rabi 脉冲时序图",
           "plate": "四孔封装底板平面图", "layout": "A01 R1-Q1 间隙试改"}
_NODES = ["微波源", "衰减器", "Q1", "隔离器", "低温放大器", "采集卡"]
_DEFAULTS = {"chain": {}, "timing": {"pulse_ns": 40, "delay_ns": 100, "readout_ns": 500},
             "plate": {"width_mm": 40, "height_mm": 30, "hole_mm": 4, "edge_mm": 5},
             "layout": {"gap_um": 160}}
_SAMPLES = {
    "chain": ("测量链路", "读出链路", "测控框图", "连接框图", "测量框图", "测量原理图", "输入链连接图",
              "信号链", "测控链路", "微波源 衰减器 放大器 采集卡", "measurement chain"),
    "timing": ("Rabi 时序", "脉冲时序", "时序图", "驱动脉宽 延迟 读出", "矩形脉冲",
               "拉比脉冲", "读出延迟", "rabi timing"),
    "plate": ("封装底板", "四孔安装板", "四孔平板", "封装板", "四角开孔", "底板 孔径 边距",
              "孔中心距边", "安装板 孔径", "安装孔底板", "plate"),
    "layout": ("A01 补绘版图", "R1 Q1 间隙", "R1 Q1 间距", "A01 版图", "A01 gap"),
}
_HELP = "请描述测量链路、Rabi 矩形时序、四孔底板或 A01 的 R1-Q1 间隙。"


def _features(text: str) -> Counter:
    """Chinese character bigrams and Latin engineering identifiers."""
    grams = Counter()
    for token in re.findall(r"[a-z]+[0-9]*|[一-龥]+", text.lower()):
        if token.isascii():
            grams[token] += 1
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


_TRAINING = [(kind, _features(example)) for kind, examples in _SAMPLES.items()
             for example in examples]


def _classify(text: str) -> str | None:
    """Nearest labelled example by cosine similarity, abstaining on weak matches."""
    vector = _features(text)
    length2 = sum(v*v for v in vector.values())
    if not length2:
        return None
    scores = {}
    for kind, example in _TRAINING:
        dot = sum(n * vector[key] for key, n in example.items())
        score = dot / math.sqrt(length2 * sum(v*v for v in example.values()))
        scores[kind] = max(scores.get(kind, 0), score)
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    return first if scores[first] >= 0.22 and scores[first] - scores[second] > 0.04 else None


_SCALE = {
    "ns": {"ps": ".001", "皮秒": ".001", "ns": "1", "纳秒": "1", "us": "1000",
           "微秒": "1000", "ms": "1000000", "毫秒": "1000000", "s": "1e9", "秒": "1e9"},
    "mm": {"um": ".001", "微米": ".001", "mm": "1", "毫米": "1", "cm": "10", "厘米": "10",
           "m": "1000", "米": "1000"},
    "um": {"nm": ".001", "纳米": ".001", "um": "1", "微米": "1", "mm": "1000", "毫米": "1000"},
}
_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_UNIT = r"(?:[a-zμ]+|皮秒|纳秒|微秒|毫秒|秒|纳米|微米|毫米|厘米|米|英寸|公分|寸)"
_SET = r"\s*(?:调整|修改|更改|改|设|设置|调)?\s*(?:为|成|到|至|是|=|:)?\s*"
_FIELDS = {
    "timing": {"delay_ns": r"(?:读出)?(?:延迟|延时|间隔|等待|delay)(?:时间|时长)?",
               "readout_ns": r"(?:读取|读出|采集|readout)(?:脉冲)?(?:窗口|时长|脉宽|宽度|时间|长度|持续)?",
               "pulse_ns": r"驱动(?:脉冲)?(?:时长|脉宽|宽度|时间|持续)?|脉冲宽度|脉宽|脉冲|pulse"},
    "plate": {"width_mm": r"长度?", "height_mm": r"宽度?|高度?",
              "hole_mm": r"孔径|孔直径|直径|[⌀ØΦφ]",
              "edge_mm": r"(?:孔(?:中心|心)?)?(?:边距|(?:距|到)(?:板)?边(?:缘)?(?:的?距离)?)"},
    "layout": {"gap_um": r"间隙|间距|距离|gap"},
}


def _convert(number: str, unit: str, destination: str):
    unit = unit.lower().replace("μ", "u") or destination
    if unit not in _SCALE[destination]:
        raise ValueError(f"单位无法换算，请使用 {destination}。")
    value = Decimal(number) * Decimal(_SCALE[destination][unit])
    if not value.is_finite() or value < 0 or value > 10**12:
        raise ValueError("请核对输入数值的范围和单位。")
    return int(value) if value == int(value) else float(value)


def _extract(text: str, kind: str) -> dict:
    values = {}
    if re.search(r"(?:增加|减少|增大|减小|缩短|延长|加宽|变窄)(?!\s*[为到至])", text):
        raise ValueError("请使用绝对目标值，例如“间隙改成 180 微米”。")
    text = re.sub(rf"从\s*{_NUMBER}\s*(?:{_UNIT})?\s*(?=改|调|变|到|至)", "", text, flags=re.I)
    if kind == "plate":
        size = re.search(rf"({_NUMBER})\s*({_UNIT})?\s*[×x*]\s*({_NUMBER})\s*({_UNIT})?", text, re.I)
        if size:
            w, wu, h, hu = size.groups("")
            values["width_mm"] = _convert(w, wu or hu, "mm")
            values["height_mm"] = _convert(h, hu or wu, "mm")
            text = text[:size.start()] + " " + text[size.end():]
        # The editor labels the axes 长×宽. Also accept an explicit 宽×高 pair.
        if "高" in text and "宽" in text and "长" not in text:
            text = text.replace("宽", "长")
    for key, label in _FIELDS[kind].items():
        pattern = rf"(?:{label}){_SET}({_NUMBER})\s*({_UNIT})?"
        for match in list(re.finditer(pattern, text, re.I)):
            number, unit = match.groups("")
            value = _convert(number, unit, key.split("_")[-1])
            if key in values and value != values[key]:
                raise ValueError("同一参数给出了多个数值，请只填写目标值。")
            values[key] = value
        # A readout pulse width must not be parsed again as the drive width.
        text = re.sub(pattern, " ", text, flags=re.I)
    if kind == "layout" and "gap_um" not in values:
        # A bare follow-up such as 改成 175 微米 is safe in an existing A01
        # draft. Never interpret an arbitrary dimension as the R1–Q1 gap.
        gap = re.fullmatch(rf"{_SET}({_NUMBER})\s*(μm|um|nm|mm|微米|纳米|毫米)", text, re.I)
        if gap:
            values["gap_um"] = _convert(*gap.groups(), "um")
            return values
    if re.search(rf"(?<![a-z0-9]){_NUMBER}\s*{_UNIT}", text, re.I):
        raise ValueError("有尺寸或时长未能对应到参数，请将每个数值和单位放在参数名称后面。")
    return values


_ARROW = r"(?:[-=]+>|→|➜|⇒|⟶|依次连接|连接到)"


def _node_list(text: str, previous: list[str]) -> list[str] | None:
    text = re.sub(r"开始\s*,?\s*依次连接", "→", text)
    if "从" in text and "到" in text:
        text = re.sub(r",?\s*(?:再|最后)?到", "→", text.replace("连接到", "→"))
    if re.search(_ARROW, text) or "、" in text or text.count(",") >= 2:
        text = re.split(r":|包括|节点为|链路为|依次为", text)[-1].strip()
        if "," in text and re.search(r"链路|框图|原理图|信号链|连接图", text.split(",", 1)[0]):
            text = text.split(",", 1)[1]
        text = re.sub(r"^(?:请|帮我|画|一张|一个|绘制|生成|从|将|把|依次|包括|\s)+", "", text)
        text = re.sub(r"^(?:测量|读出|测控)?(?:链路|框图|原理图|信号链|连接图)图?\s+", "", text)
        return [x.strip() for x in re.split(_ARROW + "|、|,", text)]
    if not previous:
        return None
    nodes = previous.copy()
    for i, label in enumerate(nodes):
        edit = re.fullmatch(rf"(?:请)?(?:把|将|在)?\s*{re.escape(label)}\s*"
                            r"(后面?|前面?|改成|替换为|改为|更名为)\s*"
                            r"(?:(?:新增|增加|插入|加上|添加|加)\s*(?:一个|一台|一只)?)?\s*(.+)", text)
        remove = re.fullmatch(rf"(?:删除|移除|去掉)\s*{re.escape(label)}", text)
        if (edit or remove) and nodes.count(label) > 1:
            raise ValueError("同名节点有多处，请使用箭头重新指定完整链路。")
        if edit:
            action, value = edit.groups()
            if action[0] in "前后":
                nodes.insert(i + int(action[0] == "后"), value.strip())
            else:
                nodes[i] = value.strip()
            return nodes
        if remove:
            nodes.pop(i)
            return nodes
    return None


def _offline(text: str, current: dict | None) -> tuple[dict, list[str]]:
    text = " ".join(unicodedata.normalize("NFKC", text).split()).strip(" 。")
    title = re.fullmatch(rf"(?:把|将)?(?:标题|图名){_SET}(.+)", text)
    if current and title:
        return {**current, "title": title[1].strip(" “”。")}, ["已保留原图参数，仅更新图名。"]
    kind = _classify(text)
    if re.search(_ARROW, text) and not re.search(r"间隙|间距|gap", text, re.I):
        kind = "chain"
    if current and current["kind"] == "chain" and re.search(r"删除|移除|去掉|前|后|替换|更名|改[成为]", text):
        if _node_list(text, current["nodes"]) is not None:
            kind = "chain"
    kind = kind or (current or {}).get("kind")
    if kind not in _TITLES:
        raise ValueError(_HELP)
    if kind == "timing" and re.search(r"高斯|T[12]|Ramsey|echo|DRAG|回波|拉姆齐", text, re.I):
        raise ValueError("当前模板仅支持单个 Rabi 矩形驱动脉冲及读出窗口。")
    if kind == "plate" and re.search(r"(?:[一二三五六七八九]|(?<!\d)[12356789])\s*(?:个)?孔|厚度|倒角|螺纹", text):
        raise ValueError("当前模板仅支持矩形底板与四个等径圆孔的平面图。")
    base = current if current and kind == current["kind"] else {}
    spec = {"kind": kind, "title": base.get("title", _TITLES[kind]), "nodes": [], "parameters": {}}
    notes = []
    if kind == "chain":
        nodes = _node_list(text, base.get("nodes", []))
        if nodes is None:
            if base:
                raise ValueError("请用箭头列出完整链路，或指定已有节点，例如“在 Q1 后添加隔离器”。")
            if not re.search(r"链|框图|测量原理图|连接图|chain", text, re.I):
                raise ValueError(_HELP)
            nodes = _NODES.copy()
            target = re.search(r"Q\d+", text, re.I)
            if target:
                nodes[nodes.index("Q1")] = target[0].upper()
            notes.append("采用示例节点，使用箭头可指定节点顺序。")
        spec["nodes"] = nodes
    else:
        values = _extract(text, kind)
        if kind == "layout":
            if (not (base or re.search(r"A01", text, re.I) or
                     (re.search(r"R1", text, re.I) and re.search(r"Q1", text, re.I)))
                    or any(int(n) != 1 for n in re.findall(r"[RQ](\d+)", text, re.I))
                    or not values or re.search(r"线宽|线距|长度|宽度|半径|厚度|直径|岛臂|耦合端", text)):
                raise ValueError("仅支持 A01 补绘版图的 R1-Q1 间隙，请指定目标间隙，例如 160 微米。")
            notes.append("仅试改 A01 补绘版图的 R1-Q1 间隙，原始基线保持不变。")
        if not values and (base or re.search(r"\d", re.sub(r"[QR]\d+|4孔", "", text, flags=re.I))):
            raise ValueError("未识别目标数值。请写明参数名称和单位，例如“脉宽 40 ns”或“孔径 4 mm”。")
        spec["parameters"] = {**base.get("parameters", _DEFAULTS[kind]), **values}
        if len(values) < len(_DEFAULTS[kind]):
            notes.append("未指定的参数沿用当前草图。" if base else "未指定的参数采用示例值，请逐项核对。")
    notes.append("本地样例分类与规则提取，仅支持模板所列字段。请核对尺寸、单位与连接顺序。")
    return spec, notes


def _config():
    name = os.getenv("QUBITATLAS_DRAFT_MODEL", "").strip()
    try:
        url = urlsplit(os.getenv("QUBITATLAS_DRAFT_MODEL_URL", ""))
        if (name and url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost")
                and url.username is None and url.port and url.path == "/v1/chat/completions"
                and not url.query and not url.fragment):
            return ("::1" if url.hostname == "::1" else "127.0.0.1"), url.port, name
    except ValueError:
        pass
    return None


def capabilities() -> dict:
    config = _config()
    return {"model_available": bool(config), "model_name": config[2] if config else ""}


_SYSTEM = """你是制图助手。只返回一个严格 JSON 对象，包含 kind、title、nodes、parameters，禁止代码、命令或额外字段。
标题为1到40个字符。以下是全部图种及默认参数。只有 chain 的 nodes 非空，其他图种使用 []。
chain 为测量链路，按信号方向列出2到8个节点，每个最多20个字符，parameters 为 {}。
timing 为单个矩形 Rabi 脉冲与读出时序，参数 {"pulse_ns":40,"delay_ns":100,"readout_ns":500}。
plate 为四孔矩形底板，参数 {"width_mm":40,"height_mm":30,"hole_mm":4,"edge_mm":5}，长×宽对应 width_mm×height_mm，edge_mm 是孔中心距边。
layout 仅可试改 A01 补绘版图 R1-Q1 间隙，参数 {"gap_um":160}，50到250整数微米且不能为130。
修改当前图时保留未涉及字段。数值按字段单位换算。若要求超出能力或不清楚则返回 {}。"""


def _unambiguous_dict(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("模型返回了重复字段。")
    return data


def _model(prompt: str, current: dict | None, *, system: str = _SYSTEM) -> dict:
    config = _config()
    if not config:
        raise ValueError("尚未配置可用的本机模型地址和名称，请改用离线辅助或检查服务配置。")
    host, port, name = config
    content = json.dumps({"prompt": prompt, "current": current}, ensure_ascii=False)
    payload = {"model": name, "stream": False, "max_tokens": 768, "temperature": 0,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    headers = {"Content-Type": "application/json"}
    if token := os.getenv("QUBITATLAS_DRAFT_MODEL_KEY"):
        headers["Authorization"] = f"Bearer {token}"
    # Use a numeric loopback host directly. No proxies, redirects or URL supplied by clients.
    connection = HTTPConnection(host, port, timeout=25)
    try:
        connection.request("POST", "/v1/chat/completions", json.dumps(payload).encode(), headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError
        content = json.loads(raw)["choices"][0]["message"]["content"]
        return json.loads(content, object_pairs_hook=_unambiguous_dict)
    except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise ValueError("本机模型未返回有效草图，请核对模型服务及 JSON 输出，或改用离线辅助。") from None
    finally:
        connection.close()


def _validate(spec: dict) -> dict:
    if not isinstance(spec, dict) or set(spec) != {"kind", "title", "nodes", "parameters"}:
        raise ValueError("未得到完整的绘图方案。" + _HELP)
    kind, title, nodes, params = (spec[k] for k in ("kind", "title", "nodes", "parameters"))
    if not isinstance(kind, str) or kind not in _TITLES:
        raise ValueError(_HELP)
    if not isinstance(title, str) or not title.strip() or len(title) > 40 or not title.isprintable():
        raise ValueError("请使用 1 到 40 个可显示字符作为图名。")
    if (not isinstance(nodes, list) or not (2 <= len(nodes) <= 8 if kind == "chain" else not nodes)
            or any(not isinstance(n, str) or not n.strip() or len(n) > 20 or not n.isprintable() for n in nodes)):
        raise ValueError("请给出 2 到 8 个链路节点，名称为 1 到 20 个可显示字符。")
    if (not isinstance(params, dict) or params.keys() != _DEFAULTS[kind].keys()
            or any(type(v) not in (float, int) or not 0 <= v <= 10**12 for v in params.values())):
        raise ValueError("参数字段或数值与图种不符，请核对输入。")
    return spec


def assist(prompt: str, current: dict | None = None, use_model: bool = False) -> dict:
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
        raise ValueError("请输入 1 到 2000 字的绘图需求。")
    if current is not None:
        # Never send project IDs, source files, revisions or other object metadata to a model.
        current = _validate({k: current.get(k) for k in ("kind", "title", "nodes", "parameters")})
    if use_model:
        spec = _model(prompt.strip(), current)
        notes = ["由本机大模型建议，生成图纸前请核对参数、单位、节点和未明确指定的值。"]
    else:
        spec, notes = _offline(prompt, current)
    return {"spec": _validate(spec), "engine": "local_model" if use_model else "local_classifier",
            "notes": notes}
