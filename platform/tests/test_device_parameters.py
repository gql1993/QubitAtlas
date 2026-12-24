"""Device inputs use isolated database and artifact-store fixtures only."""

import io
import json

import pytest
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from app.v2 import device_layout, device_parameters as p, models as m
from app.v2.db import create_engine_for_url, create_schema
from app.v2.seed import seed_golden_cases


USER = "USR-SYSTEM"
REVIEWER = "USR-REVIEWER"


@pytest.fixture
def env(tmp_path):
    engine = create_engine_for_url("sqlite://")
    create_schema(engine)
    with Session(engine) as session:
        seed_golden_cases(session)
        yield session, ArtifactStore(tmp_path), "PRJ-SQ01"
    engine.dispose()


def _add(env, key="ic1_na", value="0.0250", unit="µA", kind="assumption", source_id=None, page=None):
    return p.add_value(*env, key, value, unit, kind, "测试来源", USER, source_id, page)


def _values(env, key="ic1_na"):
    return next(d["values"] for d in p.list_parameters(*env) if d["key"] == key)


def _drawing(env):
    session, store, project = env
    stream = io.BytesIO()
    pdf = Canvas(stream)
    for page in range(2):
        pdf.drawString(10, 100, f"Synthetic page {page + 1}")
        pdf.showPage()
    pdf.save()
    file = store.save_bytes(stream.getvalue(), "test.pdf", "application/pdf")
    session.add(m.Artifact(sha256=file.sha256, byte_size=file.byte_size, media_type=file.media_type))
    session.add(m.Drawing(
        id="D1", project_id=project, number="TEST", kind="measurement_diagram",
        title="图页", tool_route="manual", object_id="OBJ-ACQ", candidate_revision_id="R1",
    ))
    session.flush()
    session.add(m.DrawingRevision(
        id="R1", drawing_id="D1", revision_no=1, source_revision="V1",
        filename=file.filename, artifact_sha=file.sha256, created_by=USER,
    ))
    session.flush()
    return store.path_for(file.sha256)


def test_parameter_dictionary_units_and_review(env):
    session, _, project = env
    assert all(d["values"] == [] for d in p.list_parameters(*env))
    assert session.scalar(select(m.ParameterDictionary)) is None
    session.add(m.ParameterDictionary(
        id="PAR-SQ01-FR", project_id=project, symbol="f_r", canonical_name="读出谐振腔频率",
        dimension="frequency", canonical_unit="GHz", adjudication_status="confirmed",
    ))
    session.flush()
    ic1 = _add(env)
    assert ic1["original_unit"] == "µA" and ic1["original_value"] == "0.0250"
    assert ic1["value"] == 25 and ic1["unit"] == "nA" and ic1["object_id"] == "OBJ-JJA"
    assert ic1["status"] == "candidate" and ic1["dictionary_status"] == "pending"
    assert _add(env, "ic2_na", "2.2e-8", "A")["value"] == 22
    assert _add(env, "capacitance_ff", 0.08, "pF")["value"] == 80
    assert _add(env, "flux_phi0", -220, "mΦ0")["value"] == -0.22
    fr = _add(env, "fr_ghz", 6420, "MHz")
    assert fr["value"] == 6.42 and fr["dictionary_status"] == "confirmed"
    assert _add(env, "g_mhz", 0, "GHz")["value"] == 0
    assert _add(env, "g_mhz", 75e6, "Hz")["value"] == 75

    session.commit()
    assert _values(env)[0] == ic1
    assert [r["value"] for r in _values(env, "g_mhz")] == [75, 0]
    assert len(session.scalars(select(m.ParameterDictionary)).all()) == 6
    with pytest.raises(ValueError, match="复核说明"):
        p.review_value(*env, ic1["id"], "confirmed", " ", REVIEWER)
    reviewed = p.review_value(*env, ic1["id"], "confirmed", "仅作假设", REVIEWER)
    assert reviewed["status"] == "confirmed" and reviewed["dictionary_status"] == "pending"
    assert reviewed["source_kind"] == reviewed["source_status"] == "assumption"
    assert reviewed["reviewed_by"] == REVIEWER and reviewed["reviewed_at"]
    assert reviewed["created_by"] == USER and reviewed["review_note"] == "仅作假设"
    with pytest.raises(ValueError, match="已裁决"):
        p.review_value(*env, ic1["id"], "rejected", "重复裁决", REVIEWER)
    json.dumps(p.list_parameters(*env), allow_nan=False)


@pytest.mark.parametrize("key,value,unit", [
    ("capacitance_ff", "inf", "fF"), ("capacitance_ff", None, "fF"),
    ("ic1_na", True, "nA"), ("ic1_na", 10, "GHz"), ("ic1_na", -1, "nA"),
    ("ic2_na", "0.51", "uA"), ("ic2_na", "NaN", "µA"), ("capacitance_ff", 1.2, "pF"),
    ("flux_phi0", -1.01, "Φ0"), ("fr_ghz", 0, "Hz"), ("g_mhz", -1, "MHz"),
    ("g_mhz", "1e-400", "GHz"), ("fr_ghz", "1e7", "MHzX"), ("g_mhz", "1e7", "MHz"),
    ("capacitance_ff", "1e9999999999999999999", "fF"), ("bad", 1, "nA"),
])
def test_bad_numbers_or_units_rejected_before_writes(env, key, value, unit):
    with pytest.raises(ValueError):
        _add(env, key, value, unit)
    assert env[0].scalar(select(m.ParameterDictionary)) is None


def test_pdf_page_revision_and_source_digest(env):
    path = _drawing(env)
    for page in (None, False, 0, 3):
        with pytest.raises(ValueError, match="页码"):
            _add(env, kind="drawing", source_id="R1", page=page)
    raw = path.read_bytes()
    record = _add(env, kind="drawing", source_id="  R1 ", page=2)
    assert record["source_id"] == "R1"
    assert record["source_status"] == "candidate" and record["page"] == 2
    assert not record["stale"] and record["sha256"] == path.name
    path.write_bytes(b"changed")
    assert "SHA-256" in _values(env)[0]["stale_reasons"][0]
    with pytest.raises(ValueError, match="过期"):
        p.review_value(*env, record["id"], "confirmed", "核对", REVIEWER)
    path.write_bytes(raw)
    assert not _values(env)[0]["stale"]
    env[0].get(m.Drawing, "D1").candidate_revision_id = None
    assert _values(env)[0]["stale"]
    assert p.review_value(*env, record["id"], "rejected", "源变更", REVIEWER)["status"] == "rejected"


def test_object_dictionary_and_project_scope(env):
    session, store, _ = env
    value = _add(env)
    foreign = session, store, "PRJ-OTHER"
    assert p.list_parameters(*foreign) == []
    with pytest.raises(ValueError):
        _add(foreign)
    with pytest.raises(ValueError):
        p.review_value(*foreign, value["id"], "confirmed", "跨项目", REVIEWER)
    obj = session.get(m.Object, value["object_id"])
    obj.current_revision_id = "changed"
    assert _values(env)[0]["stale"]
    obj.current_revision_id = value["revision_id"]
    session.get(m.ParameterDictionary, value["parameter_id"]).adjudication_status = "conflict"
    assert _values(env)[0]["stale"]
    with pytest.raises(ValueError, match="冲突"):
        _add(env)


def test_reuse_matching_user_dictionary_and_reject_unit_mismatch(env):
    session, _, project = env
    entry = m.ParameterDictionary(
        id="PAR-LAB-FR", project_id=project, symbol="f_r", canonical_name="读出谐振腔频率",
        dimension="frequency", canonical_unit="GHz", adjudication_status="confirmed",
    )
    session.add(entry)
    session.flush()
    record = _add(env, "fr_ghz", 6.1, "GHz")
    assert record["parameter_id"] == entry.id
    item = next(v for v in p.list_parameters(*env) if v["key"] == "fr_ghz")
    assert item["parameter_id"] == entry.id and item["values"] == [record]
    assert p.review_value(*env, record["id"], "confirmed", "核对", REVIEWER)["status"] == "confirmed"
    entry.canonical_unit = "MHz"
    assert _values(env, "fr_ghz")[0]["stale"]
    with pytest.raises(ValueError, match="单位不匹配"):
        _add(env, "fr_ghz", 6.1, "GHz")


def test_measurement_requires_real_matching_artifact(env):
    session, store, _ = env
    run = session.get(m.MeasurementRun, "MEA-JJA-001")
    with pytest.raises(ValueError, match="原件"):
        _add(env, kind="measurement", source_id=run.id)
    file = store.save_bytes(b"lab-record-fixture", "test.csv")
    session.add(m.Artifact(sha256=file.sha256, byte_size=file.byte_size, media_type=file.media_type))
    run.raw_artifact_sha = file.sha256
    run.notes = "SYNTHETIC DEMO"
    with pytest.raises(ValueError, match="合成"):
        _add(env, kind="measurement", source_id=run.id)
    run.notes = ""
    with pytest.raises(ValueError, match="同器件"):
        _add(env, "ic2_na", kind="measurement", source_id=run.id)
    assert _add(env, kind="measurement", source_id=run.id)["sample_id"] == run.sample_id
    run.status = "rejected"
    assert _values(env)[0]["stale"]


def test_layout_requires_active_binding_for_this_object(env, monkeypatch):
    binding = {
        "edge_id": "edge", "object_id": "OBJ-JJA", "cell": "main", "filename": "test.gds",
        "layer": 1, "datatype": 2, "sha256": "f" * 64, "stale": False, "status": "candidate",
        "revision_id": "rev", "file_id": "file",
    }
    monkeypatch.setattr(device_layout, "bindings", lambda *_: [binding])
    with pytest.raises(ValueError, match="版图"):
        _add(env, "ic2_na", kind="layout", source_id="edge")
    value = _add(env, kind="layout", source_id="edge")
    assert value["file_id"] == "file" and value["cell"] == "main"
    binding["datatype"] = 4
    assert _values(env)[0]["stale"]
    binding["datatype"] = 2
    binding["stale"] = True
    assert _values(env)[0]["stale"]
