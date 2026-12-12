"""Measurement CSV parsing and import into the target schema."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from app.storage import ArtifactStore
from app.v2.db import create_engine_for_url, create_schema, make_session_factory
from app.v2.measurement_import import (
    SYNTHETIC_NOTE,
    import_measurement,
    parse_measurement_csv,
    synthetic_spectroscopy_csv,
)
from app.v2.models import MeasurementCondition, Sample
from app.v2.seed import seed_golden_cases


def _sessions(tmp_path):
    url = f"sqlite:///{(tmp_path / 'import.db').as_posix()}"
    engine = create_engine_for_url(url)
    create_schema(engine)
    sessions = make_session_factory(engine)
    with sessions() as session:
        seed_golden_cases(session)
    return engine, sessions, ArtifactStore(tmp_path / "data")


def test_parse_measurement_csv_metadata_and_rows():
    raw = (
        b"# object_id=OBJ-Q1\n"
        b"# temperature_k=0.018\n"
        b"# measured_at=2026-12-12T08:00:00Z\n"
        b"frequency_ghz,amplitude\n"
        b"5.0,1.0\n"
        b"5.1,0.9\n"
    )
    parsed = parse_measurement_csv(raw, "run.csv")
    assert parsed.metadata["object_id"] == "OBJ-Q1"
    assert parsed.columns == ["frequency_ghz", "amplitude"]
    assert parsed.rows[1]["amplitude"] == 0.9
    assert parsed.synthetic is False

    with pytest.raises(ValueError, match="no CSV data"):
        parse_measurement_csv(b"# only=metadata\n")
    with pytest.raises(ValueError, match="not numeric"):
        parse_measurement_csv(b"frequency\nabc\n")
    with pytest.raises(ValueError, match="not finite"):
        parse_measurement_csv(b"frequency\nnan\n")


def test_synthetic_measurement_imports_with_condition(tmp_path):
    engine, sessions, store = _sessions(tmp_path)
    try:
        parsed = parse_measurement_csv(
            synthetic_spectroscopy_csv(), "synthetic_spectroscopy.csv"
        )
        assert parsed.synthetic is True
        assert parsed.metadata["sample_serial"] == "SQ01-A01-001"

        with sessions() as session:
            measurement = import_measurement(session, store, parsed)
            expected_sha = hashlib.sha256(parsed.raw).hexdigest()
            assert measurement.raw_artifact_sha == expected_sha
            assert store.path_for(expected_sha).is_file()
            assert measurement.status == "recorded"
            assert measurement.object_id == "OBJ-Q1"
            assert measurement.temperature_k == 0.018
            assert measurement.power_dbm == -112.0
            assert SYNTHETIC_NOTE in (measurement.notes or "")

            sample = session.get(Sample, measurement.sample_id)
            assert sample is not None
            assert sample.serial_number == "SQ01-A01-001"
            assert sample.object_id == "OBJ-CHIP"

            conditions = session.scalars(
                select(MeasurementCondition).where(
                    MeasurementCondition.measurement_id == measurement.id
                )
            ).all()
            assert len(conditions) == 1
            assert conditions[0].name == "flux_phi0"
            assert conditions[0].value == 0.5
            assert conditions[0].unit == "Phi0"
    finally:
        engine.dispose()


def test_import_rejects_unknown_object(tmp_path):
    engine, sessions, store = _sessions(tmp_path)
    try:
        raw = (
            b"# object_id=OBJ-MISSING\n"
            b"# sample_serial=SQ01-A01-001\n"
            b"# measured_at=2026-12-12T08:00:00Z\n"
            b"# temperature_k=0.018\n"
            b"# reference_plane=test\n"
            b"frequency_ghz,amplitude\n5.0,1.0\n"
        )
        parsed = parse_measurement_csv(raw, "bad.csv")
        with sessions() as session:
            with pytest.raises(ValueError, match="unknown object_id"):
                import_measurement(session, store, parsed)
    finally:
        engine.dispose()
