"""Read-only SQ-01 evidence inventory. A matched record is never a pass verdict."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import math

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from . import device_chain, device_solver, drawing_sheets, models as m
from .measurement_import import demo_label
from .seed import DUMMY_SHA, SYSTEM_USER


PROJECT = device_chain.PROJECT
SEED_SAMPLE = "SMP-SQ01-A01"
SAMPLE_ROUTE = "intake"
BOOK = "SQ01-MEAS-PDF"

# Stable source IDs come from import_sq01_drawings.py. A title alone cannot
# disambiguate the two conflicting DWG title blocks or the repeated sheet IDs.
DRAWINGS = {
    "MEAS-PDF": ("测量图册", 1, "逐页核对 11 页。第 10、11 页共用图号，须区分文件摘要、修订和页码。"),
    "MEAS-VSDX": ("图册源文件", 10, "核对源文件与 PDF 页序、双结编号、端口及图签。"),
    "MEAS-SCHEMATIC": ("测量原理图 DWG", 4, "核对 GJ2.455.004FL 与第 4 页的对应，澄清 30 (5) ns、2000 (5) ns 括号含义。"),
    "JJ-CRYO-BLOCK": ("低温结测量框图", 1, "核对低温偏置、回扫方向和电压采集位置。"),
    "JJ-CRYO-SCH": ("低温结原理图", 1, "核对 001T 与图册次序，明确被测 J1/J2 对应 JJ-A 或 JJ-B。"),
    "JJ-ROOM-BLOCK": ("室温结测量框图", 2, "核对 I±、V± 四探针接线与实际样品。"),
    "JJ-ROOM-SCH": ("室温结原理图", 2, "确认单结或双结并联电阻，分别列明支路与温度。"),
    "RES-FQ-BLOCK": ("谐振腔测量框图", 3, "记录 S₂₁ 两端参考面、扫频区间和功率。"),
    "RES-FQ-SCH": ("谐振腔原理图", 3, "区分加载 Q、内损耗 Q 和外耦合 Q，核对 Ct、Crq、Cxy 网络。"),
    "RABI-TIMING": ("Rabi 时序", 4, "DXF 单位 m，时间轴为 ns。50 ns 为轴标，另附实发波形与冻结 π 脉宽。"),
    "T1-TIMING": ("T1 时序", 6, "流程写 π、时序写 π/2。核实实际制备脉冲，区分 DXF 单位 m 与时间轴 ns。"),
    "T2STAR-TIMING": ("T2* 时序", 7, "核实两次 π/2 与自由演化时间，区分 DXF 单位 m 与时间轴 ns。"),
    "T2ECHO-BLOCK": ("T2echo 框图", 8, "图签为室温电学测量框图。核查底图、回波序列与读出时刻。"),
    "RB-BLOCK": ("随机基准框图", 9, "图签为室温电学测量框图。核查底图、随机序列及逆门。"),
}
RECIPES = {
    "JJ-CRYO": "JJ-CRYO-SCH", "JJ-ROOM": "JJ-ROOM-SCH", "RES-FQ": "RES-FQ-SCH",
    "RABI": "RABI-TIMING", "T1": "T1-TIMING", "T2STAR": "T2STAR-TIMING",
    "T2ECHO": "T2ECHO-BLOCK", "RB": "RB-BLOCK",
}
DEFINITIONS = {
    "f01": "用频率表述 0→1 跃迁，列明样品、磁通和温度。",
    "f_r": "确认 R1 的裸腔频率或加载频率及扫频功率参考面。",
    "g": "区分角频率 g 与 g/2π，注明耦合对象、提取方法和单位。",
    "R_n": "区分单结、并联等效电阻，登记偏置与温度。",
    "W_chip": "核对宽度来源、切割余量、样品批次和公差。",
    "t_chip": "核对实际基片厚度、工艺叠层与公差。",
}
REQUIREMENTS = {
    "F01": "单比特频率", "FR": "谐振腔频率", "G": "耦合强度", "RN": "室温结电阻",
    "CHIP-W": "芯片宽度", "CHIP-T": "芯片厚度",
}


def row(key, title, state, detail, action, target="", record="", **evidence):
    return {"key": key, "title": title, "state": state, "detail": detail, "action": action,
            "target": target, "record": record or "", "evidence": evidence}


def group(code, title, items):
    items = list(items)
    return {"code": code, "title": title, "rows": items, "counts": dict(Counter(r["state"] for r in items))}


def _review(session, kind, revision):
    if not revision:
        return {}
    review = session.scalar(select(m.ReviewRecord).where(
        m.ReviewRecord.entity_type == kind, m.ReviewRecord.entity_id == revision.id,
    ).order_by(m.ReviewRecord.created_at.desc(), m.ReviewRecord.id.desc()).limit(1))
    if not review:
        return {}
    return {"reviewer": review.reviewer, "decision": review.decision,
            "reviewed_at": review.created_at, "note": review.note, "checks": review.checks}


def _review_state(revision, review, *, drawing=False):
    if revision.status == "rejected":
        return "blocked", "已退回，核对原因并重新送审"
    if revision.status == "candidate":
        return "review", "候选修订，等待签核"
    if revision.status != ("verified" if drawing else "current"):
        return "blocked", "修订已失效"
    # The existing review endpoints store the decision and timestamp on ReviewRecord.
    if (review.get("reviewer") in (None, SYSTEM_USER) or not review.get("reviewed_at")
            or revision.reviewed_by not in (None, review.get("reviewer")) or review.get("decision") != "accept"):
        return "review", "待核对签认人和接受记录"
    if drawing and not all(review["checks"].get(k) is True for k in ("source", "geometry", "interfaces", "units")):
        return "review", "缺少来源、几何、接口或单位复核记录"
    return "recorded", "可查签核记录"


def _drawings(session, ctx):
    by_number = {d.number: d for d in session.scalars(select(m.Drawing).where(
        m.Drawing.project_id == PROJECT, m.Drawing.number.in_(drawing_sheets.DIGESTS)))}
    present = {d["revision_id"]: d for d in ctx["drawings"]}
    refs = {}
    for suffix, (title, page, action) in DRAWINGS.items():
        number = "SQ01-" + suffix
        obj = by_number.get(number)
        rev = None
        if obj:
            # Include rejected last submissions even when there is a previous current revision.
            rev = session.scalar(select(m.DrawingRevision).where(
                m.DrawingRevision.drawing_id == obj.id).order_by(m.DrawingRevision.revision_no.desc()).limit(1))
        review = _review(session, "drawing_revision", rev)
        meta = {"number": number, "page": page, "review": review,
                "book_revision": (ctx["book"] or {}).get("revision_id")}
        state, detail = "missing", "缺少图纸修订"
        if rev:
            state, detail = _review_state(rev, review, drawing=True)
            meta.update(revision_id=rev.id, sha256=rev.artifact_sha, filename=rev.filename,
                        expected_sha256=drawing_sheets.DIGESTS[number], status=rev.status,
                        current_revision_id=obj.current_revision_id)
            if rev.status != "rejected":
                if rev.id not in present:
                    state, detail = "blocked", "原件缺失、摘要不符或修订已停用"
                elif rev.artifact_sha != drawing_sheets.DIGESTS[number]:
                    state, detail = "blocked", "原件已换版，重新核对图页与对象映射"
                elif suffix == "MEAS-PDF" and present[rev.id]["page_count"] != len(drawing_sheets.SHEETS):
                    state, detail = "blocked", "图册页数不符，重新核对映射"
                else:
                    refs[suffix] = (rev.id, state)
            if review.get("note"):
                detail += " · " + review["note"]
        yield row(number, title, state, detail, action, "drawing" if obj else "",
                  obj.id if obj else "", **meta)

    for suffix, source in RECIPES.items():
        rid = "RCP-SQ01-" + suffix
        obj = session.scalar(select(m.TestRecipe).where(m.TestRecipe.project_id == PROJECT, m.TestRecipe.id == rid))
        rev = session.scalar(select(m.TestRecipeRevision).where(
            m.TestRecipeRevision.recipe_id == rid).order_by(m.TestRecipeRevision.revision_no.desc()).limit(1)) if obj else None
        title, page, action = DRAWINGS[source]
        review = _review(session, "test_recipe_revision", rev)
        meta = {"page": page, "review": review, "expected_drawing": "SQ01-" + source,
                "book_revision": (ctx["book"] or {}).get("revision_id")}
        state, detail = "missing", "缺少配方修订"
        if rev:
            state, detail = _review_state(rev, review)
            meta.update(revision_id=rev.id, status=rev.status, drawing_revision_id=rev.drawing_revision_id)
            ref, ref_state = refs.get(source, (None, "missing"))
            if rev.status != "rejected":
                if obj.status != "active" or not ref or rev.drawing_revision_id != ref:
                    state, detail = "blocked", "配方已停用、底图缺失或引用的图纸修订已变化"
                elif ref_state != "recorded":
                    state, detail = "review", "所引图纸仍待核验"
                elif state == "recorded" and obj.current_revision_id != rev.id:
                    state, detail = "blocked", "当前配方指针与签核版本不同"
            if review.get("note"):
                detail += " · " + review["note"]
        yield row(rid, obj.name if obj else title + "配方", state, detail, action,
                  "recipe" if obj else "", rid if obj else "", **meta)

    ramsey = [d for d in present.values() if "ramsey" in (d["title"] + d["number"] + d["filename"]).lower()
              or "拉姆齐" in d["title"]]
    yield row("ramsey", "Ramsey 独立时序", "review" if ramsey else "missing",
              f"有 {len(ramsey)} 份名称匹配的原件，需确认适用性" if ramsey else "未识别单独的 Ramsey 时序图",
              "第 5 页须核对两次 π/2 间的 Z 偏置与相位，不套用 T2* 时序。",
              "drawing" if ramsey else "", ramsey[0]["drawing_id"] if ramsey else "",
              page=5, book_revision=(ctx["book"] or {}).get("revision_id"),
              candidates=[r["revision_id"] for r in ramsey])


def _parameters(session, ctx):
    dictionaries = list(session.scalars(select(m.ParameterDictionary).where(
        m.ParameterDictionary.project_id == PROJECT, m.ParameterDictionary.adjudication_status != "retired"
    ).order_by(m.ParameterDictionary.id)))
    for symbol, action in DEFINITIONS.items():
        matched = [d for d in dictionaries if d.symbol == symbol]
        if not matched:
            yield row("dictionary-" + symbol, symbol, "missing", "字典中未登记", action)
        for d in matched:
            signed = d.adjudication_status == "confirmed" and d.adjudicated_by not in (None, SYSTEM_USER)
            state = "blocked" if d.adjudication_status == "conflict" else "review"
            if signed and d.definition and d.applicable_condition and d.source_ref and d.canonical_unit:
                state = "recorded"
            yield row(d.id, f"{d.symbol} · {d.canonical_name}", state,
                      f"{d.canonical_unit} · {d.adjudication_status} · {d.adjudicated_by or '待裁决'}",
                      action, "parameter", d.id, definition=d.definition, source=d.source_ref,
                      conditions=d.applicable_condition, adjudicated_at=d.adjudicated_at)

    for k, title in REQUIREMENTS.items():
        rid = "REQ-SQ01-" + k
        req = session.scalar(select(m.Requirement).where(m.Requirement.project_id == PROJECT, m.Requirement.id == rid))
        rev = session.scalar(select(m.RequirementRevision).where(
            m.RequirementRevision.requirement_id == rid
        ).order_by(m.RequirementRevision.revision_no.desc()).limit(1)) if req else None
        if not rev:
            yield row(rid, title + "指标", "missing", "缺少指标修订", "核对资料来源及工作点。")
            continue
        signed = (rev.status == "current" and req.current_revision_id == rev.id and req.status == "active"
                  and rev.reviewed_by not in (None, SYSTEM_USER) and rev.unit and rev.condition)
        state = "recorded" if signed else "blocked" if rev.status == "rejected" else "review"
        value = rev.target_value if rev.target_value is not None else f"{rev.target_min}–{rev.target_max}"
        yield row(rid, title + "指标", state, f"{value} {rev.unit} · " + (
            "有签核记录" if signed else "核对修订与签认人"), rev.acceptance_rule or "补齐验收规则。",
            "requirement", rid, revision_id=rev.id, conditions=rev.condition, source=rev.source_page,
            reviewer=rev.reviewed_by, status=rev.status)

    for item in ctx["parameters"]:
        active = [v for v in item["values"] if not v["stale"] and v["status"] in ("candidate", "confirmed")]
        backed = [v for v in active if v["source_kind"] != "assumption" and v["status"] == "confirmed"
                  and v["dictionary_status"] == "confirmed" and v.get("sample_id") != SEED_SAMPLE]
        state = ("recorded" if backed else "review" if active else "blocked" if item["values"] else "missing")
        yield row(item["key"], item["label"], state,
                  f"{len(active)} 条有效候选或已确认值，{len(backed)} 条有非手填来源和双重确认",
                  ("核对参数来源、单位、同样品与工况，保存能谱快照。" if item["key"] in device_solver.REQUIRED
                   else "仅在估算读出时需要。核实 fᵣ 与 g/2π 的适用条件。"),
                  "#device/" + item["object_id"], unit=item["unit"], dictionary=item["dictionary_status"],
                  sources=[{"id": v["id"], "kind": v["source_kind"], "sample_id": v.get("sample_id"),
                            "status": v["status"], "stale_reasons": v["stale_reasons"]} for v in item["values"]])
    yield row("lr-cr", "Lr、Cr 元件释义", "review", "来源资料第 47、52 页需逐项裁决",
              "核实物理量、量纲、节点与适用回路，并保留人工判断依据。", "#device/OBJ-R1")


def _layout(session, ctx):
    if not ctx["layouts"]:
        yield row("gds", "芯片 GDS", "missing", "没有可读的交付 GDS",
                  "提交原件、单位、顶层、层表、极性、端口和工艺叠层。", "upload")
    for doc in ctx["layouts"]:
        rev = session.get(m.DesignDeliveryRevision, doc["revision_id"])
        labels = " ".join([doc["filename"], doc["external_revision"] or "", doc["topcell"]])
        trial = "SQ01_SCALE_TRIAL" in doc["topcell"] or "trial-only" in labels.lower() or demo_label(labels)
        details = []
        if trial:
            details.append("已识别试验或演示件")
        if rev.status != "verified" or rev.reviewed_by in (None, SYSTEM_USER):
            details.append("正式签认待查")
        if not rev.layer_table:
            details.append("缺层表")
        if not rev.port_list:
            details.append("缺端口表")
        bound = sorted(b["object_id"] for b in ctx["bindings"] if not b["stale"]
                       and b.get("file_id") == doc["file_id"] and b.get("revision_id") == rev.id)
        if not {"OBJ-Q1", "OBJ-R1"}.issubset(bound):
            details.append("Q1 或 R1 定位不全")
        yield row(doc["file_id"], doc["filename"], "blocked" if trial else "review" if details else "recorded",
                  " · ".join(details) if details else "可查层表、端口与对象定位",
                  "核对实物端口、层极性、叠层与样品批次。另查 XY、地和未建模支路。", "delivery",
                  doc["delivery_id"], revision_id=rev.id, sha256=doc["sha256"], topcell=doc["topcell"],
                  dbu_um=doc["dbu_um"], bound_objects=bound, trial=trial, reviewer=rev.reviewed_by)
    for b in ctx["bindings"]:
        if b["stale"]:
            yield row(b["edge_id"], b["object_id"] + " 过期定位", "blocked", b["reason"],
                      "核对换版后的单元和图层，再绑定器件。", "#device/" + b["object_id"])
    yield row("stack", "工艺叠层与批次", "review", "材料、介质厚度和端接需核实",
              "将交付批次与芯片序列号、叠层、接地方式和回流路径逐一核对。", "#device/OBJ-Q1/field")


def _flux(measurement):
    rows = [c for c in measurement["conditions"] if c["name"] == "flux_phi0"]
    if len(rows) == 1 and rows[0]["unit"] in ("Phi0", "phi0", "Φ0", "Φ₀"):
        value = rows[0]["value"]
        if type(value) in (float, int) and math.isfinite(value):
            return value
    return None


def _affected(conditions, run):
    issues = []
    if not conditions["temperature_k"] or conditions["temperature_k"] <= 0:
        issues.append("缺温度")
    if conditions["power_dbm"] is None or not (conditions["reference_plane"] or "").strip():
        issues.append("缺功率或参考面")
    flux = _flux(conditions)
    if flux is None:
        issues.append("缺唯一有效的归一化磁通")
    if not run:
        issues.append("缺器件仿真快照")
    elif run["stale"]:
        issues.append("仿真快照失效")
    elif flux is not None and not math.isclose(run["inputs"].get("flux_phi0", math.inf), flux,
                                               abs_tol=1e-9, rel_tol=0):
        issues.append("磁通与仿真工作点不同")
    if not any(f["status"] == "verified" for f in conditions["fits"]):
        issues.append("无核验拟合")
    return issues


def _samples(session):
    return {s.id: s for s in session.scalars(select(m.Sample).where(
        m.Sample.project_id == PROJECT, m.Sample.object_id == "OBJ-CHIP",
        m.Sample.status == "active", m.Sample.id != SEED_SAMPLE).order_by(m.Sample.id))
        if not demo_label((s.notes or "") + " " + s.serial_number)}


def _measurements(ctx, samples, records):
    yield row("samples", "芯片样品", "review" if samples else "missing",
              f"登记 {len(samples)} 个在用序列号，排除初始化样品与演示标记",
              "核对实物身份、批次及版图修订。", SAMPLE_ROUTE, serials=[s.serial_number for s in samples.values()])
    runs = {r["id"]: r for r in ctx["runs"]}
    valid = [r for r in runs.values() if not r["stale"]]
    yield row("runs", "Q1 运行与来源快照", "recorded" if valid else "blocked" if runs else "missing",
              f"{len(valid)} 条未过期快照，{len(runs) - len(valid)} 条失效",
              "选齐两结电流、总电容和外磁通，核对样品后计算并保存。", "#device/OBJ-Q1",
              run_ids=[r["id"] for r in valid])
    spectra = [s for s in records if s["kind"] == "spectroscopy"]
    if not spectra:
        yield row("spectra", "独立 Q1 频谱", "missing", "尚无摘要可验证的 Q1 频谱原件",
                  "在选定样品和仿真后导入原始频谱，记录工作点。", SAMPLE_ROUTE)
    for rec in spectra:
        run = runs.get(rec["simulation_run_id"])
        issues = _affected(rec, run)
        if rec["drawing_revision_id"] not in {d["revision_id"] for d in ctx["drawings"] if d["status"] == "verified"}:
            issues.append("未关联有效核验图纸")
        yield row(rec["id"], rec["sample_serial"] + " · " + rec["filename"], "review" if issues else "recorded",
                  " · ".join(issues) if issues else "频谱、工况、拟合与图纸引用可查",
                  "核对原件、拟合值、温度、功率和参考面。用频谱对照复算偏差。", "measurement", rec["id"],
                  raw_sha256=rec["sha256"], temperature_k=rec["temperature_k"], power_dbm=rec["power_dbm"],
                  reference_plane=rec["reference_plane"], flux_phi0=_flux(rec), measured_at=rec["measured_at"],
                  run_id=rec["simulation_run_id"], fit_ids=[f["id"] for f in rec["fits"]],
                  drawing_revision_id=rec["drawing_revision_id"])


def _rabi(records):
    traces = [s for s in records if s["kind"] == "rabi"]
    yield row("rabi", "SQ-01 扫脉宽批次 A", "review" if traces else "missing",
              f"{len(traces)} 条登记为 Rabi 的测次，须核对扫描计数和批次",
              "在工作台导入 A，核对拟合、π 脉宽与硬件采样步长。公开 Q3 只供复算。", "#rabi",
              measurement_ids=[t["id"] for t in traces])
    yield row("check", "独立验证批次 B", "review" if len(traces) >= 2 else "missing",
              "计数、时钟、波形与采集顺序须查原件",
              "同一样品先冻结 A 与判据，再用不同测次的 I、X、XX 数据独立复验。", "#rabi")


def _archive(session, store, records):
    from . import readiness_archive
    items = readiness_archive.inventory(session, store)["items"]
    live = {s["id"] for s in records if s["kind"] == "rabi"}
    stages = set()
    for item in items:
        key = item["id"]
        if item.get("error"):
            yield row("case-" + key, "归档卡片异常", "blocked", item["error"],
                      "核对归档卡片与源测次。", "#rabi", measurement_id=key)
            continue
        active = key in live and (item["stage"] == "A" or item["parent_id"] in live)
        if active:
            stages.add(item["stage"])
        yield row("case-" + key, f'{item["sample_serial"]} · {item["stage"]} · {item["run_id"]}',
                  "recorded" if active else "blocked",
                  "可查归档卡与计数，复算包内容请在 Rabi 工作台恢复复核。" if active else "样品或原始计数失效",
                  "复算冻结证据，核对仪器文件、工况、判据及采集时间。", "#rabi",
                  measurement_id=key, parent_id=item["parent_id"], recipe=item["recipe"],
                  files=item["files"], warnings=item["warnings"], sha256=item["zip_sha256"])
    if "A" not in stages:
        yield row("raw", "原始记录与读出标定", "missing", "尚无有效 A 批归档卡及计数",
                  "录入读出标定、分类器、冻结波形与 A 计数。转换后须附原始采集及转换记录。", "#rabi")
    if "B" not in stages:
        yield row("replay", "冻结波形与 A+B 复算包", "missing", "缺少关联冻结 A 的独立 B 归档",
                  "从归档恢复 A，核对冻结证据并提交独立 B，第三方复算核验计数与置信区间。", "#rabi")


def _holdout(session, store, ctx, records):
    # A calibration must be associated with a specific fit. A generic approved
    # record is not evidence of a separate measurement at the same conditions.
    from . import device_compare, readiness_holdout as checks

    spectra = {s["id"]: s for s in records if s["kind"] == "spectroscopy"}
    fits = list(session.scalars(select(m.FitResult).where(
        m.FitResult.measurement_id.in_(spectra), m.FitResult.status == "verified"
    ).order_by(m.FitResult.id))) if spectra else []
    accepted = {}
    for fit in fits:
        issues = []
        device_compare._fit_values(fit, issues)
        if not issues and (not fit.artifact_sha or device_chain._verified_file(store, fit.artifact_sha)):
            accepted[fit.id] = fit
    if not accepted:
        yield row("fit", "已复核的 Q1 频率拟合", "missing", "无可核对 f₀₁ 及单位的已核验拟合",
                  "记录拟合模型、拟合值、单位和不确定度后交由复核。", "#device/OBJ-Q1/compare")
    approved = list(session.scalars(select(m.CalibrationRecord).join(
        m.ParameterDictionary, m.ParameterDictionary.id == m.CalibrationRecord.parameter_id
    ).where(m.ParameterDictionary.project_id == PROJECT, m.CalibrationRecord.target_object_id == "OBJ-Q1",
            m.CalibrationRecord.status == "approved", m.CalibrationRecord.fit_id.in_(accepted),
            m.CalibrationRecord.approved_by != SYSTEM_USER).order_by(m.CalibrationRecord.id))) if accepted else []
    observations = {fid: checks.fit_data(session, store, spectra[fit.measurement_id], fit,
                                          _flux(spectra[fit.measurement_id]))
                    for fid, fit in accepted.items()}
    if not approved:
        yield row("holdout", "独立留出测次", "missing", "缺少关联 Q1 频率拟合的已签认标定",
                  "先核对标定所用原件，冻结适用样品、工作点、容差和不确定度。", "#device/OBJ-Q1/compare",
                  fits=list(observations.values()))
        return
    runs = {r["id"]: r for r in ctx["runs"]}
    used = {x.fit_id for x in approved}
    used_shas = {spectra[accepted[i].measurement_id]["sha256"] for i in used}
    used_shas.update(accepted[i].artifact_sha for i in used if accepted[i].artifact_sha)
    for record in approved:
        reference = accepted[record.fit_id]
        source = spectra[reference.measurement_id]
        frozen = checks.freeze(record, reference, observations[record.fit_id])
        candidates = []
        for fid, fit in accepted.items():
            other = spectra[fit.measurement_id]
            if (fid in used or other["sample_id"] != source["sample_id"]
                    or other["sha256"] in used_shas or fit.artifact_sha in used_shas):
                continue
            run = runs.get(other["simulation_run_id"])
            problems = _affected(other, run)
            if _flux(source) is None or _flux(other) != _flux(source):
                problems.append("标定与验证磁通未对齐")
            for key, title in (("temperature_k", "温度"), ("power_dbm", "功率"), ("reference_plane", "参考面")):
                if source[key] != other[key]:
                    problems.append(title + "未对齐")
            inputs = []
            if run:
                inputs = [v for p in ctx["parameters"] for v in p["values"] if v["id"] in run["value_ids"]]
                if any(v.get("sha256") in (other["sha256"], fit.artifact_sha) and v.get("sha256") for v in inputs):
                    problems.append("验证原件用作仿真输入")
                if any(v.get("sample_id") and v["sample_id"] != source["sample_id"] for v in inputs):
                    problems.append("仿真输入样品不同")
            candidates.append(checks.evaluate(session, store, record, frozen, observations[fid], run, inputs, problems))
        eligible = sum(c["evaluation"] == "within_bound" for c in candidates)
        outside = sum(c["evaluation"] == "outside_bound" for c in candidates)
        yield row(record.id, "标定复验 · " + source["sample_serial"],
                  "missing" if not candidates else "review" if eligible and not outside else "blocked",
                  f"同样品候选拟合 {len(candidates)} 条，界内 {eligible} 条，超界 {outside} 条，"
                  f"未比较 {len(candidates)-eligible-outside} 条。冻结缺项 {len(frozen['issues'])} 处。",
                  "展开依据核对批准条件、时序、仿真输入和误差上界。仅作预检，不签认或改写参数。",
                  "#device/OBJ-Q1/compare", calibration_id=record.id, reference_fit=reference.id,
                  calibration_measurement=source["id"], calibration_conditions=record.condition,
                  freeze=frozen, candidates=candidates)


def _interfaces(session):
    ports = {rev.id: (p, rev) for p, rev in session.execute(select(m.Port, m.PortRevision)
        .join(m.Object, m.Object.id == m.Port.object_id)
        .join(m.PortRevision, m.PortRevision.id == m.Port.current_revision_id)
        .where(m.Object.project_id == PROJECT, m.Object.lifecycle_status != "deprecated",
               m.Port.status == "active", m.PortRevision.status == "current", m.PortRevision.port_id == m.Port.id)
        .order_by(m.Port.id))}
    edges = []
    for entity in (m.Connection, m.InternalTransfer):
        if ports:
            edges.extend(session.scalars(select(entity).where(
                entity.from_port_revision_id.in_(ports), entity.to_port_revision_id.in_(ports),
                entity.status == "verified").order_by(entity.id)))
    for signal, start, end, label in (
        ("XY", "OBJ-WAVE", "OBJ-CHIP", "XY 驱动"), ("Z", "OBJ-WAVE", "OBJ-CHIP", "Z 偏置"),
        ("READ", "OBJ-WAVE", "OBJ-CHIP", "读取输入"), ("READ", "OBJ-CHIP", "OBJ-ACQ", "读出采集"),
    ):
        ids = {rid for rid, (p, _) in ports.items() if signal in
               p.name.upper().replace(".", "_").replace("-", "_").split("_")}
        seen = {i for i in ids if ports[i][0].object_id == start and ports[i][1].direction == "output"}
        targets = {i for i in ids if ports[i][0].object_id == end and ports[i][1].direction == "input"}
        graph = defaultdict(list)
        hops = []
        for edge in edges:
            a, b = edge.from_port_revision_id, edge.to_port_revision_id
            if a not in ids or b not in ids:
                continue
            p1, v1 = ports[a]
            p2, v2 = ports[b]
            internal = isinstance(edge, m.InternalTransfer)
            directions = ("input", "output") if internal else ("output", "input")
            ok = ((v1.direction, v2.direction) == directions and (p1.object_id == p2.object_id) == internal
                  and v1.unit == v2.unit and v1.quantity == v2.quantity
                  and v1.reference_plane and v2.reference_plane)
            if ok:
                graph[a].append(b)
            hops.append({"id": edge.id, "from": p1.name, "to": p2.name, "revisions": [a, b],
                         "reference_planes": [v1.reference_plane, v2.reference_plane],
                         "units": [v1.unit, v2.unit], "structural_match": bool(ok), "reviewer": edge.verified_by,
                         "model": getattr(edge, "model_kind", None), "value": getattr(edge, "value", None),
                         "uncertainty": getattr(edge, "uncertainty", None)})
        queue = list(seen)
        while queue:
            for other in graph[queue.pop()]:
                if other not in seen:
                    seen.add(other)
                    queue.append(other)
        reached = bool(targets & seen)
        detail = ("有连通路径，待核对实物" if reached else "未匹配起点或终点" if not seen or not targets else
                  "缺少已核验连接或内部传递")
        yield row(signal + "-" + start, label, "review" if reached else "missing" if not seen or not targets else "blocked",
                  detail + f" · {start} → {end}", "按约定端口名检查方向、单位、参考面及传递，另查损耗、带宽与接线。",
                  "interfaces", signal=signal, reachable=reached, verified_signal_edges=hops,
                  endpoints_without_next_hop=sorted(ports[v][0].name for v in seen-targets if not graph[v]))


def report(session, store, project_id):
    ctx = device_chain.overview(session, store, project_id)
    samples = _samples(session)
    records = [s for s in ctx["measurements"] if s["object_id"] == "OBJ-Q1"
               and s["sample_id"] in samples and s["sha256"] != DUMMY_SHA]
    groups = [
        group("T04", "图纸与试验配方", _drawings(session, ctx)),
        group("T05", "参数定义、设计指标与输入", _parameters(session, ctx)),
        group("T06", "芯片交付与工艺", _layout(session, ctx)),
        group("T07", "样品、测次与工作点", _measurements(ctx, samples, records)),
        group("T08", "单比特翻转与回转", _rabi(records)),
        group("T12", "端口与内部传递", _interfaces(session)),
        group("T26", "标定与独立复验", _holdout(session, store, ctx, records)),
        group("T28", "采集原件与复算包", _archive(session, store, records)),
    ]
    counts = Counter(r["state"] for g in groups for r in g["rows"])
    data = jsonable_encoder({
        "schema": "sq01-readiness-v1", "project_id": project_id, "generated_at": datetime.now(timezone.utc),
        "scope": "当前资料清单，只核对记录和引用，不能鉴定实物或代替工程签核。",
        "counts": dict(counts), "groups": groups, "warnings": ctx["warnings"],
        "inventory": {"matched_drawings": sum(d["sha256"] == drawing_sheets.DIGESTS.get(d["number"])
                                              for d in ctx["drawings"]),
                      "mapped_pages": len(ctx["sheets"]), "samples": len(samples),
                      "q1_measurements": len(records), "current_runs": sum(not r["stale"] for r in ctx["runs"])},
    })
    return {**data, "sha256": device_solver.digest(data)}
