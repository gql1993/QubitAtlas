"""SQ-01 checklist only sees a temporary SQLite and disposable artifacts."""
from datetime import datetime, timezone
from hashlib import sha256

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event

from app.v2 import device_solver, drawing_sheets, models as m, readiness_study
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases


BASE = "/v1/device"
PROJECT = {"project_id": "PRJ-SQ01"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    app = create_v2_app(f"sqlite:///{(tmp_path/'check.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as db:
        seed_golden_cases(db)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def report(c):
    response = c.get(BASE+"/readiness", params=PROJECT)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    doc = response.json()
    assert doc.pop("sha256") == device_solver.digest(doc)
    rows = {r["key"]: r for g in doc["groups"] for r in g["rows"]}
    assert sum(doc["counts"].values()) == len(rows)
    return doc, rows


def test_seed_exclusion_access_and_read_only(client, monkeypatch):
    writes = []

    @event.listens_for(client.app.state.engine, "before_cursor_execute")
    def guard(conn, cursor, sql, params, ctx, many):
        if not sql.lstrip().upper().startswith(("SELECT", "PRAGMA")):
            writes.append(sql)

    doc, rows = report(client)
    assert not any(doc["inventory"].values())
    assert not writes
    assert set(readiness_study.DRAWINGS) == {k.removeprefix("SQ01-") for k in drawing_sheets.DIGESTS}
    assert {g["code"] for g in doc["groups"]} == {"T04","T05","T06","T07","T08","T12","T26","T28"}
    assert rows["ramsey"]["state"] == "missing"
    assert "π/2" in rows["SQ01-T1-TIMING"]["action"]
    assert rows["spectra"]["state"] == rows["runs"]["state"] == "missing"
    assert rows["Z-OBJ-WAVE"]["state"] == "missing"
    assert rows["XY-OBJ-WAVE"]["state"] == "blocked"
    assert "PKG.XY_EXT" in rows["XY-OBJ-WAVE"]["evidence"]["endpoints_without_next_hop"]
    assert client.get(BASE+"/readiness", params={"project_id": "OTHER"}).status_code == 422
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    assert client.get(BASE+"/readiness", params=PROJECT).status_code == 401


def test_drawing_recipe_and_bytes_must_all_match(client, monkeypatch):
    number = "SQ01-T1-TIMING"
    payload = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
    digest = sha256(payload).hexdigest()
    monkeypatch.setitem(drawing_sheets.DIGESTS, number, digest)
    drawing = client.post("/v1/drawings", json={**PROJECT, "number":number, "title":"T1 source",
                          "object_id":"OBJ-WAVE", "kind":"measurement_diagram"}).json()
    rev = client.post("/v1/drawings/"+drawing["id"]+"/revisions",
                      data={"source_revision":"test"}, files={"file":("test.dxf",payload)}).json()
    assert rev["artifact_sha"] == digest
    rec = client.post("/v1/test-recipes", json={**PROJECT, "id":"RCP-SQ01-T1", "kind":"t1",
                      "name":"fixture", "object_id":"OBJ-WAVE", "drawing_revision_id":rev["id"]})
    assert rec.status_code == 201, rec.text
    doc, rows = report(client)
    assert doc["inventory"]["matched_drawings"] == 1
    assert rows[number]["state"] == rows["RCP-SQ01-T1"]["state"] == "review"
    accept = {"decision":"accept","reviewer":"USR-REVIEWER","note":"disposable test only"}
    result = client.post("/v1/drawing-revisions/"+rev["id"]+"/review", json={
        **accept,"checks":dict.fromkeys(["source","units","geometry","interfaces"], True)})
    assert result.status_code == 201
    recipe_rev = rows["RCP-SQ01-T1"]["evidence"]["revision_id"]
    result = client.post("/v1/test-recipe-revisions/"+recipe_rev+"/review", json=accept)
    assert result.status_code == 201
    _, rows = report(client)
    assert rows[number]["state"] == rows["RCP-SQ01-T1"]["state"] == "recorded"
    assert rows[number]["evidence"]["review"]["reviewer"] == "USR-REVIEWER"
    client.app.state.storage.path_for(digest).write_bytes(b"changed")
    _, rows = report(client)
    assert rows[number]["state"] == rows["RCP-SQ01-T1"]["state"] == "blocked"


def test_trial_gds_is_explicitly_flagged(client, tmp_path):
    import gdstk
    lib = gdstk.Library()
    top = lib.new_cell("SQ01_SCALE_TRIAL")
    top.add(gdstk.rectangle((0,0),(200,300)))
    file = tmp_path/"trial.gds"
    lib.write_gds(str(file))
    d = client.post("/v1/design-deliveries", json={**PROJECT, "object_id":"OBJ-CHIP", "name":"trial"}).json()
    res = client.post("/v1/design-deliveries/"+d["id"]+"/revisions",
                      data={"external_revision":"A","units":"um","topcell":top.name},
                      files={"files":(file.name,file.read_bytes())})
    assert res.status_code == 201, res.text
    _, rows = report(client)
    matching = [r for r in rows.values() if r["record"] == d["id"]]
    assert len(matching) == 1 and matching[0]["state"] == "blocked"
    assert matching[0]["evidence"]["trial"]


def test_measurements_exclude_calibration_fit_and_compare_conditions(client):
    with client.app.state.sessions() as db:
        db.add(m.Sample(id="S1",object_id="OBJ-CHIP",serial_number="LAB-123",**PROJECT))
        db.add(m.Sample(id="S2",object_id="OBJ-CHIP",serial_number="DEMO-123",**PROJECT))
        db.commit()
    ids = {}
    for key in device_solver.REQUIRED:
        data = {**PROJECT, "key":key, "value":device_solver.EXAMPLE[key], "unit":device_solver.UNITS[key],
                "source_kind":"assumption", "source_ref":"synthetic fixture"}
        ids[key] = client.post(BASE+"/parameters",json=data).json()["id"]
    run = client.post(BASE+"/simulate",json={**PROJECT,"mode":"save","value_ids":ids}).json()
    def spectrum(power):
        csv = f"""# object_id=OBJ-Q1
# sample_serial=LAB-123
# kind=spectroscopy
# temperature_k=0.018
# reference_plane=QPU input
# power_dbm={power}
# flux_phi0=0.1
# measured_at=2026-12-13T09:00:00+08:00
frequency_ghz,amplitude
5.64,1
5.65,0.5
5.66,1
"""
        res = client.post(BASE+"/spectroscopy", data={**PROJECT,"sample_id":"S1","run_id":run["id"]},
                          files={"file":("sweep.csv",csv.encode())})
        assert res.status_code == 201, res.text
        meas = res.json()["measurement_id"]
        fit = client.post(f"/v1/measurement-runs/{meas}/fits",json={"model_kind":"spectroscopy",
            "parameters":{"f01":5650},"units":{"f01":"MHz"},"uncertainty":{"f01":.2}}).json()["id"]
        assert client.post(f"/v1/fit-results/{fit}/review",json={"decision":"accept"}).status_code == 201
        return meas, fit
    ref, fit = spectrum(-110)
    candidate, _ = spectrum(-112)
    with client.app.state.sessions() as db:
        param = db.get(m.ParameterValue, ids["capacitance_ff"])
        db.add(m.CalibrationRecord(id="CAL1",target_object_id="OBJ-Q1", parameter_id=param.parameter_id,
                                   fit_id=fit,new_value=80,unit="fF",status="approved",
                                   approved_by="USR-REVIEWER",approved_at=datetime.now(timezone.utc)))
        db.commit()
    doc, rows = report(client)
    assert doc["inventory"]["samples"] == 1 and doc["inventory"]["q1_measurements"] == 2
    assert rows["CAL1"]["state"] == "blocked" and rows["capacitance_ff"]["state"] == "review"
    choices = rows["CAL1"]["evidence"]["candidates"]
    assert len(choices) == 1 and choices[0]["measurement_id"] == candidate
    assert "功率未对齐" in choices[0]["issues"]
    client.app.state.storage.path_for(rows[candidate]["evidence"]["raw_sha256"]).write_bytes(b"changed")
    _, rows = report(client)
    assert rows["CAL1"]["state"] == "missing" and candidate not in rows


def test_holdout_uses_signed_scope_independent_sweep_and_replayed_prediction(client):
    """Synthetic timeline in a temporary project. No reviewer action against real data."""
    with client.app.state.sessions() as db:
        db.add(m.Sample(id="S1",object_id="OBJ-CHIP",serial_number="LAB-123",**PROJECT))
        db.commit()

    def parameter(key, source=None):
        data = {**PROJECT, "key":key, "value":device_solver.EXAMPLE[key], "unit":device_solver.UNITS[key],
                "source_kind":"measurement" if source else "assumption", "source_ref":"fixture only"}
        if source:
            data["source_id"] = source
        response = client.post(BASE+"/parameters",json=data)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    ids = {key:parameter(key) for key in device_solver.REQUIRED}

    def simulate():
        return client.post(BASE+"/simulate",json={**PROJECT,"mode":"save","value_ids":ids}).json()

    def sweep(run, day, amplitude, unit="MHz"):
        rows = f"""# object_id=OBJ-Q1
# sample_serial=LAB-123
# kind=spectroscopy
# temperature_k=0.018
# reference_plane=QPU input
# power_dbm=-110
# flux_phi0=0.1
# measured_at=2025-09-{day}T09:00:00+08:00
frequency_ghz,amplitude
4,1
5.65,{amplitude}
7,1
"""
        response = client.post(BASE+"/spectroscopy", data={**PROJECT,"sample_id":"S1","run_id":run["id"]},
                               files={"file":("sweep.csv",rows.encode())})
        assert response.status_code == 201, response.text
        meas = response.json()["measurement_id"]
        scale = 1 if unit == "MHz" else 1000
        center = run["result"]["f01_ghz"] * 1000 + .1
        fit = client.post(f"/v1/measurement-runs/{meas}/fits",json={"model_kind":"spectroscopy",
            "parameters":{"f01":center/scale},"units":{"f01":unit},"uncertainty":{"f01":.2/scale}}).json()["id"]
        assert client.post(f"/v1/fit-results/{fit}/review",json={"decision":"accept"}).status_code == 201
        return meas, fit, sha256(rows.encode()).hexdigest()

    ref, fid, sha = sweep(simulate(),10,.5)
    policy = {"sample_id":"S1","raw_sha256":sha,"temperature_k":.018,"reference_plane":"QPU input",
              "power_dbm":-110,"flux_phi0":.1,"coverage_factor":2,"model_uncertainty_mhz":.1,
              "uncertainty_rule":"linear_bound_v1","f01_tolerance_mhz":1.2}
    ids["capacitance_ff"] = parameter("capacitance_ff",ref)
    pred = simulate()
    test, _, _ = sweep(pred,13,.49,"GHz")
    duplicate, _, _ = sweep(pred,14,.5)
    with client.app.state.sessions() as db:
        db.get(m.FitResult,fid).created_at = datetime(2025,9,10,4,tzinfo=timezone.utc)
        param = db.get(m.ParameterValue,ids["capacitance_ff"])
        db.get(m.SimulationRun,pred["id"]).completed_at = datetime(2025,9,12,tzinfo=timezone.utc)
        db.add(m.CalibrationRecord(id="C1",target_object_id="OBJ-Q1",parameter_id=param.parameter_id,
               fit_id=fid,new_value=80,unit="fF",status="approved",condition=policy,
               approved_by="USR-REVIEWER",approved_at=datetime(2025,9,11,tzinfo=timezone.utc)))
        db.commit()

    def decisions():
        _, rows = report(client)
        return {r["measurement_id"]:r for r in rows["C1"]["evidence"]["candidates"]}

    results = decisions()
    assert results[test]["evaluation"] == "within_bound", results[test]
    assert results[test]["bound_mhz"] == pytest.approx(1.1)
    assert results[test]["comparison"]["replay_verified"]
    assert results[duplicate]["evaluation"] == "blocked"
    assert "标定和留出频谱数据行重复" in results[duplicate]["issues"]
    with client.app.state.sessions() as db:
        db.get(m.CalibrationRecord,"C1").condition = {**policy,"f01_tolerance_mhz":1}
        db.commit()
    assert decisions()[test]["evaluation"] == "outside_bound"
    with client.app.state.sessions() as db:
        db.get(m.CalibrationRecord,"C1").condition = {**policy,"sample_id":"S2"}
        db.commit()
    assert decisions()[test]["evaluation"] == "blocked"
