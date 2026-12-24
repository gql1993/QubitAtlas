"""Build isolated or capacitively coupled models from reviewed vector topology.

The graph must be generated on the server.  A selection only supplies the
candidate digest, review decision and scalar inputs, never a netlist to run.
"""
from __future__ import annotations

from collections import Counter
import math
import re

from . import circuit_joint, design_analysis, device_solver

VERSION = "qa-parallel-circuit/1"
_TYPES = {
    ("capacitor", "inductor"): "lc",
    ("capacitor", "junction_symbol", "junction_symbol"): "squid",
}


def _fields(kind, parts):
    if kind == "lc":
        return [
            dict(key="capacitance_ff", label="并联电容", unit="fF", min=.001, max=1e6, example=100.),
            dict(key="inductance_nh", label="并联电感", unit="nH", min=.001, max=1e4, example=6.),
        ]
    labels = ["临界电流 " + c["label"] + " · " + c["id"] for c in _junctions(parts)]
    labels.extend(["总岛电容 CΣ", "外磁通"])
    return [dict(key=k, label=label, unit=device_solver.UNITS[k], min=lo, max=hi,
                 example=design_analysis.EXAMPLE[k])
            for (k, (lo, hi)), label in zip(design_analysis.LIMITS.items(), labels)]


def _junctions(parts):
    return sorted((c for c in parts if c["kind"] == "junction_symbol"),
                  key=lambda c: (c["label"], c["id"]))


def _index(rows, prefix):
    result = {}
    for row in rows:
        key = row["id"]
        if not re.fullmatch(prefix + r"[1-9][0-9]*", key) or key in result:
            raise ValueError("器件或网络编号重复或无效。")
        result[key] = row
    return result


def _inspect(graph):
    """Check both sides of every contact before accepting even a named group."""
    components = _index(graph["components"], "C")
    nets = _index(graph["nets"], "N")
    ports = {}
    for cid, part in components.items():
        for port in part["ports"]:
            if port["id"] in ports or port["net"] not in nets:
                raise ValueError("端口重复或未绑定网络。")
            ports[port["id"]] = (cid, port["net"])
    for nid, net in nets.items():
        for link in net["terminals"]:
            if ports.pop(link["port"], None) != (link["component"], nid):
                raise ValueError("器件端口与网络记录不一致。")
    if ports:
        raise ValueError("网络端缺少器件对应端口。")
    return components, nets


def _candidate(group, components, nets, blocked, graph_id):
    node_ids = group["nets"]
    if len(set(node_ids)) != 2 or len(node_ids) != 2 or blocked.intersection(node_ids):
        return None
    parts = [components[cid] for cid in group["components"]]
    kind = _TYPES.get(tuple(sorted(c["kind"] for c in parts)))
    if not kind or len(set(group["components"])) != len(parts):
        return None
    pair = set(node_ids)
    if any(len(c["ports"]) != 2 or {p["net"] for p in c["ports"]} != pair for c in parts):
        return None
    if any(not c["evidence"] or not c["label"] for c in parts):
        return None
    external, grounds = [], set()
    for nid in node_ids:
        net = nets[nid]
        counts = Counter(t["component"] for t in net["terminals"])
        if (net["open"] is not False or not net["evidence"] or any(v != 1 for v in counts.values())
                or any(t["direction"] != "unknown" for t in net["terminals"])):
            return None
        for cid in counts.keys() - set(group["components"]):
            c = components[cid]
            # Never drop another branch spanning the same two terminals.
            if pair.issubset(p["net"] for p in c["ports"]):
                return None
            if c["kind"] == "ground":
                grounds.add(nid)
            else:
                external.append(dict(net=nid, component=cid, label=c["label"]))
    if len(grounds) == 2:
        return None
    external.sort(key=lambda t: (t["net"], t["component"]))
    warnings = []
    if external:
        refs = "、".join(f'{t["label"]} ({t["component"]})' for t in external[:6])
        warnings.append(f"边界外共 {len(external)} 个端接，如 {refs}。未计算外部负载与耦合。")
    if kind == "squid":
        warnings.append("请确认两只叉形符号为约瑟夫森结，且构成可调磁通环路。CΣ 需另给总岛电容，不能直接取图示单个电容。")
    else:
        warnings.append("假设电感、电容理想无损，仅求孤立并联支路的谐振频率与电纳。")
    labels = [c["label"] for c in parts]
    return dict(
        id=device_solver.digest(dict(version=VERSION, graph=graph_id, nets=node_ids, components=group["components"])),
        kind=kind, title=("SQUID" if kind == "squid" else "并联 LC") + " · " + " / ".join(labels)
                         + " · " + " ↔ ".join(node_ids),
        labels=labels, components=list(group["components"]), nets=list(node_ids),
        fields=_fields(kind, parts), warnings=warnings, external=external, grounds=sorted(grounds),
    )


def discover(graph: dict) -> dict:
    """Bind each eligible model to a single evidence-bearing page and port map."""
    candidates, warnings = [], []
    if graph and graph.get("status") == "candidate" and graph.get("parallel_groups"):
        try:
            if (not re.fullmatch("[0-9a-f]{64}", graph["sha256"])
                    or type(graph["page"]) is not int or graph["page"] < 1
                    or not graph["kind"] or not graph["algorithm"]):
                raise ValueError("原图摘要、页码或拓扑版本无效。")
            graph_id = device_solver.digest(graph)
            components, nets = _inspect(graph)
            blocked = {i["net"] for i in graph["issues"]}
            blocked.update(nid for cross in graph["crossings"] for nid in cross["nets"])
            for group in graph["parallel_groups"]:
                candidate = _candidate(group, components, nets, blocked, graph_id)
                if candidate:
                    candidates.append(candidate)
            skipped = len(graph["parallel_groups"]) - len(candidates)
            if skipped:
                warnings.append(f"已略过 {skipped} 组含歧义连接或不符合模型要求的并联支路。")
            candidates.extend(circuit_joint.discover(candidates, components, nets, blocked, graph_id))
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("拓扑记录不完整，请从原图重新识别。") from exc
    if not candidates:
        warnings.append("未找到端点齐全且无歧义的并联 LC 或双结并联电容支路。请核对器件、断线、交叉与接地。")
    return dict(candidates=candidates, warnings=warnings)


def _selection(graph, selection):
    if (not isinstance(selection, dict)
            or set(selection) - {"boundary"} != {"candidate_id", "confirmed", "origin", "parameters"}
            or selection["confirmed"] is not True or selection["origin"] not in ("manual", "example")):
        raise ValueError("请确认支路连接、模型简化及参数来源。")
    candidate = next((c for c in discover(graph)["candidates"] if c["id"] == selection["candidate_id"]), None)
    if not candidate:
        raise ValueError("该支路与本次拓扑不符，请重新识别并确认。")
    if candidate["kind"] == "coupled":
        if selection.get("boundary") not in [item["key"] for item in candidate["boundaries"]]:
            raise ValueError("请明确选择当前拓扑允许的端口边界条件。")
    elif "boundary" in selection:
        raise ValueError("孤立子电路不接受联合模型的端口边界。")
    raw = selection["parameters"]
    if not isinstance(raw, dict) or set(raw) != {f["key"] for f in candidate["fields"]}:
        raise ValueError("请按所选支路提供完整参数，核对单位并移除无关字段。")
    parameters = {}
    for field in candidate["fields"]:
        value = raw[field["key"]]
        if type(value) not in (float, int) or not field["min"] <= value <= field["max"]:
            raise ValueError(f'{field["label"]} 须在 {field["min"]} 到 {field["max"]} {field["unit"]} 范围内。')
        if selection["origin"] == "example" and value != field["example"]:
            raise ValueError("已修改示例值，请标明手动输入。")
        parameters[field["key"]] = float(value)
    return candidate, {**selection, "parameters": parameters}


def _elements(parts, parameters):
    keys = {"capacitor": "capacitance_ff", "inductor": "inductance_nh"}
    junctions = {c["id"]: f"ic{i}_na" for i, c in enumerate(_junctions(parts), 1)}
    rows = []
    for c in parts:
        key = junctions[c["id"]] if c["id"] in junctions else keys[c["kind"]]
        rows.append(dict(component=c["id"], label=c["label"], symbol=c["kind"],
                         terminals=[dict(port=p["id"], net=p["net"]) for p in c["ports"]],
                         evidence=list(c["evidence"]), parameter=key, value=parameters[key],
                         unit="nH" if key == "inductance_nh" else device_solver.UNITS[key]))
    return rows


def _lc(model, params):
    c, l = params["capacitance_ff"] * 1e-15, params["inductance_nh"] * 1e-9
    f0 = 1 / (2 * math.pi * math.sqrt(l*c))
    z0 = math.sqrt(l/c)
    model.update(solver="ideal_parallel_lc", equations=["f0 = 1/(2π√(LC))", "B(ω) = ωC − 1/(ωL)"],
                 result=dict(f0_ghz=f0 / 1e9, impedance_scale_ohm=z0), netlist_format="SPICE subcircuit")
    nodes = " ".join(model["nodes"])
    netlist = (f"* Ideal parallel LC. Values in F and H.\n.SUBCKT QA_LC {nodes}\n"
               f"C1 {nodes} {c:.15g}\nL1 {nodes} {l:.15g}\n.ENDS QA_LC")
    metrics = [dict(label="谐振频率 f₀", value=f0 / 1e9, unit="GHz"),
               dict(label="特征阻抗 √(L/C)", value=z0, unit="Ω")]
    # Evaluate the signed susceptance either side of resonance, avoiding 1/Y at Y=0.
    points = []
    for i in range(50, 151):
        ratio = i / 100
        points.append(dict(x=f0*ratio / 1e9, y=(ratio - 1 / ratio) * 1e3 / z0))
    return netlist, metrics, dict(x_label="频率", x_unit="GHz", y_label="并联电纳 B", y_unit="mS", points=points)


def _squid(model, params, warnings):
    baseline = design_analysis.spectrum(params)
    reference = design_analysis.check_solver(params, baseline)
    model.update(solver=design_analysis.VERSION, result=baseline, reference=reference,
                 netlist_format="QubitAtlas SQUID", ng=0., ncut=design_analysis.NCUT,
                 equations=["H = 4 EC n² − EJ_eff cos(φ)", "EC = e²/(2 CΣ)",
                            "EJ_eff = |EJ1 + EJ2 exp(2πi Φ/Φ₀)|", "EJi = ℏ Ici/(2e)"])
    model["assumptions"].extend(reference["assumptions"])
    warnings.extend(reference["warnings"])
    nodes = " ".join(model["nodes"])
    netlist = (f"QA SQUID 1\nC_SUM {nodes} {params['capacitance_ff']} fF\n"
               f"JJ1 {nodes} Ic={params['ic1_na']} nA\nJJ2 {nodes} Ic={params['ic2_na']} nA\n"
               f"LOOP JJ1 JJ2 flux={params['flux_phi0']} Phi0\nng=0 ncut={design_analysis.NCUT}")
    metrics = [dict(label=label, value=baseline[k], unit=unit) for k, label, unit in (
        ("f01_ghz", "跃迁频率 f₀₁", "GHz"), ("f12_ghz", "跃迁频率 f₁₂", "GHz"),
        ("anharmonicity_mhz", "非谐性 α", "MHz"), ("ej_over_ec", "EJ / EC", "1"))]
    points, low_ratio = [], False
    # Include the selected bias even if it is off the uniform grid.
    for x in sorted({i / 100 for i in range(-100, 101)} | {params["flux_phi0"]}):
        data = design_analysis.spectrum({**params, "flux_phi0": x})
        low_ratio |= data["ej_over_ec"] < 20
        points.append(dict(x=x, y=data["f01_ghz"]))
    if low_ratio:
        warnings.append("扫描段内存在 EJ/EC < 20 的点，电荷色散可能显著。结果固定 ng = 0，忽略环路电感。")
    return netlist, metrics, dict(x_label="外磁通", x_unit="Φ₀", y_label="跃迁频率 f₀₁", y_unit="GHz", points=points)


def simulate(graph: dict, selection: dict) -> dict:
    """Rebuild and evaluate the user's confirmed candidate. No writes or network."""
    candidate, selection = _selection(graph, selection)
    params = selection["parameters"]
    components = _index(graph["components"], "C")
    if candidate["kind"] == "coupled":
        return circuit_joint.simulate(graph, components, candidate, selection)
    parts = [components[cid] for cid in candidate["components"]]
    warnings = list(candidate["warnings"])
    if selection["origin"] == "example":
        warnings.insert(0, "本次采用示例参数，仅用于验证流程。")
    else:
        warnings.insert(0, "采用手工填写的参数，数值与来源尚需工程复核。")
    model = dict(version=VERSION, kind=candidate["kind"], scope="isolated_two_node",
                 source={k: graph[k] for k in ("sha256", "page", "kind", "algorithm")},
                 nodes=candidate["nets"], elements=_elements(parts, params), external=candidate["external"],
                 grounds=candidate["grounds"], parameters=params, assumptions=list(candidate["warnings"]))
    if candidate["kind"] == "lc":
        netlist, metrics, curve = _lc(model, params)
    else:
        netlist, metrics, curve = _squid(model, params, warnings)
    return dict(candidate=candidate, selection=selection, model=model, netlist=netlist,
                metrics=metrics, curve=curve, warnings=warnings,
                input_sha256=device_solver.digest(dict(version=VERSION, selection=selection)))
