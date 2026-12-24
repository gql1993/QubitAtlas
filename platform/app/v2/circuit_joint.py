"""Identify one capacitively coupled SQUID–readout pair and quantize its two active modes.

Only connections supported by the selected sheet are stamped. The external port,
the reference conductor and any additional constraints remain explicit inputs.
"""
from __future__ import annotations


import numpy as np

from . import circuit_quantum, device_solver

VERSION = "qa-coupled-circuit/1"


def _boundaries(roles, grounded):
    choices = []
    b, p = roles["b"], roles["port"]
    if not grounded:
        if p:
            choices.append(dict(key="port_ground", label=f"端口 {p} 理想接地",
                description=f"把 {p} 视为理想交流地，保留 Ct。{b} 仍为浮置回端。忽略端口损耗。"))
        choices.append(dict(key="port_open", label=f"端口 {p} 开路" if p else f"回端 {b} 浮置",
            description="不引入对地寄生电容。端口和回端的自由电荷取零，理想浮置极限下两模解耦。"))
    choices.append(dict(key="return_ground", label=f"谐振腔回端 {b} 接地",
        description=("沿用图中的回端接地。" if grounded else f"额外假设 {b} 接理想交流地。")
                    + "Crq 直接耦合两个模式。" + ("Ct 不参与这两个模式。" if p else "")))
    return choices


def _fields(bindings, components):
    def make(key, text, unit, lo, hi, example):
        if key in bindings:
            item = components[bindings[key]]
            text = f'{text} · {item["label"]} ({item["id"]})'
        return dict(key=key, label=text, unit=unit, min=lo, max=hi, example=example)
    rows = [
        make("ic1_na", "临界电流", "nA", .01, 500, 20.),
        make("ic2_na", "临界电流", "nA", .01, 500, 18.),
        make("cq_ff", "对地等效电容，不含 Crq", "fF", 1., 10000., 80.),
        make("cr_ff", "谐振电容", "fF", 1., 10000., 100.),
        make("inductance_nh", "谐振电感", "nH", .1, 200., 9.),
        make("crq_ff", "耦合电容", "fF", 0., 10000., 6.),
    ]
    if "ct_ff" in bindings:
        rows.append(make("ct_ff", "端口电容", "fF", .001, 10000., 12.))
    rows.append(make("flux_phi0", "外磁通", "Φ₀", -.5, .5, .15))
    return rows


def _pair(squid, lc, parts, nets, blocked, graph_sha):
    """Use incidence, not designators or component ordering, to assign every branch."""
    left, right = set(squid["nets"]), set(lc["nets"])
    common = left & right
    core = set(squid["components"] + lc["components"])
    if len(core) != 5 or len(common) > 1:
        return None
    def attached(node):
        return {link["component"] for link in nets[node]["terminals"]}
    def endpoints(item):
        return {p["net"] for p in item["ports"]}
    def is_cap(item):
        return (item["kind"] == "capacitor" and item["evidence"] and len(item["ports"]) == 2
                and len(endpoints(item)) == 2)
    def clean(node):
        net = nets[node]
        return (node not in blocked and net["open"] is False and net["evidence"]
                and len(attached(node)) == len(net["terminals"])
                and all(t["direction"] == "unknown" for t in net["terminals"]))
    if not all(clean(n) for n in left | right):
        return None
    extra = set.union(*(attached(n) for n in left | right)) - core
    grounds = {k for k in extra if parts[k]["kind"] == "ground"}
    if any(len(parts[k]["ports"]) != 1 or not parts[k]["evidence"] for k in grounds):
        return None
    explicit = set.union(set(), *(endpoints(parts[k]) for k in grounds))
    extra -= grounds
    if len(extra) not in (1,2) or not all(is_cap(parts[k]) for k in extra):
        return None
    bridges = [k for k in extra if endpoints(parts[k]) & (left-right) and endpoints(parts[k]) & (right-left)]
    if len(bridges) != 1:
        return None
    bridge = bridges[0]
    points = endpoints(parts[bridge])
    q, = points & left
    a, = points & right
    g, = left - {q}
    b, = right - {a}
    if explicit & {q,a} or (common and common != {b}):
        return None
    # Junction identities determine the parameter order even if the drawing enumerates
    # the two branches in reverse. Duplicate labels do not assign the same handle.
    junctions = sorted((parts[i] for i in core if parts[i]["kind"] == "junction_symbol"),
                       key=lambda c:(c["label"], c["id"]))
    def item(group, kind):
        return next(i for i in group["components"] if parts[i]["kind"] == kind)
    bindings = dict(cq_ff=item(squid,"capacitor"), ic1_na=junctions[0]["id"], ic2_na=junctions[1]["id"],
                    cr_ff=item(lc,"capacitor"), inductance_nh=item(lc,"inductor"), crq_ff=bridge)
    extra.remove(bridge)
    port, external = None, []
    if extra:
        ct, = extra
        ends = endpoints(parts[ct])
        if b not in ends or len(ends - (left | right)) != 1:
            return None
        port, = ends - {b}
        if not clean(port):
            return None
        terminals = attached(port) - {ct}
        if not terminals or any(parts[i]["kind"] != "terminal" or len(parts[i]["ports"]) != 1
                                or not parts[i]["evidence"] for i in terminals):
            return None
        external = [dict(component=i, net=port, label=parts[i]["label"]) for i in sorted(terminals)]
        bindings["ct_ff"] = ct
    nodes = list(dict.fromkeys(n for n in (q,a,b,g,port) if n))
    roles = dict(q=q, a=a, b=b, ground=g, port=port)
    ids = list(bindings.values())
    labels = [parts[k]["label"] for k in ids]
    warnings = [
        f"请核对 {g} 为量子比特参考端、{q} 为岛节点，谐振模式取 {a} − {b}。"
        + ("参考端未识别到地符号，需人工确认。" if g not in explicit else ""),
        "量子比特对地等效电容含结电容与并联寄生，不含 Crq。避免把已含耦合的总电容再次叠加。",
        "端口采用理想边界，不含传输线、耗散或其他寄生。忽略 SQUID 环路电感，偏置电荷取零。"]
    return dict(kind="coupled", id=device_solver.digest(dict(version=VERSION, graph=graph_sha,
                roles=roles, bindings=bindings)), roles=roles, bindings=bindings, components=ids,
                nets=nodes, labels=labels, external=external, grounds=sorted(explicit),
                title=f"联合仿真 · {parts[bridge]['label']} · SQUID {q} ↔ 读出 {a}",
                fields=_fields(bindings, parts), warnings=warnings,
                boundaries=_boundaries(roles, b in explicit or b == g))


def discover(candidates, components, nets, blocked, graph_sha):
    joint, seen = [], set()
    for sq in [c for c in candidates if c["kind"] == "squid"]:
        endpoints = {x["component"] for x in sq["external"]}
        for lc in candidates:
            if lc["kind"] != "lc" or not any(x["component"] in endpoints for x in lc["external"]):
                continue
            pair = _pair(sq, lc, components, nets, blocked, graph_sha)
            if pair and pair["id"] not in seen:
                seen.add(pair["id"])
                joint.append(pair)
    return joint


def _elements(parts, candidate, params):
    units = {f["key"]:f["unit"] for f in candidate["fields"]}
    rows = []
    for key, cid in candidate["bindings"].items():
        c = parts[cid]
        rows.append(dict(component=cid, label=c["label"], symbol=c["kind"],
                         terminals=[dict(port=p["id"], net=p["net"]) for p in c["ports"]],
                         evidence=c["evidence"], parameter=key, value=params[key], unit=units[key]))
    return rows


def capacitance(roles, elements, boundary):
    """Stamp physical edges. Then change coordinates and eliminate only cyclic variables.

    Use [q, r=a-b, b, p] with p the optional port, omitting constrained coordinates.
    Free coordinates have zero conjugate charge. At zero Crq a redundant common
    potential may remain: discard only the exactly decoupled null coordinate.
    """
    g, q, a, b, p = (roles[k] for k in ("ground","q","a","b","port"))
    nodes = [n for n in (q,a,b,p) if n and n != g]
    matrix = np.zeros((len(nodes), len(nodes)))
    stamps, values = [], {}
    for part in elements:
        if part["symbol"] != "capacitor":
            continue
        ends = [t["net"] for t in part["terminals"]]
        v = np.array([int(n == ends[0])-int(n == ends[1]) for n in nodes])
        matrix += part["value"] * np.outer(v, v)
        values[part["parameter"]] = part["value"]
        stamps.append(dict(component=part["component"], parameter=part["parameter"],
                           nets=ends, incidence=v.tolist(), value_ff=part["value"]))
    cq, cr, k = (values[key] for key in ("cq_ff","cr_ff","crq_ff"))
    fixed = [g]
    if boundary == "return_ground":
        if b != g:
            fixed.append(b)
        # Ct, when present, now terminates at ground outside both modes.
        coupling = k
        note = f"{b} 取交流地。Crq 直接连接 q 与 r，Cₘ = Crq。"
    elif boundary == "port_ground" and p and b != g:
        fixed.append(p)
        ct = values["ct_ff"]
        coupling = k*ct/(k+ct)
        note = f"{p} 取理想交流地。令回端 {b} 的共模电荷为零，Cₘ = Crq × Ct / (Crq + Ct)。"
    elif boundary == "port_open" and b != g:
        coupling = 0.
        note = "理想浮置且无额外对地寄生，自由坐标电荷取零。Crq 不形成交流回路，Cₘ = 0。"
    else:
        raise ValueError("端口边界与节点结构不匹配。")
    free = [n for n in (b, p) if n and n not in fixed]
    # Physical node flux = T @ (qubit flux, readout differential flux, free fluxes).
    transform = np.zeros((len(nodes), 2+len(free)))
    transform[nodes.index(q),0] = transform[nodes.index(a),1] = 1.
    for j, node in enumerate(free, 2):
        transform[nodes.index(node),j] = 1.
        if node == b:
            transform[nodes.index(a),j] = 1.
    transformed = transform.T @ matrix @ transform
    reduced = transformed[:2,:2].copy()
    if free:
        # Eliminate the port leaf first, then the common coordinate. This
        # avoids inverting the nearly singular floating block at small Crq.
        for col in range(len(transformed)-1, 1, -1):
            axis = transformed[:col,col]
            pivot = transformed[col,col]
            if pivot > 0:
                transformed = transformed[:col,:col]-np.outer(axis, axis)/pivot
            elif abs(pivot) < 1e-10 and np.max(np.abs(axis)) < 1e-10:
                transformed = transformed[:col,:col]
            else:
                raise ValueError("自由节点电荷约束无法消元，请检查电容和参考端。")
        reduced = transformed
    # Evaluate the equivalent closed form in parallel to avoid roundoff at the open limit.
    effective = [[cq+coupling, -coupling if coupling else 0.], [-coupling if coupling else 0., cr+coupling]]
    if not np.allclose(reduced, effective, rtol=1.e-9, atol=1.e-8):
        raise ValueError("节点消元与支路串并联复核不一致，请核对接地和端口。")
    det = cq*cr + (cq+cr)*coupling
    inverse = [[(cr+coupling)/det, coupling/det], [coupling/det, (cq+coupling)/det]]
    return dict(nodes=nodes, matrix_ff=matrix.tolist(), stamps=stamps, reference=g,
                fixed_nodes=fixed, free_nodes=free, free_charge_c=0., transform=transform.tolist(),
                transform_columns=["q","r",*free], effective_nodes=["q","r"], effective_ff=effective,
                inverse_per_ff=inverse, coupling_ff=coupling, reduction=note,
                determinant_ff2=det, max_residual_ff=float(np.max(np.abs(reduced-effective))))


def _netlist(elements, roles, params, boundary):
    lines = ["QA COUPLED 1", "REF "+roles["ground"]]
    names = {"cq_ff":"C_Q", "ic1_na":"JJ1", "ic2_na":"JJ2", "cr_ff":"C_R",
             "inductance_nh":"L_R", "crq_ff":"C_RQ", "ct_ff":"C_T"}
    for part in elements:
        nodes = " ".join(t["net"] for t in part["terminals"])
        lines.append(f'{names[part["parameter"]]} {nodes} {part["value"]} {part["unit"]}')
    lines.extend([f'LOOP JJ1 JJ2 flux={params["flux_phi0"]} Phi0',
                  f'MODE q={roles["q"]}-{roles["ground"]} r={roles["a"]}-{roles["b"]}',
                  f'BOUNDARY {boundary} port={roles["port"] or "none"} ng=0 Qfree=0'])
    return "\n".join(lines)


def simulate(graph, components, candidate, selection):
    params = selection["parameters"]
    roles = candidate["roles"]
    boundary = next(b for b in candidate["boundaries"] if b["key"] == selection["boundary"])
    elements = _elements(components, candidate, params)
    cap = capacitance(roles, elements, boundary["key"])
    evaluated = circuit_quantum.solve(cap["effective_ff"], params)
    notes = [*candidate["warnings"], boundary["description"]]
    warnings = ["本次采用示例参数，仅用于验证流程。" if selection["origin"] == "example"
                else "采用手工填写的参数，数值与来源尚需工程复核。", *notes, *evaluated["warnings"]]
    model = dict(version=VERSION, kind="coupled", scope="lossless_two_mode", roles=roles,
                 source={k:graph[k] for k in ("sha256", "page", "kind", "algorithm")},
                 nodes=candidate["nets"], elements=elements, external=candidate["external"],
                 grounds=candidate["grounds"], parameters=params, assumptions=notes, boundary=boundary,
                 capacitance=cap, solver=circuit_quantum.VERSION, netlist_format="QubitAtlas coupled",
                 **{k:evaluated[k] for k in ("hamiltonian","result","convergence")})
    netlist = _netlist(elements, roles, params, boundary["key"])
    return dict(candidate=candidate, selection=selection, model=model, netlist=netlist,
                metrics=evaluated["metrics"], curve=evaluated["curve"], warnings=warnings,
                input_sha256=device_solver.digest(dict(version=VERSION, selection=selection,
                                                        solver=circuit_quantum.VERSION)))
