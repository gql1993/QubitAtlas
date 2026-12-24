"""Current, read-only SQ-01 evidence. Never substitute the concept for a delivered layout."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.encoders import jsonable_encoder

from . import device_solver as solver


def _step(key, title, state, summary, detail):
    return dict(key=key, title=title, state=state, summary=summary, detail=detail)


def _sheets(ctx, oid):
    return [s for s in ctx["sheets"] if any(o["id"] == oid for o in s["objects"])]


def _specs(ctx, oid):
    # On the assembly and Q1 show the full dependency set, not just local CΣ.
    return [p for p in ctx["parameters"] if oid in ("OBJ-CHIP", "OBJ-Q1") or p["object_id"] == oid]


def _parameter_step(ctx, oid):
    specs = _specs(ctx, oid)
    needed = [p for p in specs if p["key"] in solver.REQUIRED] or specs
    ready, reviewed, missing = set(), set(), []
    for spec in specs:
        eligible = [v for v in spec["values"] if v["status"] in ("candidate", "confirmed")
                    and not v["stale"] and v["dictionary_status"] not in ("conflict", "retired")]
        if eligible:
            ready.add(spec["key"])
            if any(v["status"] == "confirmed" for v in eligible):
                reviewed.add(spec["key"])
        elif spec in needed:
            missing.append(spec["label"])
    state = "pending"
    if needed and not missing:
        state = "available" if all(s["key"] in reviewed for s in needed) else "partial"
    elif len(missing) < len(needed):
        state = "partial"
    elif any(v["stale"] for s in needed for v in s["values"]):
        state = "stale"
    label = "能谱" if oid in ("OBJ-CHIP", "OBJ-Q1") else "输入"
    detail = "待补 " + "、".join(missing) if missing else "可选择记录试算，须复核适用条件、样品与假设。"
    if oid in ("OBJ-CHIP", "OBJ-Q1"):
        detail += f"　可选读出参数 {len(ready.intersection(solver.OPTIONAL))}/2"
    return {**_step("parameters", "器件参数", state, f"{label} {len(needed)-len(missing)}/{len(needed)}", detail),
            "missing": missing}


def summarize(ctx, oid):
    sheets = _sheets(ctx, oid)
    related = {d["revision_id"] for s in sheets for d in s["related"]}
    book = ctx["book"]
    drawings = _step(
        "drawings", "测量图纸", "available" if sheets and book else "pending",
        f"{len(sheets)} 页 · {len(related)} 份配图" if sheets else "待核对原件",
        "按原理图页码和原件摘要关联。图纸核验状态另列。" if sheets
        else "需导入原理图并核对修订和文件摘要。")
    draft = ctx["concept"] or {}
    layers = [g["cad_layer"] for g in draft.get("groups", []) if g["object_id"] == oid]
    binding = next((b for b in ctx["bindings"] if b["object_id"] == oid), None)
    if binding:
        status = ("stale", "定位已过期", "请重新核对交付版本、单元和图层。") if binding["stale"] else (
            "available", f'{binding["cell"]} · {binding["layer"]}/{binding["datatype"]}',
            f'来自 {binding["filename"]}，仅定位图形，不推算电学值。')
    elif layers:
        status = ("concept", f'{draft["revision"]} 补绘稿', "、".join(layers) + "。尚未绑定交付 GDS。")
    else:
        status = ("pending", "待关联 GDS", "选择交付版图的单元与图层。")
    layout = _step("layout", "芯片版图", *status)
    parameters = _parameter_step(ctx, oid)
    runs = [r for r in ctx["runs"] if oid in r["object_ids"]]
    active = [r for r in runs if not r["stale"]]
    simulation = _step(
        "simulation", "模型仿真", "available" if active else "stale" if runs else "pending",
        f"{len(active)} 条有效引用" if active else "需重新计算" if runs else "未保存仿真",
        f"共 {len(runs)} 个含该对象的快照，{len(runs)-len(active)} 个依据已变化。结果未作实物标定。"
        if runs else "保存包含该器件的 Q1 仿真，保留输入与模型版本。")
    measured = [r for r in ctx["measurements"] if r["object_id"] == oid]
    candidates = [r for r in measured if r["kind"] == "spectroscopy"
                  and r["simulation_run_id"] in {run["id"] for run in active}
                  and any(f["status"] == "verified" for f in r["fits"])]
    detail = "仅统计具有可校验原件的本器件测次。"
    if oid == "OBJ-Q1":
        detail = f"{len(candidates)} 条关联当前仿真且有已核验拟合的频谱。对照时还需核对样品与工况。"
    measurement = _step(
        "measurements", "实测记录",
        "pending" if not measured else "partial" if oid == "OBJ-Q1" and not candidates else "available",
        f"{len(measured)} 条测次" if measured else "未见测次原件", detail)
    stages = [drawings, layout, parameters, simulation, measurement]
    # GDS can be missing during an explicitly conditional prediction.
    if not sheets:
        next_step = ("drawings", "先核对原理图文件与页码映射。")
    elif parameters["missing"]:
        next_step = ("parameters", "补齐模型输入并登记出处。缺少交付版图时可用明确的假设试算。")
    elif not active:
        next_step = ("simulation", "选择有效参数保存仿真快照。" if not runs else "核对过期原因并重新计算。")
    elif oid == "OBJ-Q1" and not candidates:
        next_step = ("measurements", "导入关联该仿真的独立 Q1 频谱，登记并核验 f₀₁ 拟合。")
    elif oid == "OBJ-Q1":
        next_step = ("measurements", "选择对应测次与拟合，核对磁通、样品及实测偏差。")
    elif layout["state"] != "available":
        next_step = ("layout", "核对交付 GDS 的版本、单元及器件位置。")
    else:
        next_step = ("measurements", "核对本器件的测次、样品与来源。")
    return {
        "object_id": oid, "stages": stages, "next_stage": next_step[0], "next_action": next_step[1],
        "pages": [s["page"] for s in sheets], "layers": layers,
        "run_ids": [r["id"] for r in runs], "measurement_ids": [r["id"] for r in measured],
    }


def report(ctx, oid):
    if oid not in ctx["trace"]:
        raise ValueError("当前项目没有该器件")
    summary = ctx["trace"][oid]
    obj = next(o for o in ctx["objects"] if o["id"] == oid)
    concept = ctx["concept"] or {}
    model = {k: concept[k] for k in ("revision", "status", "topcell", "unit", "files", "warnings")
             if k in concept}
    if model:
        model["groups"] = [{k: v for k, v in g.items() if k != "polygons"}
                           for g in concept["groups"] if g["object_id"] == oid]
    sheets = _sheets(ctx, oid)
    data = jsonable_encoder({
        "schema": "sq01-device-trace-v1", "project_id": ctx["project_id"],
        "generated_at": datetime.now(timezone.utc), "object": obj, "trace": summary,
        "scope": "当前器件关联清单。图纸映射与模型输入分列。补绘稿仅供定位讨论。拟合核验不能代替模型标定。",
        "book": ctx["book"], "companions": ctx.get("companions", []), "sheets": sheets,
        "concept": model or None,
        "bindings": [b for b in ctx["bindings"] if b["object_id"] == oid],
        "model": {"version": solver.MODEL, "required": solver.REQUIRED, "optional": solver.OPTIONAL},
        "parameters": _specs(ctx, oid),
        "runs": [r for r in ctx["runs"] if r["id"] in summary["run_ids"]],
        "measurements": [r for r in ctx["measurements"] if r["id"] in summary["measurement_ids"]],
        "warnings": ctx["warnings"],
    })
    return {**data, "sha256": solver.digest(data)}
