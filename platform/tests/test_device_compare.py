"""Synthetic cases in a temporary database only. Exercise both sides of the f01 gate."""

import json
import math
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.v2 import device_chain as chain, device_parameters as params, device_solver as solver, models as m
from app.v2.api import create_v2_app
from app.v2.device_compare import compare
from app.v2.measurement_import import import_measurement, parse_measurement_csv
from app.v2.seed import seed_golden_cases


PROJECT = "PRJ-SQ01"
ACTOR = "USR-SYSTEM"


def seed_pair(session, store, source_serial=None):
    """TEMP DATABASE ONLY. Seed a numerical fixture after seed_golden_cases()."""
    def record(serial, kind, run_id=None):
        data = f"""# sample_serial={serial}
# object_id=OBJ-Q1
# kind={kind}
# temperature_k=0.018
# power_dbm=-112
# reference_plane=QPU 输入
# flux_phi0=0.1
# measured_at=2026-12-13T01:00:00Z
# notes=temporary unit test only
frequency_ghz,amplitude
5.640,0.9
5.645,0.7
5.650,0.4
5.655,0.7
5.660,0.9
"""
        parsed = parse_measurement_csv(data.encode("utf-8"), "fixture.csv")
        return import_measurement(session, store, parsed, simulation_run_id=run_id)

    source = record(source_serial, "other") if source_serial else None
    ids = {}
    for key in solver.REQUIRED:
        from_measurement = key == "capacitance_ff" and source
        ids[key] = params.add_value(
            session, store, PROJECT, key, solver.EXAMPLE[key], solver.UNITS[key],
            "measurement" if from_measurement else "assumption", "temporary unit test", ACTOR,
            source_id=source.id if from_measurement else None,
        )["id"]
    result = chain.simulate(session, store, PROJECT, "save", ids, ACTOR)
    target = record("SQ01-TEMP-A", "spectroscopy", result["id"])
    fit = m.FitResult(
        id="FIT-" + uuid4().hex[:12], measurement_id=target.id, model_kind="spectroscopy",
        parameters={"f01": 5650}, units={"f01": "MHz"}, status="verified", created_by=ACTOR,
    )
    session.add(fit)
    session.commit()
    return result["id"], target.id, fit.id


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("comparison")
    app = create_v2_app(f"sqlite:///{(folder / 'test.db').as_posix()}", data_dir=folder)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    yield app
    app.state.engine.dispose()


@pytest.fixture(scope="module")
def pairs(app):
    with app.state.sessions() as db:
        return [seed_pair(db, app.state.storage, serial) for serial in (None, "SQ01-TEMP-A", "SQ01-TEMP-B")]


@pytest.fixture
def case(app, pairs):
    with app.state.sessions() as db:
        yield db, app.state.storage, pairs[0]
        db.rollback()


def test_unbound_same_and_wrong_sample(case, pairs):
    db, store, ids = case
    report = compare(db, store, PROJECT, *ids)
    assert report["status"] == "exploratory" and report["replay_verified"]
    assert report["sample_link"] == "prediction_only"
    assert report["measured_ghz"] == 5.65
    assert report["predicted_ghz"] == pytest.approx(5.6437021263)
    assert report["delta_mhz"] == pytest.approx(6.2978737)
    assert report["delta_hz"] == pytest.approx(report["delta_mhz"] * 1e6)
    assert report["measured_flux_phi0"] == report["simulation_flux_phi0"] == 0.1
    assert (report["sweep_min_ghz"], report["sweep_max_ghz"], report["sweep_points"]) == (5.64, 5.66, 5)
    assert report["raw_sha256"] == db.get(m.MeasurementRun, ids[1]).raw_artifact_sha
    assert not (db.new or db.dirty or db.deleted)
    report = compare(db, store, PROJECT, *pairs[1])
    assert report["sample_link"] == "same_sample" and report["status"] == "exploratory"
    report = compare(db, store, PROJECT, *pairs[2])
    assert report["status"] == "blocked" and report["sample_link"] == "mismatch"
    assert report["delta_mhz"] is None


@pytest.mark.parametrize("key,unit,value", [
    ("f01", "GHz", 5.65), ("f01_ghz", "GHz", 5.65), ("f01", "Hz", 5650000000),
])
def test_units(case, key, unit, value):
    db, store, ids = case
    fit = db.get(m.FitResult, ids[2])
    fit.parameters, fit.units = {key: value}, {key: unit}
    assert compare(db, store, PROJECT, *ids)["measured_ghz"] == 5.65


@pytest.mark.parametrize("values,units", [
    ({"f01_ghz": 5}, {"f01_ghz": "MHz"}), ({"f01": 5}, {}),
    ({"f01": 5, "f01_ghz": 6}, {"f01": "GHz", "f01_ghz": "GHz"}),
    ({"frequency": 5}, {"frequency": "GHz"}), ({"f01": 5}, {"f01": "mHz"}),
    *[({"f01": v}, {"f01": "GHz"}) for v in ("5", False, 0, -1, math.nan, math.inf, 1e308)],
])
def test_bad_values_are_not_exposed_as_results(case, values, units):
    db, store, ids = case
    fit = db.get(m.FitResult, ids[2])
    fit.parameters, fit.units = values, units
    with db.no_autoflush:
        report = compare(db, store, PROJECT, *ids)
    assert report["status"] == "blocked" and report["measured_ghz"] is None
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("fault", [
    "retired", "synthetic", "raw_synthetic", "missing", "wrong_kind", "rejected", "unlinked",
    "power", "flux_units", "flux_value", "no_flux", "duplicate_flux", "pending_fit",
    "corrupt_fit", "corrupt_snapshot", "stale", "result", "scalar", "unrelated_run",
])
def test_no_residual_when_conditions_fail(case, fault):
    db, store, ids = case
    run, target, fit = (db.get(cls, i) for cls, i in zip((m.SimulationRun, m.MeasurementRun, m.FitResult), ids))
    condition = db.scalar(select(m.MeasurementCondition).where(m.MeasurementCondition.measurement_id == target.id))
    snap = db.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == run.id))
    if fault == "retired":
        db.get(m.Sample, target.sample_id).status = "retired"
    elif fault == "synthetic":
        target.notes = "SYNTHETIC"
    elif fault == "raw_synthetic":
        raw = store.save_bytes(b"# synthetic=true\n1,2\n", "manual.csv")
        db.add(m.Artifact(sha256=raw.sha256, byte_size=raw.byte_size, media_type=raw.media_type))
        db.flush()
        target.raw_artifact_sha = raw.sha256
    elif fault == "missing":
        target.raw_artifact_sha = "a" * 64
    elif fault == "wrong_kind":
        target.kind = "rabi"
    elif fault == "rejected":
        target.status = "rejected"
    elif fault == "unlinked":
        target.simulation_run_id = None
    elif fault == "power":
        target.power_dbm = None
    elif fault == "flux_units":
        condition.unit = "A"
    elif fault == "flux_value":
        condition.value = 0.5
    elif fault == "no_flux":
        db.delete(condition)
    elif fault == "duplicate_flux":
        db.add(m.MeasurementCondition(id="more", measurement_id=target.id, name="flux_phi0", value=.1, unit="Phi0"))
    elif fault == "pending_fit":
        fit.status = "candidate"
    elif fault == "corrupt_fit":
        fit.artifact_sha = "a" * 64
    elif fault == "corrupt_snapshot":
        snap.sha256 = "0" * 64
    elif fault == "stale":
        db.get(m.ParameterValue, snap.items[0]["parameters"][0]["id"]).status = "rejected"
    elif fault == "result":
        run.result = {**run.result, "f01_ghz": 8}
    elif fault == "scalar":
        db.scalar(select(m.RunOutput).where(m.RunOutput.run_id == run.id, m.RunOutput.name == "f01_GHz")).value = 7
    elif fault == "unrelated_run":
        run.kind = "transmon"
    db.flush()
    report = compare(db, store, PROJECT, *ids)
    assert report["status"] == "blocked" and report["reasons"]
    assert report["delta_hz"] is report["delta_mhz"] is report["predicted_ghz"] is None


def test_duplicate_raw_content_is_not_independent(case, pairs):
    db, store, _ = case
    ids = pairs[1]
    target = db.get(m.MeasurementRun, ids[1])
    snap = db.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == ids[0]))
    target.raw_artifact_sha = next(p["sha256"] for p in snap.items[0]["parameters"] if p["source_kind"] == "measurement")
    assert any("重复" in reason for reason in compare(db, store, PROJECT, *ids)["reasons"])


def test_missing_and_unrelated_records(case, pairs):
    db, store, ids = case
    with pytest.raises(ValueError):
        compare(db, store, "PRJ-OTHER", *ids)
    with pytest.raises(ValueError):
        compare(db, store, PROJECT, ids[0], ids[1], pairs[1][2])
    with pytest.raises(ValueError):
        compare(db, store, PROJECT, "missing", ids[1], ids[2])


def _replace_input(db, store, target, content):
    file = store.save_bytes(content, "test.csv", "text/csv")
    db.add(m.Artifact(sha256=file.sha256, byte_size=file.byte_size, media_type=file.media_type))
    db.flush()
    target.raw_artifact_sha = file.sha256


@pytest.mark.parametrize("condition", [
    "flux_phi0=0.5", "temperature_k=0.021", "power_dbm=-111",
    "reference_plane=另一个参考面", "flux_phi0=invalid", "flux_phi0=nan",
])
def test_declared_raw_conditions_override_no_metadata_assumption(case, condition):
    db, store, ids = case
    sweep = f"# {condition}\nfrequency_ghz,amplitude\n5.6,0.9\n5.65,0.5\n5.7,0.9\n"
    _replace_input(db, store, db.get(m.MeasurementRun, ids[1]), sweep.encode("utf-8"))
    result = compare(db, store, PROJECT, *ids)
    assert result["status"] == "blocked" and result["delta_hz"] is None
    assert any("原件" in reason for reason in result["reasons"])


@pytest.mark.parametrize("mhz,allowed", [(5639, False), (5640, True), (5660, True), (5661, False)])
def test_reviewed_fit_must_be_within_sweep(case, mhz, allowed):
    db, store, ids = case
    db.get(m.FitResult, ids[2]).parameters = {"f01": mhz}
    result = compare(db, store, PROJECT, *ids)
    assert (result["delta_mhz"] is not None) == allowed
    if not allowed:
        assert any("扫频范围" in reason for reason in result["reasons"])


def test_legacy_raw_without_optional_metadata(case):
    db, store, ids = case
    _replace_input(db, store, db.get(m.MeasurementRun, ids[1]), b"index,signal\n1,2\n")
    result = compare(db, store, PROJECT, *ids)
    assert result["sweep_points"] is None and result["status"] == "exploratory"
