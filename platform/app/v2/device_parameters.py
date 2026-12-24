"""SQ-01 condition-specific inputs. Review of a value is never device calibration."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from functools import cached_property
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

from sqlalchemy import select, update

from . import models as m
from .measurement_import import demo_measurement
from .preview import pdf_page_count


class _Input(NamedTuple):
    object_id: str
    parameter_id: str
    symbol: str
    label: str
    dimension: str
    unit: str
    minimum: float
    maximum: float | None


# Unit exponents are relative to the dimension's SI unit, or one flux quantum.
_UNITS = {
    "current": {"nA": -9, "µA": -6, "pA": -12, "A": 0},
    "capacitance": {"fF": -15, "pF": -12, "F": 0},
    "flux_ratio": {"Φ0": 0, "mΦ0": -3},
    "frequency": {"GHz": 9, "MHz": 6, "kHz": 3, "Hz": 0},
}
_ALIASES = {"uA": "µA", "μA": "µA", "Φ₀": "Φ0", "Phi0": "Φ0", "phi0": "Φ0", "mΦ₀": "mΦ0"}
_INPUTS = {
    "ic1_na": _Input("OBJ-JJA", "PAR-SQ01-IC1", "Ic1", "JJ-A 临界电流", "current", "nA", 0.01, 500),
    "ic2_na": _Input("OBJ-JJB", "PAR-SQ01-IC2", "Ic2", "JJ-B 临界电流", "current", "nA", 0.01, 500),
    "capacitance_ff": _Input("OBJ-Q1", "PAR-SQ01-CSUM", "CΣ", "Q1 总岛电容", "capacitance", "fF", 1, 1000),
    "flux_phi0": _Input("OBJ-SQUID", "PAR-SQ01-FLUX", "Φ/Φ0", "外磁通比", "flux_ratio", "Φ0", -1, 1),
    "fr_ghz": _Input("OBJ-R1", "PAR-SQ01-FR", "f_r", "读出谐振腔频率", "frequency", "GHz", 0, 10_000),
    "g_mhz": _Input("OBJ-Q1", "PAR-SQ01-G", "g", "Q1–R1 耦合强度", "frequency", "MHz", 0, 1_000_000),
}


def definitions() -> list[dict]:
    return [
        {"key": key, **spec._asdict(), "units": list(_UNITS[spec.dimension])}
        for key, spec in _INPUTS.items()
    ]


def _convert(spec, value, unit):
    factors = _UNITS[spec.dimension]
    normalized = _ALIASES.get(unit, unit)
    if normalized not in factors:
        raise ValueError(f"{spec.label} 单位应为 {'、'.join(factors)}")
    if type(value) not in (str, int, float):
        raise ValueError("请输入数值")
    original = str(value).strip()
    if not original or len(original) > 80 or "_" in original:
        raise ValueError("请输入有效参数值")
    try:
        raw = Decimal(original)
        number = float(raw.scaleb(factors[normalized] - factors[spec.unit]))
    except (DecimalException, OverflowError, ValueError) as exc:
        raise ValueError("参数值应为有限数值") from exc
    if not math.isfinite(number) or (number == 0 and not raw.is_zero()):
        raise ValueError("参数值超出可表示的范围")
    if spec.unit == "GHz" and number <= 0:
        raise ValueError("谐振腔频率必须为正")
    if number < spec.minimum or (spec.maximum is not None and number > spec.maximum):
        raise ValueError(f"{spec.label} 超出模型范围，请检查数值和单位")
    return original, number


def _iso(when: datetime) -> str:
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).isoformat()


def _required(text, label):
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"请填写{label}")
    return text.strip()


class _Sources:
    """Cache file checks only for this operation. Changes are detected on the next read."""

    def __init__(self, session, store, project_id):
        self.session = session
        self.store = store
        self.project_id = project_id
        self._files = {}
        self._pages = {}

    def _artifact(self, sha):
        if not sha or not self.session.get(m.Artifact, sha):
            raise ValueError("来源原件未登记")
        if sha not in self._files:
            path = self.store.path_for(sha)
            digest = hashlib.sha256()
            try:
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
            except OSError as exc:
                raise ValueError("来源原件缺失或不可读取") from exc
            if digest.hexdigest() != sha:
                raise ValueError("原件 SHA-256 校验失败")
            self._files[sha] = path
        return self._files[sha]

    @cached_property
    def _layouts(self):
        from .device_layout import bindings

        return {b["edge_id"]: b for b in bindings(self.session, self.store, self.project_id)}

    def resolve(self, spec, source_kind, source_id, page):
        if source_kind != "drawing" and page is not None:
            raise ValueError("仅 PDF 图纸允许指定页码")
        if source_kind == "assumption":
            if source_id is not None:
                raise ValueError("手填假设不能附加原件编号")
            return {"source_label": "手填假设", "source_status": "assumption", "sha256": None}
        source_id = _required(source_id, "来源编号")
        if source_kind == "field" and spec == _INPUTS["capacitance_ff"]:
            from .study_archive import source
            return source(self.session, self.store, source_id)
        if source_kind == "drawing":
            rev = self.session.get(m.DrawingRevision, source_id)
            drawing = self.session.get(m.Drawing, rev.drawing_id) if rev else None
            if not drawing or drawing.project_id != self.project_id:
                raise ValueError("图纸修订不存在或不属于本项目")
            if (drawing.status == "withdrawn" or rev.status not in {"candidate", "verified"}
                    or rev.id not in {drawing.current_revision_id, drawing.candidate_revision_id}):
                raise ValueError("图纸修订已失效或被替换")
            sha = rev.artifact_sha
            path = self._artifact(sha)
            label = f"{drawing.number} · {rev.filename}"
            if Path(rev.filename).suffix.lower() == ".pdf":
                if sha not in self._pages:
                    self._pages[sha] = pdf_page_count(path)
                if type(page) is not int or not 1 <= page <= (self._pages[sha] or 0):
                    raise ValueError("请指定原始 PDF 中的有效页码")
                label += f" · 第 {page} 页"
            elif page is not None:
                raise ValueError("仅 PDF 图纸允许指定页码")
            return {"source_label": label, "source_status": rev.status, "sha256": sha}
        if source_kind == "measurement":
            run = self.session.get(m.MeasurementRun, source_id)
            sample = self.session.get(m.Sample, run.sample_id) if run else None
            if (not sample or sample.project_id != self.project_id
                    or run.object_id != spec.object_id or run.status == "rejected"):
                raise ValueError("测次须有效且与参数属于同项目、同器件")
            if sample.status != "active" or sample.object_id != "OBJ-CHIP":
                raise ValueError("测次须来自在用的 SQ-01 芯片样品")
            if demo_measurement(run, self._artifact(run.raw_artifact_sha)):
                raise ValueError("已标记合成的测次不能作为实测来源")
            return {
                "source_label": f"{sample.serial_number} · {run.id} · {run.filename}",
                "source_status": run.status, "sha256": run.raw_artifact_sha,
                "sample_id": sample.id,
            }
        if source_kind == "layout":
            binding = self._layouts.get(source_id)
            if not binding or binding["object_id"] != spec.object_id or binding["stale"]:
                raise ValueError("版图关联已失效或与器件不匹配")
            return {
                "source_label": f"{binding['filename']} · {binding['cell']} · "
                                f"{binding['layer']}/{binding['datatype']}",
                "source_status": binding["status"], "sha256": binding["sha256"],
                "layout_revision_id": binding["revision_id"], "file_id": binding["file_id"],
                "cell": binding["cell"], "layer": binding["layer"], "datatype": binding["datatype"],
            }
        raise ValueError("不支持的参数来源")


def _object_problem(session, obj, spec, project_id):
    if not obj or obj.id != spec.object_id or obj.project_id != project_id:
        return "目标器件不存在或不属于本项目"
    rev = session.get(m.ObjectRevision, obj.current_revision_id) if obj.current_revision_id else None
    if obj.lifecycle_status == "deprecated" or not rev or rev.object_id != obj.id or rev.status != "current":
        return "器件没有可用的当前修订"
    return None


def _dictionary_problem(param, spec, project_id):
    if (param.project_id != project_id or param.dimension != spec.dimension
            or param.canonical_unit != spec.unit or param.symbol != spec.symbol
            or (param.id != spec.parameter_id and param.canonical_name != spec.label)):
        return "参数字典的项目、符号、物理量或单位不匹配"
    if param.adjudication_status in ("retired", "conflict"):
        return "参数字典已停用或存在冲突"
    return None


def _dictionaries(session, project_id):
    """Prefer the known IDs, then reuse the dictionary's unique semantic key."""
    entries = session.scalars(select(m.ParameterDictionary).where(
        m.ParameterDictionary.project_id == project_id,
    )).all()
    by_id = {p.id: p for p in entries}
    by_name = {(p.symbol, p.canonical_name): p for p in entries}
    return {
        key: by_id.get(spec.parameter_id) or by_name.get((spec.symbol, spec.label))
        for key, spec in _INPUTS.items()
    }


def _payload(sources, row, param, obj):
    meta = row.condition
    key = meta["device_key"]
    spec = _INPUTS[key]
    reasons = list(filter(None, [
        _object_problem(sources.session, obj, spec, sources.project_id),
        _dictionary_problem(param, spec, sources.project_id),
    ]))
    if obj and obj.current_revision_id != row.revision_id:
        reasons.append("器件修订已变化")
    if row.canonical_unit != spec.unit:
        reasons.append("记录单位与模型单位不匹配")
    try:
        current = sources.resolve(spec, meta["source_kind"], meta["source_id"], meta["page"])
        if meta["source_kind"] == "field" and row.canonical_value != current["field_capacitance_ff"]:
            reasons.append("电容与归档场报告不一致")
        if any(meta.get(k) != v for k, v in current.items() if k not in {"source_label", "source_status"}):
            reasons.append("原件摘要、样品或版图定位已变化")
        else:
            meta = {**meta, "source_status": current["source_status"]}
    except ValueError as exc:
        reasons.append(str(exc))
    return {
        **meta, "id": row.id, "key": key, "label": spec.label,
        "parameter_id": row.parameter_id, "object_id": row.entity_id, "revision_id": row.revision_id,
        "value": row.canonical_value, "unit": row.canonical_unit,
        "original_value": row.original_value, "original_unit": row.original_unit,
        "source_ref": row.source_ref, "created_at": _iso(row.created_at),
        "status": row.status, "dictionary_status": param.adjudication_status,
        "stale": bool(reasons), "stale_reasons": reasons,
    }


def list_parameters(session, store, project_id):
    if project_id != "PRJ-SQ01":
        return []
    sources = _Sources(session, store, project_id)
    dictionaries = _dictionaries(session, project_id)
    result = {item["key"]: {**item, "values": []} for item in definitions()}
    for key, item in result.items():
        param = dictionaries[key]
        if param:
            item["parameter_id"] = param.id
        item["dictionary_status"] = param.adjudication_status if param else None

    rows = session.execute(
        select(m.ParameterValue, m.ParameterDictionary, m.Object)
        .join(m.ParameterDictionary, m.ParameterValue.parameter_id == m.ParameterDictionary.id)
        .join(m.Object, m.ParameterValue.entity_id == m.Object.id)
        .where(m.ParameterValue.entity_type == "object", m.Object.project_id == project_id,
               m.ParameterDictionary.project_id == project_id,
               m.Object.id.in_({spec.object_id for spec in _INPUTS.values()}))
        .order_by(m.ParameterValue.created_at.desc(), m.ParameterValue.id.desc())
    )
    for row, param, obj in rows:
        key = row.condition.get("device_key") if isinstance(row.condition, dict) else None
        spec = _INPUTS.get(key)
        if spec and spec.object_id == row.entity_id:
            result[key]["values"].append(_payload(sources, row, param, obj))
    return list(result.values())


def add_value(session, store, project_id, key, value, unit, source_kind, source_ref,
              actor_id, source_id=None, page=None):
    """Record a candidate using an explicit source. Caller owns audit and commit."""
    spec = _INPUTS.get(key)
    if not spec or project_id != "PRJ-SQ01":
        raise ValueError("未知工程或器件参数")
    unit = _required(unit, "原始单位")
    original, canonical = _convert(spec, value, unit)
    source_ref = _required(source_ref, "参数出处或假设说明")
    if source_id is not None:
        source_id = _required(source_id, "来源编号")
    obj = session.get(m.Object, spec.object_id)
    problem = _object_problem(session, obj, spec, project_id)
    if problem:
        raise ValueError(problem)
    sources = _Sources(session, store, project_id)
    source = sources.resolve(spec, source_kind, source_id, page)
    if source_kind == "field" and canonical != source["field_capacitance_ff"]:
        raise ValueError("参数须与场报告电容一致")
    param = _dictionaries(session, project_id)[key]
    if not param:
        if session.get(m.ParameterDictionary, spec.parameter_id):
            raise ValueError("参数编号已被其他项目使用")
        param = m.ParameterDictionary(
            id=spec.parameter_id, project_id=project_id, symbol=spec.symbol,
            canonical_name=spec.label, dimension=spec.dimension, canonical_unit=spec.unit,
            source_ref="SQ-01 器件模型输入定义，数值与来源按记录单独复核",
            adjudication_status="pending",
        )
        session.add(param)
        session.flush()
    problem = _dictionary_problem(param, spec, project_id)
    if problem:
        raise ValueError(problem)
    row = m.ParameterValue(
        id="PV-" + uuid4().hex[:16], entity_type="object", entity_id=obj.id,
        revision_id=obj.current_revision_id, parameter_id=param.id, status="candidate",
        original_value=original, original_unit=unit, canonical_value=canonical,
        canonical_unit=spec.unit, source_ref=source_ref,
        condition={
            "device_key": key, "source_kind": source_kind, "source_id": source_id, "page": page,
            **source, "created_by": actor_id, "reviewed_by": None, "reviewed_at": None, "review_note": None,
        },
    )
    session.add(row)
    session.flush()
    return _payload(sources, row, param, obj)


def review_value(session, store, project_id, value_id, status, note, actor_id, replaces=None):
    if status not in {"confirmed", "rejected"}:
        raise ValueError("裁决仅支持 confirmed 或 rejected")
    note = _required(note, "复核说明")
    row = session.get(m.ParameterValue, value_id)
    key = row.condition.get("device_key") if row and isinstance(row.condition, dict) else None
    spec = _INPUTS.get(key)
    if (project_id != "PRJ-SQ01" or not spec or row.entity_type != "object"
            or row.entity_id != spec.object_id):
        raise ValueError("未知参数记录")
    obj = session.get(m.Object, row.entity_id)
    param = session.get(m.ParameterDictionary, row.parameter_id)
    if not obj or not param or obj.project_id != project_id or param.project_id != project_id:
        raise ValueError("参数记录不属于本项目")
    sources = _Sources(session, store, project_id)
    current = _payload(sources, row, param, obj)
    if status == "confirmed" and current["stale"]:
        raise ValueError("来源已过期，不能确认，请重新录入")
    if row.condition["source_kind"] == "field":
        from .study_archive import review
        review(session, store, row, status, actor_id, note, replaces)
    elif replaces is not None:
        raise ValueError("只有已归档的场提取参数支持替换")
    reviewed = {**row.condition, "reviewed_by": actor_id,
                "review_note": note, "reviewed_at": _iso(datetime.now(timezone.utc))}
    update_result = session.execute(update(m.ParameterValue).where(
        m.ParameterValue.id == value_id, m.ParameterValue.status == "candidate",
    ).values(status=status, condition=reviewed))
    if update_result.rowcount != 1:
        raise ValueError("记录已裁决，不允许覆盖")
    session.refresh(row)
    return _payload(sources, row, param, obj)
