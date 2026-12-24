"""All tests use synthetic files and their own database. Never seed the SQ-01 library."""

import io
import json
import math
from copy import deepcopy

import gdstk
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app.v2 import device_chain, device_solver as solver, models as m
from app.v2.api import create_v2_app
from app.v2.drawing_sheets import DIGESTS
from app.v2.seed import seed_golden_cases

PROJECT = {"project_id": "PRJ-SQ01"}
BASE = "/v1/device"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    app = create_v2_app(f"sqlite:///{(tmp_path / 'temporary.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def _add(c, key, **fields):
    payload = {**PROJECT, "key": key, "value": solver.EXAMPLE[key], "unit": solver.UNITS[key],
               "source_kind": "assumption", "source_ref": "Synthetic unit test", **fields}
    res = c.post(f"{BASE}/parameters", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _upload_layout(c, root):
    lib = gdstk.Library()
    top = lib.new_cell("TOP")
    island = lib.new_cell("ISLAND")
    island.add(gdstk.rectangle((0, 0), (50, 100), layer=7, datatype=1))
    top.add(gdstk.Reference(island, (150, -50)))
    path = root / "fixture.gds"
    lib.write_gds(str(path))
    d = c.post("/v1/design-deliveries", json={**PROJECT, "object_id": "OBJ-CHIP", "name": "fixture"})
    assert d.status_code == 201
    r = c.post(f"/v1/design-deliveries/{d.json()['id']}/revisions",
               data={"external_revision": "test", "units": "um", "topcell": "TOP"},
               files={"files": (path.name, path.read_bytes(), "application/octet-stream")})
    assert r.status_code == 201, r.text
    info = c.get(BASE, params=PROJECT).json()["layouts"][0]
    region = {**PROJECT, "file_id": info["file_id"], "cell": "ISLAND", "layer": 7, "datatype": 1}
    preview = c.get(f"{BASE}/layout-preview", params=region).json()
    assert preview["polygon_count"] == 1 and preview["unit"] == "µm"
    binding = c.post(f"{BASE}/bindings", json={**region, "object_id": "OBJ-Q1"})
    assert binding.status_code == 201, binding.text
    return binding.json()


def _book(c, monkeypatch):
    stream = io.BytesIO()
    canvas = Canvas(stream, pagesize=(120, 120))
    for n in range(11):
        canvas.drawString(5, 60, f"SYNTHETIC {n + 1}")
        canvas.showPage()
    canvas.save()
    drawing = c.post("/v1/drawings", json={
        **PROJECT, "number": "SQ01-MEAS-PDF", "title": "Fixture",
        "object_id": "OBJ-ACQ", "kind": "measurement_diagram",
    }).json()
    rev = c.post(f"/v1/drawings/{drawing['id']}/revisions", data={"source_revision": "test"},
                 files={"file": ("fixture.pdf", stream.getvalue(), "application/pdf")}).json()
    monkeypatch.setitem(DIGESTS, "SQ01-MEAS-PDF", rev["artifact_sha"])
    return rev


def _run(c, ids, mode="save"):
    return c.post(f"{BASE}/simulate", json={**PROJECT, "mode": mode, "value_ids": ids})


def test_trace_and_spectroscopy_chain(client, monkeypatch):
    c = client
    _book(c, monkeypatch)
    url = BASE + "/trace"
    def trace(oid="OBJ-Q1"):
        response = c.get(url, params={**PROJECT, "object_id": oid})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data.pop("sha256") == solver.digest(data)
        return data

    assert c.get(url, params={**PROJECT, "object_id": "OBJ-NOT-HERE"}).status_code == 422
    assert c.get(url, params={"project_id": "OTHER", "object_id": "OBJ-Q1"}).status_code == 422
    initial = trace()
    assert not initial["measurements"] and not initial["runs"]
    assert initial["trace"]["next_stage"] == "parameters"
    assert [s["page"] for s in initial["sheets"]] == list(range(4, 12))
    ids = {k: _add(c, k) for k in solver.REQUIRED}
    assert trace()["trace"]["next_stage"] == "simulation"
    run = _run(c, ids).json()
    assert trace("OBJ-R1")["runs"] == []
    assert trace("OBJ-JJA")["runs"][0]["id"] == run["id"]
    assert set(trace()["runs"][0]["value_ids"]) == set(ids.values())
    header = """# object_id=OBJ-Q1
# sample_serial=SQ01-A01-001
# kind=spectroscopy
# temperature_k=0.018
# reference_plane=QPU input
# power_dbm=-112
# flux_phi0=0.1
# measured_at=2026-12-13T09:00:00+08:00
frequency_ghz,amplitude
5.64,1
5.65,0.5
5.66,1
"""
    def submit(raw, **kwargs):
        fields = {**PROJECT, "sample_id": "SMP-SQ01-A01", "run_id": run["id"], **kwargs}
        return c.post(BASE+"/spectroscopy", data=fields, files={"file": ("fixture.csv", raw.encode())})

    for broken in (header.replace("0.018", "NaN"), header.replace("+08:00", ""),
                   header.replace("5.66,1", "5.64,0.82"), header.replace("5.66,1", "5.66,"),
                   header.replace("SQ01-A01-001", "OTHER"), header.replace("0.018", "0"),
                   header.replace("5.65,0.5", "5.65,0.5,3"), "# synthetic=true\n" + header,
                   header.replace("flux_phi0=0.1", "temp=1"), "# object_id=OBJ-Q1\n" + header):
        assert submit(broken).status_code == 422
    assert submit(header, run_id="missing").status_code == 422
    assert not trace()["measurements"]
    res = submit(header)
    assert res.status_code == 201, res.text
    mid = res.json()["measurement_id"]
    assert submit(header).status_code == 422
    measured = trace()["measurements"]
    assert len(measured) == 1 and measured[0]["simulation_run_id"] == run["id"]
    assert measured[0]["conditions"][0]["value"] == 0.1
    assert measured[0]["sha256"] == res.json()["raw_sha256"]
    fit = c.post(f"/v1/measurement-runs/{mid}/fits", json={
        "model_kind": "spectroscopy", "parameters": {"f01": 5650}, "units": {"f01": "MHz"},
    })
    assert fit.status_code == 201, fit.text
    fid = fit.json()["id"]
    args = {**PROJECT, "run_id": run["id"], "measurement_id": mid, "fit_id": fid}
    def compare():
        response = c.get(BASE+"/comparison", params=args)
        assert response.status_code == 200, response.text
        return response.json()
    assert compare()["status"] == "blocked"
    assert c.post(f"/v1/fit-results/{fid}/review", json={"decision": "accept", "note": "test"}).status_code == 201
    data = compare()
    assert data["status"] == "exploratory" and data["replay_verified"]
    assert data["delta_mhz"] == pytest.approx(5650 - run["result"]["f01_ghz"] * 1000)
    assert trace()["measurements"][0]["fits"][0]["status"] == "verified"
    assert trace("OBJ-JJA")["measurements"] == []
    c.app.state.storage.path_for(measured[0]["sha256"]).write_bytes(b"tamper")
    assert compare()["status"] == "blocked" and not trace()["measurements"]
    assert c.post(f"{BASE}/parameters/{ids['ic1_na']}/review", json={
        **PROJECT, "status": "rejected", "note": "fixture invalidated"}).status_code == 200
    assert submit(header.replace("5.65,0.5", "5.65,0.4")).status_code == 422
    assert trace()["runs"][0]["stale"]


def test_spectroscopy_role(client, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "read": {"principal_id": "viewer", "roles": ["reviewer"]},
    }))
    r = client.post(BASE + "/spectroscopy", data={**PROJECT, "sample_id": "s", "run_id": "r"},
                    files={"file": ("x.csv", b"123")}, headers={"Authorization": "Bearer read"})
    assert r.status_code == 403


def test_no_implicit_inputs_or_writes(client):
    c = client
    info = c.get(BASE, params=PROJECT).json()
    assert len(info["objects"]) == len(info["parameters"]) == 6
    assert not info["layouts"] and not info["runs"] and not info["measurements"]
    assert c.get(BASE, params={"project_id": "PRJ-OTHER"}).status_code == 422
    assert _run(c, {}).status_code == 422
    assert _run(c, {"ic1_na": "fake"}, "demo").status_code == 422
    assert _run(c, {}, "demo").json()["result"]["f01_ghz"] == pytest.approx(5.6437021263)
    assert not any(p["values"] for p in c.get(BASE, params=PROJECT).json()["parameters"])
    ids = {key: _add(c, key) for key in solver.REQUIRED}
    assert _run(c, {**ids, "ic2_na": ids["ic1_na"]}).status_code == 422
    assert _run(c, {**ids, "fr_ghz": _add(c, "fr_ghz")}).status_code == 422
    assert _run(c, ids, "preview").json()["result"]["readout"] is None
    assert not c.get(BASE, params=PROJECT).json()["runs"]
    assert c.get(f"{BASE}/runs/unknown", params=PROJECT).status_code == 404


def test_layout_sheet_parameter_run_and_historical_evidence(client, tmp_path, monkeypatch):
    c = client
    book = _book(c, monkeypatch)
    dwg_no = "SQ01-JJ-CRYO-BLOCK"
    drawing = c.post("/v1/drawings", json={
        **PROJECT, "number": dwg_no, "title": "Fixture", "object_id": "OBJ-JJA",
        "kind": "measurement_diagram",
    }).json()
    cad = c.post(f"/v1/drawings/{drawing['id']}/revisions", data={"source_revision": "fixture"},
                 files={"file": ("fixture.dwg", b"AC1014", "application/octet-stream")}).json()
    monkeypatch.setitem(DIGESTS, dwg_no, cad["artifact_sha"])
    loc = _upload_layout(c, tmp_path)
    ids = {k: _add(c, k) for k in ("ic2_na", "flux_phi0", "fr_ghz", "g_mhz")}
    ids["ic1_na"] = _add(c, "ic1_na", value="0.020", unit="uA", source_kind="drawing",
                         source_id=book["id"], page=1)
    ids["capacitance_ff"] = _add(c, "capacitance_ff", source_kind="layout", source_id=loc["edge_id"])
    preview = _run(c, ids, "preview").json()
    res = _run(c, ids)
    assert res.status_code == 200, res.text
    saved = res.json()
    assert preview["input_sha256"] == saved["input_sha256"] and saved["id"]
    assert saved["inputs"] == solver.EXAMPLE
    assert saved["result"]["readout"]["chi_mhz"] == pytest.approx(-0.9207456657)
    snapshot = saved["snapshot"]
    assert snapshot["layouts"][0]["sha256"] == loc["sha256"]
    assert snapshot["book"]["sha256"] == book["artifact_sha"]
    assert snapshot["sheets"][0]["related"][0]["sha256"] == cad["artifact_sha"]
    assert {s["page"] for s in snapshot["sheets"]} == {1, 2, 3, 10, 11}
    assert snapshot["parameters"][0]["original_value"] == "0.020"
    run_id = saved["id"]
    path = f"{BASE}/runs/{run_id}"
    record = c.get(path, params=PROJECT).json()
    assert record["calibration_status"] == "uncalibrated" and not record["stale"]
    assert solver.replay(record)["f01_ghz"] == pytest.approx(saved["result"]["f01_ghz"])
    assert c.get(f"/v1/simulation-runs/{run_id}").json()["kind"] == "device_chain"
    with c.app.state.sessions() as db:
        assert db.get(m.SimulationRun, run_id).contract_revision_id
        assert len(db.scalars(select(m.RunOutput).where(m.RunOutput.run_id == run_id)).all()) == 6
        assert db.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id == run_id)).items == [snapshot]
        expected = {"design_delivery", "drawing", "object", "parameter_value", "model_contract",
                    "requirement", "parameter"}
        assert set(db.scalars(select(m.ProvenanceEdge.input_type).where(m.ProvenanceEdge.output_id == run_id))) == expected
        assert set(db.scalars(select(m.DependencyEdge.source_type).where(m.DependencyEdge.target_id == run_id))) == expected
        assert db.scalar(select(m.AuditEvent).where(m.AuditEvent.entity_id == run_id)).action == "simulate_device"
    corrupt = deepcopy(record)
    corrupt["snapshot"]["parameters"][0]["page"] = 2
    with pytest.raises(ValueError, match="摘要"):
        solver.replay(corrupt)
    corrupt = deepcopy(record)
    corrupt["result"]["readout"]["chi_mhz"] *= -1
    with pytest.raises(ValueError, match="复算不一致"):
        solver.replay(corrupt)
    review = c.post(f"{BASE}/parameters/{ids['ic2_na']}/review",
                    json={**PROJECT, "status": "confirmed", "note": "Checked test units"})
    assert review.status_code == 200 and review.json()["source_kind"] == "assumption"
    assert c.get(path, params=PROJECT).json()["stale"]
    updated = _run(c, ids).json()
    assert updated["input_sha256"] != saved["input_sha256"]
    assert c.delete(f"{BASE}/bindings/OBJ-Q1", params=PROJECT).json()["retired"] == 1
    stale = c.get(path, params=PROJECT).json()
    assert stale["snapshot"] == snapshot
    assert any("版图" in reason for reason in stale["stale_reasons"])
    assert _run(c, ids).status_code == 422
    assert solver.replay(stale)["readout"]["chi_mhz"] == saved["result"]["readout"]["chi_mhz"]
    c.app.state.storage.path_for(cad["artifact_sha"]).write_bytes(b"changed drawing")
    assert any("CAD" in reason for reason in c.get(path, params=PROJECT).json()["stale_reasons"])


def test_conditions_are_archived_as_context_not_solver_inputs(client):
    ids = {k: _add(client, k) for k in solver.REQUIRED}
    saved = _run(client, ids).json()
    assert saved["inputs"]["flux_phi0"] == 0.1
    q1 = next(o for o in saved["snapshot"]["objects"] if o["id"] == "OBJ-Q1")
    freq = next(r for r in q1["requirements"] if r["id"] == "REQ-SQ01-F01")
    assert freq["condition"]["flux_phi0"] == 0.5
    assert any("工作点" in warning for warning in saved["warnings"])
    with client.app.state.sessions() as db:
        rev = db.get(m.RequirementRevision, freq["revision_id"])
        rev.condition = {"flux_phi0": 0.1}
        db.commit()
    record = client.get(f"{BASE}/runs/{saved['id']}", params=PROJECT).json()
    assert record["snapshot"] == saved["snapshot"]
    assert any("适用条件变更" in reason for reason in record["stale_reasons"])


def test_authorization_and_rejection(client, monkeypatch):
    c = client
    ids = {k: _add(c, k) for k in solver.REQUIRED}
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "review": {"principal_id": "USR-TEST-R", "roles": ["reviewer"]},
        "sim": {"principal_id": "USR-TEST-S", "roles": ["sim_engineer"]},
    }))
    assert c.get(BASE, params=PROJECT).status_code == 401
    c.headers["Authorization"] = "Bearer review"
    assert _run(c, ids).status_code == 403
    path = f"{BASE}/parameters/{ids['ic1_na']}/review"
    payload = {**PROJECT, "status": "rejected", "note": "Reject fixture"}
    assert c.post(path, json=payload).status_code == 200
    assert c.post(path, json=payload).status_code == 422
    c.headers["Authorization"] = "Bearer sim"
    assert c.post(path, json=payload).status_code == 403
    assert _run(c, ids).status_code == 422
    assert not c.get(BASE, params=PROJECT).json()["runs"]


def test_mismatched_measurement_samples():
    items = [
        {"id": key, "key": key, "unit": solver.UNITS[key], "source_kind": "measurement",
         "status": "confirmed", "dictionary_status": "confirmed", "stale": False, "sample_id": key}
        for key in solver.REQUIRED
    ]
    with pytest.raises(ValueError, match="不同样品"):
        device_chain._selected({"parameters": [{"values": items}]}, {key: key for key in solver.REQUIRED})


def test_dispersive_guard():
    result = solver.solve(solver.EXAMPLE)
    for freq in (result["f01_ghz"], result["f12_ghz"]):
        res = solver.solve({**solver.EXAMPLE, "fr_ghz": freq})
        assert res["warnings"] and res["readout"]["chi_mhz"] is None
    assert solver.solve({**solver.EXAMPLE, "g_mhz": 0})["readout"]["chi_mhz"] == 0
    with pytest.raises(ValueError):
        solver.solve({**solver.EXAMPLE, "fr_ghz": math.inf})
