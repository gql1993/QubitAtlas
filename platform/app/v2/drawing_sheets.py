"""Curated page references, pinned to the original files supplied for review."""

from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from . import models as m


DIGESTS = {
    "SQ01-JJ-CRYO-BLOCK": "728af44c5d0e9b0fde88a7583ece5f1994380c2fc2ae8d0beb227b8bb1482b9a",
    "SQ01-JJ-CRYO-SCH": "d0b8e10983dae3ee887a57826d8b770f9946851c044a6e914421c9d42e4cebd4",
    "SQ01-JJ-ROOM-BLOCK": "be0ca18d74479fe2f94928950e3364eb6d9566b15f4ce95808fb39bea69f238b",
    "SQ01-JJ-ROOM-SCH": "a0fe043ff2ba359f6b768a5754bf4bb0c0c26c26edd5501e71196e49adcda335",
    "SQ01-MEAS-PDF": "d1818b4196734b103b45bf4283cb6efce94f7930ffb585a244346720576f52b0",
    "SQ01-MEAS-SCHEMATIC": "befc1f82f3205bafa5afa3450bc69f5e116142ae80b89569da507008326824bc",
    "SQ01-MEAS-VSDX": "6149e9fd15d8b15c241e54285e84cc22fd8923a43029cb2283333a3eebdda526",
    "SQ01-RABI-TIMING": "b4707c3dbcd9ee19cc701755c46ba9a6a3a39f549eb6151f71eb52608af1a0c6",
    "SQ01-RB-BLOCK": "84341a1af0cbcdf8f4ea5da903036b0d339260837eb38c417ea6143121753987",
    "SQ01-RES-FQ-BLOCK": "c5dcf27010c589fa8f793a3ffd2d3eadb8457c029c5d3577260d91dbd9d30d31",
    "SQ01-RES-FQ-SCH": "108aeebbd18c058f5c53b41fdd1c2ff4e8249456aacb5a34c3bee61d487ae18a",
    "SQ01-T1-TIMING": "00398dc80843ca5a28a5109adae8898cad042aa7f892981cac7a8a86cf0568d2",
    "SQ01-T2ECHO-BLOCK": "6f15d5ab140d0d0cc7ba42e3d58de8a668c843b664c3c2aa55a4cd515f5baf02",
    "SQ01-T2STAR-TIMING": "1a49b5eeaa3a832aead8e8db0c42939f37a1fd6f73524279acb845fd14a335e8"
}


# All object roles are proposed cross-references. They do not change a drawing's
# owner, issue a recipe, or assert a particular physical sample was measured.
_JUNCTIONS = {
    "JJA": "候选被测结 A", "JJB": "候选被测结 B", "SQUID": "双结组件",
}
_READOUT = {
    "R1": "读出谐振腔", "WAVE": "激励与时序", "ACQ": "采集与分析",
    "CRYO-IN": "低温输入", "CRYO-OUT": "低温输出", "CRYO": "低温环境",
    "CHIP": "器件载体", "CONTROL": "测控系统",
}
_QUBIT = {"Q1": "被测比特", **_READOUT, "PACKAGE": "芯片封装"}
_INSTRUMENTS = ("稀释制冷机", "任意波形发生器", "ADC 采集卡", "DSP")
_TIMING = ("CLK", "XY", "Z", "READ IN", "READ OUT")
_DXF_NOTE = "DXF 绘图单位标为 m，时间以 TIME (ns) 标注为准，不按图形长度折算。"
_DWG_NOTE = (
    "DWG 标题栏写有“约瑟夫森结室温电学测量框图”和 AB1.000.000.0001，"
    "与文件名、正文及本页不符。按测量主题并列，待核对底图。"
)
_DUPLICATE = "第 10、11 页的标题栏图号相同。请用文件摘要、页码和标题区分。"


def _sheet(page, title, summary, roles, *, signals=(), equipment=(), related=(), notes=()):
    return {
        "page": page,
        "code": f"GJ2.455.{page:03d}FL" if page < 10 else "AB1.000.000.0001",
        "title": title, "summary": summary, "roles": roles,
        "signals": signals, "equipment": equipment, "related": related, "notes": notes,
    }


SHEETS = (
    _sheet(
        1, "约瑟夫森结低温电学测试",
        "对比升、降电流时的 I–V 轨迹，检查临界电流、能隙电压和迟滞。图中另有 RCSJ 等效电路。",
        {**_JUNCTIONS, "CRYO": "低温环境", "PACKAGE": "封装盒"},
        signals=("偏置电流 I", "结电压 V", "Ic", "Vgap"),
        equipment=("稀释制冷机", "直流电流源", "nV 级电压表"),
        related=("JJ-CRYO-BLOCK", "JJ-CRYO-SCH"),
        notes=("图示环境 10–20 mK。图中未指定样品或结编号，需核实实际被测结。",),
    ),
    _sheet(
        2, "约瑟夫森结室温电学测试",
        "按四探针接法测量室温电阻。图中给出了用能隙和电阻估算临界电流的关系。",
        {**_JUNCTIONS, "PACKAGE": "封装盒"},
        signals=("I+", "I−", "V+", "V−", "R = V/I"),
        equipment=("探针测试平台", "直流电流源", "nV 级电压表"),
        related=("JJ-ROOM-BLOCK", "JJ-ROOM-SCH"),
        notes=("图中 J1、J2 为并联支路，需确认测得的是单结还是等效电阻。不能据此反推每个结的实测值。",),
    ),
    _sheet(
        3, "谐振腔共振频率与品质因子",
        "从读取线输入扫频微波，在输出端记录 S₂₁。图示以共振频率和带宽之比估算 Q。",
        _READOUT, signals=("Read-in", "Read-out", "S₂₁", "fᵣ", "Δf"),
        equipment=("任意波形发生器", "矢量网络分析仪或 ADC", "计算机"),
        related=("RES-FQ-BLOCK", "RES-FQ-SCH"),
        notes=("图示读取范围 4.2–7.8 GHz。带宽估计未区分内损耗与外耦合。",),
    ),
    _sheet(
        4, "Rabi 振荡测试",
        "改变 XY 驱动时长 t，随后读出、积分并判态。图示每个时长重复 1,000–10,000 次。"
        "右下曲线和 Bloch 球是示意图。",
        _QUBIT, signals=_TIMING, equipment=_INSTRUMENTS,
        related=("RABI-TIMING", "MEAS-SCHEMATIC"),
        notes=(
            "图示驱动 3.2–5.8 GHz、0–100 ns，读出 4.2–7.8 GHz、2 μs。"
            "驱动载频与拟合得到的 Rabi 频率是两个量。",
            "DXF 轴标 0、50、2050 ns。50 ns 不能直接用作 π 脉宽。图中允许高斯或方波，"
            "方波半周期估算仅在相应假设下成立。",
            "同名 DWG 检出的图号为 GJ2.455.004FL，仅与本页交叉参照。30 (5) ns 和 2000 (5) ns 的括号含义待核。",
            _DXF_NOTE,
        ),
    ),
    _sheet(
        5, "Ramsey 测量",
        "在两次 π/2 脉冲之间施加 Z 偏置信号，改变相位或作用时长，观察干涉条纹。",
        _QUBIT, signals=_TIMING, equipment=_INSTRUMENTS,
        notes=("图示时间轴为 0、50、100、2100 ns。未发现单独的 Ramsey 时序 DXF，勿套用 T2* 图。",),
    ),
    _sheet(
        6, "弛豫时间 T1 测量",
        "改变制备激发态与读出之间的延时 τ，依据激发态布居的衰减拟合 T1。",
        _QUBIT, signals=_TIMING, equipment=_INSTRUMENTS, related=("T1-TIMING",),
        notes=(
            "原图流程第 2 步和信号参数写 π 脉冲，右侧时序标为 π/2。实发序列须先核对，图例 100 μs 仅供说明。",
            _DXF_NOTE,
        ),
    ),
    _sheet(
        7, "退相干时间 T2* 测量",
        "在两次 π/2 脉冲之间改变自由演化时间 τ，分析振荡及其衰减包络。",
        _QUBIT, signals=_TIMING, equipment=_INSTRUMENTS, related=("T2STAR-TIMING",),
        notes=("DXF 轴标与 T1 图相同，但脉冲序列不同。图例 60 μs 仅供说明。", _DXF_NOTE),
    ),
    _sheet(
        8, "退相干时间 T2echo 测量",
        "序列为 π/2、τ/2、π、τ/2、π/2，改变总延时后读取回波衰减。",
        _QUBIT, signals=_TIMING, equipment=_INSTRUMENTS, related=("T2ECHO-BLOCK",),
        notes=(_DWG_NOTE, "图例 120 μs 仅供说明。"),
    ),
    _sheet(
        9, "标准随机基准测试",
        "随机选取 Clifford 序列并追加逆操作。改变序列长度 m，拟合平均存活概率。",
        _QUBIT, signals=("XY", "Z", "Read-in", "Read-out", "序列长度 m"),
        equipment=_INSTRUMENTS, related=("RB-BLOCK",),
        notes=(_DWG_NOTE, "需保留随机序列、逆门和独立统计。Rabi 布居翻转不能替代随机基准测量。"),
    ),
    _sheet(
        10, "约瑟夫森结非谐性原理",
        "对比线性 LC 与约瑟夫森结电路的等效势能和能级间距，用于核对非谐性模型假设。",
        {"JJA": "非线性元件", "JJB": "非线性元件", "SQUID": "等效结", "Q1": "非谐能谱"},
        signals=("磁通 Φ", "电荷 Q", "结相位 φ"), notes=(_DUPLICATE,),
    ),
    _sheet(
        11, "谐振腔色散耦合与读取原理",
        "从耦合模型、等效电路追溯到不同量子态下的 S₂₁ 响应。功率、频率与判别阈值须另行标定。",
        {"Q1": "量子态", "SQUID": "双结支路", "R1": "色散读取", "ACQ": "透射测量",
         "JJA": "J1/J2 候选映射", "JJB": "J1/J2 候选映射"},
        signals=("耦合 g", "失谐 Δ", "S₂₁"), notes=(_DUPLICATE,),
    ),
)


def drawing_sheets(session: Session, store: ArtifactStore, project_id: str) -> dict:
    """Resolve the page index against active original revisions, never by title alone."""
    result = {"project_id": project_id, "book": None, "sheets": [], "companions": [], "warnings": []}
    if project_id != "PRJ-SQ01":
        return result
    matched = {}
    revisions = session.execute(
        select(m.Drawing, m.DrawingRevision)
        .join(m.DrawingRevision, m.Drawing.id == m.DrawingRevision.drawing_id)
        .where(m.Drawing.project_id == project_id, m.Drawing.number.in_(DIGESTS))
    )
    for drawing, revision in revisions:
        if revision.id != (drawing.current_revision_id or drawing.candidate_revision_id):
            continue
        if revision.status not in {"candidate", "verified"} or drawing.status == "withdrawn":
            continue
        expected = DIGESTS[drawing.number]
        if revision.artifact_sha != expected:
            result["warnings"].append(f"{drawing.number} 修订已变化，页码关联待复核。")
            continue
        path = store.path_for(expected)
        try:
            valid = path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected
        except OSError:
            valid = False
        if not valid:
            result["warnings"].append(f"{drawing.number} 原件缺失或摘要不符，已停用关联。")
            continue
        matched[drawing.number] = {
            "drawing_id": drawing.id, "revision_id": revision.id, "number": drawing.number,
            "title": drawing.title, "filename": revision.filename, "status": revision.status,
            "sha256": expected,
        }

    if "SQ01-MEAS-PDF" not in matched:
        return result
    result["book"] = matched["SQ01-MEAS-PDF"]
    if "SQ01-MEAS-VSDX" in matched:
        result["companions"].append(matched["SQ01-MEAS-VSDX"])

    objects = dict(session.execute(
        select(m.Object.id, m.Object.name).where(m.Object.project_id == project_id)
    ).all())
    recipes = session.execute(
        select(m.TestRecipe.id, m.TestRecipeRevision.drawing_revision_id)
        .join(m.TestRecipeRevision, m.TestRecipeRevision.recipe_id == m.TestRecipe.id)
        .where(
            m.TestRecipe.project_id == project_id, m.TestRecipe.status == "active",
            m.TestRecipeRevision.status.in_(("candidate", "current")),
        )
    ).all()
    for entry in SHEETS:
        sheet = entry.copy()
        roles = sheet.pop("roles")
        sheet["objects"] = [
            {"id": "OBJ-" + key, "name": objects["OBJ-" + key], "role": role}
            for key, role in roles.items() if "OBJ-" + key in objects
        ]
        sheet["related"] = [
            matched["SQ01-" + key] for key in entry["related"] if "SQ01-" + key in matched
        ]
        ids = {item["revision_id"] for item in sheet["related"]}
        sheet["recipe_ids"] = sorted({rid for rid, did in recipes if did in ids})
        result["sheets"].append(sheet)
    return result
