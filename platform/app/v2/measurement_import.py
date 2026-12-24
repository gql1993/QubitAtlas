"""Import SQ-01 measurement files into the target schema.

CSV format
----------
Metadata lines start with ``#`` and use ``key=value``::

    # object_id=OBJ-Q1
    # sample_serial=SQ01-A01-001
    # kind=spectroscopy
    # measured_at=2026-12-12T10:00:00Z
    # temperature_k=0.018
    # power_dbm=-112.0
    # reference_plane=QPU 封装输入
    # flux_phi0=0.5
    # notes=...
    frequency_ghz,amplitude
    5.000000,0.997
    ...

The first non-comment line is the CSV header. Every data cell must be numeric;
rows with no values are skipped. The raw file is stored content-addressed and
linked to the measurement run.

``synthetic_spectroscopy_csv`` produces a *clearly labelled synthetic demo*
file for UI/pipeline drills. It must never be presented as a real measurement.
"""

from __future__ import annotations

import csv
import io
import math
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.storage import ArtifactStore

from . import models as m

SYSTEM_USER = "USR-SYSTEM"
SYNTHETIC_NOTE = "SYNTHETIC DEMO DATA — not a real SQ-01 measurement."


def demo_label(text: str) -> bool:
    """Keep instrument names such as demodulated.csv distinct from demo.csv."""
    return bool(re.search(r"synthetic|(?<![a-z])demo(?![a-z])|合成|演示|样例", text, re.I))


def demo_measurement(run, path) -> bool:
    # Older multipart imports stored the CSV unchanged without copying comment
    # metadata to run.notes. Exclude their labelled fixtures from the model too.
    if demo_label((run.notes or "") + " " + run.filename):
        return True
    if not run.filename.lower().endswith(".csv"):
        return False
    try:
        with path.open("rb") as stream:
            for line in stream.read(8 * 1024 * 1024).decode("utf-8-sig", errors="ignore").splitlines():
                if not line.lstrip().startswith("#"):
                    continue
                key, _, value = line.lstrip()[1:].partition("=")
                if key.strip().lower() == "synthetic" and value.strip().lower() not in {"false", "0", "no"}:
                    return True
                if key.strip().lower() == "notes" and demo_label(value):
                    return True
    except OSError:
        return True
    return False


@dataclass(frozen=True)
class ParsedMeasurement:
    metadata: dict[str, str]
    columns: list[str]
    rows: list[dict[str, float]]
    raw: bytes
    filename: str

    @property
    def synthetic(self) -> bool:
        return self.metadata.get("synthetic", "").lower() in {
            "1",
            "true",
            "yes",
        }

    def summary(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "bytes": len(self.raw),
            "columns": self.columns,
            "rows": len(self.rows),
            "synthetic": self.synthetic,
            "metadata": self.metadata,
        }


def parse_measurement_csv(
    data: bytes, filename: str = "measurement.csv"
) -> ParsedMeasurement:
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    text = data.decode("utf-8-sig")
    metadata: dict[str, str] = {}
    data_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            body = line[1:].strip()
            if "=" in body:
                key, value = body.split("=", 1)
                metadata[key.strip().lower()] = value.strip()
            continue
        if line.strip():
            data_lines.append(line)
    if not data_lines:
        raise ValueError("measurement file has no CSV data")

    reader = csv.DictReader(io.StringIO("\n".join(data_lines)))
    columns = [str(name).strip() for name in (reader.fieldnames or []) if name]
    if not columns:
        raise ValueError("measurement file needs a CSV header")
    rows: list[dict[str, float]] = []
    for index, raw_row in enumerate(reader, start=2):
        row: dict[str, float] = {}
        for column in columns:
            value = raw_row.get(column)
            if value is None or str(value).strip() == "":
                continue
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"row {index} column {column} is not numeric"
                ) from exc
            if not math.isfinite(number):
                raise ValueError(f"row {index} column {column} is not finite")
            row[column] = number
        if row:
            rows.append(row)
    if not rows:
        raise ValueError("measurement file has no numeric rows")
    return ParsedMeasurement(
        metadata=metadata,
        columns=columns,
        rows=rows,
        raw=data,
        filename=Path(filename).name,
    )


def synthetic_spectroscopy_csv(seed: int = 7) -> bytes:
    """Return a labelled synthetic spectroscopy sweep for pipeline drills."""

    rng = random.Random(seed)
    center = 5.214
    width = 0.02
    lines = [
        "# synthetic=true",
        "# object_id=OBJ-Q1",
        "# sample_serial=SQ01-A01-001",
        "# kind=spectroscopy",
        "# measured_at=2026-12-12T08:00:00Z",
        "# temperature_k=0.018",
        "# power_dbm=-112.0",
        "# reference_plane=QPU 封装输入",
        "# flux_phi0=0.5",
        "# notes=labelled synthetic sweep for import/E2E drills",
        "frequency_ghz,amplitude",
    ]
    for index in range(101):
        frequency = 5.0 + index * 0.004
        amplitude = (
            1.0
            - 0.6 / (1.0 + ((frequency - center) / width) ** 2)
            + rng.gauss(0.0, 0.004)
        )
        lines.append(f"{frequency:.6f},{amplitude:.6f}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("measured_at must be ISO 8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("measured_at must include a timezone")
    return parsed.astimezone(timezone.utc)


def _float_metadata(
    metadata: dict[str, str], key: str, *, required: bool
) -> float | None:
    raw = metadata.get(key, "").strip()
    if not raw:
        if required:
            raise ValueError(f"metadata {key} is required")
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"metadata {key} must be numeric") from exc
    if not math.isfinite(value):
        raise ValueError(f"metadata {key} must be finite")
    return value


def import_measurement(
    session: Session,
    store: ArtifactStore,
    parsed: ParsedMeasurement,
    *,
    project_id: str = "PRJ-SQ01",
    object_id: str | None = None,
    sample_object_id: str | None = None,
    notes: str | None = None,
    actor_id: str = SYSTEM_USER,
    simulation_run_id: str | None = None,
    commit: bool = True,
) -> m.MeasurementRun:
    metadata = parsed.metadata
    object_id = (object_id or metadata.get("object_id", "")).strip()
    if not object_id:
        raise ValueError("object_id is required (metadata or argument)")
    obj = session.get(m.Object, object_id)
    if obj is None or obj.project_id != project_id:
        raise ValueError(f"unknown object_id for project: {object_id}")

    serial = (
        metadata.get("sample_serial")
        or metadata.get("sample_id")
        or metadata.get("serial_number")
        or ""
    ).strip()
    if not serial:
        raise ValueError("sample_serial is required")
    sample = session.scalar(
        select(m.Sample).where(
            m.Sample.project_id == project_id,
            m.Sample.serial_number == serial,
        )
    )
    if sample is None:
        if sample_object_id is None:
            if obj.level == 2:
                sample_object_id = obj.id
            else:
                chip = session.get(m.Object, "OBJ-CHIP")
                if chip is None or chip.project_id != project_id:
                    raise ValueError(
                        "sample_object_id is required for this measurement"
                    )
                sample_object_id = chip.id
        sample_obj = session.get(m.Object, sample_object_id)
        if (
            sample_obj is None
            or sample_obj.project_id != project_id
            or sample_obj.level != 2
        ):
            raise ValueError("sample_object_id must be a level-2 object")
        sample = m.Sample(
            id="SMP-" + uuid4().hex[:12],
            project_id=project_id,
            object_id=sample_object_id,
            serial_number=serial,
            status="active",
        )
        session.add(sample)
        session.flush()

    temperature = _float_metadata(metadata, "temperature_k", required=True)
    power = _float_metadata(metadata, "power_dbm", required=False)
    reference_plane = metadata.get("reference_plane", "").strip()
    if not reference_plane:
        raise ValueError("metadata reference_plane is required")
    measured_raw = metadata.get("measured_at", "").strip()
    if not measured_raw:
        raise ValueError("metadata measured_at is required")
    measured_at = _parse_timestamp(measured_raw)
    kind = (metadata.get("kind") or "other").strip() or "other"

    upload = store.save_bytes(parsed.raw, parsed.filename, "text/csv")
    if session.get(m.Artifact, upload.sha256) is None:
        session.add(
            m.Artifact(
                sha256=upload.sha256,
                byte_size=upload.byte_size,
                media_type=upload.media_type,
            )
        )
        session.flush()

    note_parts = []
    if parsed.synthetic:
        note_parts.append(SYNTHETIC_NOTE)
    if metadata.get("notes"):
        note_parts.append(metadata["notes"])
    if notes:
        note_parts.append(notes)
    notes_value = " ".join(note_parts) or None

    measurement = m.MeasurementRun(
        id="MEA-" + uuid4().hex[:12],
        sample_id=sample.id,
        object_id=obj.id,
        kind=kind,
        measured_at=measured_at,
        temperature_k=float(temperature),
        power_dbm=power,
        reference_plane=reference_plane,
        raw_artifact_sha=upload.sha256,
        filename=upload.filename,
        notes=notes_value,
        status="recorded",
        simulation_run_id=simulation_run_id,
        created_by=actor_id,
    )
    session.add(measurement)
    session.flush()

    flux = _float_metadata(metadata, "flux_phi0", required=False)
    if flux is not None:
        session.add(
            m.MeasurementCondition(
                id="MCN-" + uuid4().hex[:12],
                measurement_id=measurement.id,
                name="flux_phi0",
                value=flux,
                unit="Phi0",
                source="import",
            )
        )
    session.add(
        m.ArtifactLink(
            id="AL-" + uuid4().hex[:12],
            artifact_sha=upload.sha256,
            owner_type="measurement_run",
            owner_id=measurement.id,
            role="raw",
            filename=upload.filename,
            created_by=actor_id,
        )
    )
    session.add(
        m.AuditEvent(
            id="EVT-" + uuid4().hex[:12],
            actor_id=actor_id,
            action="import_measurement",
            entity_type="measurement_run",
            entity_id=measurement.id,
            result="success",
            reason="synthetic demo import" if parsed.synthetic else "file import",
        )
    )
    if commit:
        session.commit()
        session.refresh(measurement)
    else:
        session.flush()
    return measurement
