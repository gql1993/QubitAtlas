"""Import one independently recorded Q1 sweep against a selected engineering run."""

from __future__ import annotations

import csv
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from . import device_chain as chain, measurement_import as measurements, models as m


MAX_BYTES = 8 * 1024 * 1024
COLUMNS = ["frequency_ghz", "amplitude"]


def parse_sweep(raw, filename):
    if not filename or Path(filename).suffix.lower() != ".csv" or len(filename) > 255:
        raise ValueError("请选择文件名不超过 255 字符的 CSV")
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("请提供非空且不超过 8 MiB 的频谱 CSV")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("频谱 CSV 须为 UTF-8 文本") from None
    keys = set()
    for line in text.splitlines():
        if line.startswith("#") and "=" in line:
            key = line[1:].split("=", 1)[0].strip().lower()
            if not key or key in keys:
                raise ValueError("元数据键为空或重复，请核对 " + key[:64])
            keys.add(key)
    try:
        rows = csv.reader((s for s in text.splitlines() if s.strip() and not s.startswith("#")), strict=True)
        if next(rows, None) != COLUMNS:
            raise ValueError("请按顺序提供 frequency_ghz,amplitude 两列")
        for row in rows:
            if len(row) != 2 or any(not cell.strip() for cell in row):
                raise ValueError("每个频点必须有频率和幅值两列")
        parsed = measurements.parse_measurement_csv(raw, filename)
    except csv.Error:
        raise ValueError("CSV 行格式错误") from None
    meta = parsed.metadata
    if meta.get("object_id") != "OBJ-Q1" or meta.get("kind") != "spectroscopy":
        raise ValueError("文件需明确标注 object_id=OBJ-Q1 和 kind=spectroscopy")
    if (meta.get("synthetic", "false").lower() not in {"false", "0", "no"}
            or measurements.demo_label(filename + " " + meta.get("notes", ""))):
        raise ValueError("请使用独立采集的真机频谱，演示数据不能作实测")
    if not 1 <= len(meta.get("reference_plane", "")) <= 200:
        raise ValueError("请填写参考面 reference_plane，长度不超过 200 字符")
    for key in ("power_dbm", "temperature_k", "flux_phi0"):
        number = measurements._float_metadata(meta, key, required=True)
        if key == "temperature_k" and number <= 0:
            raise ValueError("温度必须大于 0 K")
    try:
        measurements._parse_timestamp(meta.get("measured_at", ""))
    except (OverflowError, ValueError):
        raise ValueError("measured_at 需为带时区的有效 ISO 8601 时间") from None
    frequencies = {r["frequency_ghz"] for r in parsed.rows}
    if len(frequencies) < 3 or min(frequencies) <= 0:
        raise ValueError("频谱需至少 3 个不同频率，且频率均为正数")
    return parsed


def ingest(session, store, project_id, sample_id, run_id, parsed, actor_id):
    sample = session.get(m.Sample, sample_id)
    q1 = session.get(m.Object, "OBJ-Q1")
    if (not sample or sample.status != "active" or sample.object_id != "OBJ-CHIP"
            or sample.project_id != project_id or sample.serial_number != parsed.metadata.get("sample_serial")
            or not q1 or q1.parent_id != sample.object_id or q1.project_id != project_id):
        raise ValueError("请核对文件内的 sample_serial、所选在用样品与 Q1 所属芯片")
    ctx = chain.context(session, store, project_id)
    records = chain.history(session, ctx, run_id) if run_id else []
    if len(records) != 1 or records[0]["stale"] or "OBJ-Q1" not in records[0]["object_ids"]:
        raise ValueError("请指定当前版本已完成的 Q1 器件仿真")
    record = records[0]
    digest = sha256(parsed.raw).hexdigest()
    for p in record["snapshot"]["parameters"]:
        if p["source_kind"] == "measurement":
            if p["sample_id"] != sample_id:
                raise ValueError("仿真输入已引用其他样品")
            if p["sha256"] == digest:
                raise ValueError("同一测次不能兼作仿真输入和独立对照")
    if session.scalar(select(m.MeasurementRun.id).where(
        m.MeasurementRun.raw_artifact_sha == digest, m.MeasurementRun.object_id == "OBJ-Q1",
        m.MeasurementRun.status != "rejected",
    ).limit(1)):
        raise ValueError("该原件已登记，请核对已有测次，避免重复计入")
    measurement = measurements.import_measurement(
        session, store, parsed, project_id=project_id, actor_id=actor_id, simulation_run_id=run_id, commit=False,
    )
    if measurement.sample_id != sample.id:
        raise ValueError("登记时样品发生变化")
    session.add(m.ProvenanceEdge(
        id="PROV-" + uuid4().hex, output_type="simulation_run", output_id=run_id,
        input_type="measurement_run", input_id=measurement.id,
        relation="evidence_for", artifact_sha=digest,
    ))
    return {
        "measurement_id": measurement.id, "sample_id": sample.id, "run_id": run_id,
        "input_sha256": record["input_sha256"], "raw_sha256": digest, "points": len(parsed.rows),
        "status": measurement.status,
    }
