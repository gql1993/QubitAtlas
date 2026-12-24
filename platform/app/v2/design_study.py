"""Typed read-only SQ-01 design requests and versioned, replayable reports."""

from __future__ import annotations

from typing import Literal

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from . import design_analysis as physics, device_chain as chain, device_solver as solver


KEYS, LIMITS = physics.KEYS, physics.LIMITS
NumberPair = tuple[StrictFloat, StrictFloat]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Axis(_Data):
    start: StrictFloat
    stop: StrictFloat
    points: StrictInt = Field(ge=3, le=301)


class Targets(_Data):
    f01_ghz: NumberPair
    anharmonicity_mhz: NumberPair | None
    min_ej_over_ec: StrictFloat = Field(ge=0, le=1e9)

    @model_validator(mode="after")
    def check(self):
        if not 0 < self.f01_ghz[0] < self.f01_ghz[1] <= 1e9:
            raise ValueError("频率目标须为递增正区间，单位 GHz")
        a = self.anharmonicity_mhz
        if a and not -1e9 <= a[0] < a[1] <= 1e9:
            raise ValueError("非谐性须为带符号的递增区间，单位 MHz")
        return self


def _all(values):
    if set(values or {}) != set(KEYS):
        raise ValueError("请提供且仅提供两个结电流、总电容和磁通比")


class Design(_Data):
    source: Literal["project", "custom"]
    requirement_revision_id: str | None = Field(None, max_length=80)
    bounds: dict[str, NumberPair] = Field(max_length=4)
    targets: Targets
    tolerances: dict[str, StrictFloat] = Field(max_length=4)

    @model_validator(mode="after")
    def check(self):
        _all(self.bounds)
        _all(self.tolerances)
        for k, (start, stop) in self.bounds.items():
            lo, hi = LIMITS[k]
            if not lo <= start <= stop <= hi:
                raise ValueError(f"{k} 搜索上下限须在 [{lo}, {hi}] 内，固定时上下限相同")
            if not 0 < self.tolerances[k] <= hi-lo:
                raise ValueError(f"{k} 扰动应为正数且不超过变量范围")
        if self.source == "custom" and self.requirement_revision_id:
            raise ValueError("自定义条件不能标记为项目指标修订")
        return self


class Study(_Data):
    project_id: Literal["PRJ-SQ01"]
    mode: Literal["example", "manual", "records"]
    field_reference_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    inputs: dict[str, StrictFloat] | None = Field(None, max_length=4)
    value_ids: dict[str, str] | None = Field(None, max_length=4)
    scans: dict[str, Axis] = Field(max_length=4)
    design: Design | None = None

    @model_validator(mode="after")
    def check(self):
        if self.field_reference_sha256 and self.mode != "manual":
            raise ValueError("场提取报告仅可用作手填设计假设的复核依据")
        if self.mode == "manual":
            _all(self.inputs)
            if any(not LIMITS[k][0] <= x <= LIMITS[k][1] for k, x in self.inputs.items()):
                raise ValueError("基线输入超出模型允许范围")
        if self.mode == "records":
            _all(self.value_ids)
            if any(not 0 < len(v) <= 80 for v in self.value_ids.values()):
                raise ValueError("参数记录编号无效")
        if (self.mode != "records" and self.value_ids) or (self.mode != "manual" and self.inputs):
            raise ValueError("示例、手填假设和记录三种来源不能混用")
        _all(self.scans)
        for k, axis in self.scans.items():
            lo, hi = LIMITS[k]
            if not lo <= axis.start < axis.stop <= hi:
                raise ValueError(f"{k} 扫描起止值须递增，并且在 [{lo}, {hi}] 内")
        return self


def _requirement(ctx):
    req = next((r for o in ctx["objects"] if o["id"] == "OBJ-Q1"
                for r in o["requirements"] if r["id"] == "REQ-SQ01-F01"), None)
    if not req or req["status"] != "current" or req["unit"] != "GHz" or not isinstance(req["condition"], dict):
        return None
    flux = req["condition"].get("flux_phi0")
    if (type(flux) not in (int, float) or not -1 <= flux <= 1 or req["min"] is None
            or req["max"] is None or not 0 < req["min"] < req["max"] <= 1e9):
        return None
    return req


def defaults(ctx):
    req = _requirement(ctx)
    phi = req["condition"]["flux_phi0"] if req else None
    bounds = [[12., 55.], [8., 40.], [50., 115.], [phi, phi] if req else [0., .5]]
    axes = [(5., 55., 81), (5., 55., 81), (40., 130., 91), (-.5, .5, 161)]
    return {
        "inputs": physics.EXAMPLE, "requirement": req,
        "scans": {k: dict(start=a, stop=b, points=n) for k, (a, b, n) in zip(KEYS, axes)},
        "design": {
            "source": "project" if req else "custom",
            "requirement_revision_id": req["revision_id"] if req else None,
            "bounds": dict(zip(KEYS, bounds)), "tolerances": physics.DEFAULT_STEPS,
            "targets": {"f01_ghz": [req["min"], req["max"]] if req else [4., 6.],
                        "anharmonicity_mhz": [-350., -180.], "min_ej_over_ec": 20.},
        },
    }


def _validate_project(design, req):
    if design and design["source"] == "project":
        if not req or design["requirement_revision_id"] != req["revision_id"]:
            raise ValueError("单比特频率指标已变化或条件不完整，请刷新或改用自定义目标")
        if (design["targets"]["f01_ghz"] != [req["min"], req["max"]]
                or design["bounds"]["flux_phi0"] != [req["condition"]["flux_phi0"]]*2):
            raise ValueError("项目模式的频率目标与工作磁通须匹配当前修订。如需改变，请改用自定义目标。")


def run(session, store, study):
    ctx = chain.context(session, store, study.project_id)
    if not any(obj["id"] == "OBJ-Q1" for obj in ctx["objects"]):
        raise ValueError("当前项目缺少 Q1 器件")
    req = _requirement(ctx)
    settings = study.model_dump(mode="json")
    design = settings["design"]
    _validate_project(design, req)
    selected = []
    if study.mode == "records":
        selected = chain._selected(ctx, study.value_ids)
        inputs = {v["key"]: v["value"] for v in selected}
    else:
        inputs = physics.EXAMPLE if study.mode == "example" else study.inputs
    steps = design["tolerances"] if design else physics.DEFAULT_STEPS
    for k, x in inputs.items():
        if (x+steps[k] == x or x-steps[k] == x or steps[k] < 1e-12
                or (x+steps[k] > LIMITS[k][1] and x-steps[k] < LIMITS[k][0])):
            raise ValueError(f"{k} 扰动在当前工作点不可用，请调整半宽")
    analysis = physics.calculate(inputs, settings["scans"], design)
    warnings = []
    if study.mode == "example":
        warnings.append("示例参数用于软件验证，未使用真机测次。")
    elif study.mode == "manual":
        warnings.append("手填参数为设计假设，不会写入工程参数库。")
        if study.field_reference_sha256:
            warnings.append("场提取摘要由调用者提供，请与原报告的摘要及四项输入一同核对。")
    else:
        if any(p["source_kind"] == "assumption" for p in selected):
            warnings.append("所选参数包含手填假设。")
        if any(p["status"] != "confirmed" or p["dictionary_status"] != "confirmed" for p in selected):
            warnings.append("所选参数或字典仍有记录待复核。")
    if req and abs(inputs["flux_phi0"] - req["condition"]["flux_phi0"]) > 1e-12:
        warnings.append(f"基线与项目指标工作点 {req['condition']['flux_phi0']} Φ₀ 不同，不能直接按该指标判定。")
    if analysis["baseline"]["ej_over_ec"] < 20:
        warnings.append("基线 EJ,eff/EC < 20，请复核电荷色散及弱非谐近似。")
    if any(r["scheme"] != "central" for r in analysis["sensitivity"]):
        warnings.append("部分扰动越出模型范围，相应灵敏度仅使用有效一侧。")
    warnings.append("模型未计算温度、工艺分布、退相干或读出。所有结果仅供设计分析。")
    report = jsonable_encoder({
        "schema": physics.VERSION, "project_id": study.project_id, "mode": study.mode,
        "inputs": inputs, "units": {k: solver.UNITS[k] for k in KEYS},
        "parameters": selected, "objects": [{"id": o["id"], "revision_id": o["revision_id"]}
                                            for o in ctx["objects"] if o["id"] != "OBJ-R1"],
        "scan_settings": settings["scans"], "requirement": req, "design": design,
        "warnings": warnings, **analysis,
    })
    if study.field_reference_sha256:
        report["field_reference_sha256"] = study.field_reference_sha256
    return {**report, "sha256": solver.digest(report)}
