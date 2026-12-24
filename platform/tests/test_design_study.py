"""No engineering originals or users' database. All examples use a temporary store."""
from copy import deepcopy
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.v2 import design_analysis as phys, design_study as study, device_solver as solver
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from scripts.check_qubit_design import check


PROJECT = {"project_id": "PRJ-SQ01"}
URL = "/v1/device"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    root = tmp_path_factory.mktemp("study")
    app = create_v2_app(f"sqlite:///{(root/'study.db').as_posix()}", data_dir=root)
    with app.state.sessions() as db:
        seed_golden_cases(db)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


@pytest.fixture(autouse=True)
def auth(monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")


def example(c):
    defaults = c.get(URL, params=PROJECT).json()["design_defaults"]
    return {**PROJECT, "mode": "example", "scans": defaults["scans"], "design": defaults["design"]}


def submit(c, payload):
    r = c.post(URL+"/design", json=payload)
    assert r.status_code == 200, r.text
    assert r.headers.get("cache-control") == "no-store"
    body = r.json()
    assert body.pop("sha256") == solver.digest(body)
    return body


def test_complete_study_is_read_only(client):
    before = client.get(URL, params=PROJECT).json()
    payload = example(client)
    d = submit(client, payload)
    assert d["inputs"] == phys.EXAMPLE and d["mode"] == "example" and not d["parameters"]
    assert d["baseline"]["f01_ghz"] == pytest.approx(5.64370212633)
    assert d["requirement"]["condition"]["flux_phi0"] == .5
    assert d["design"]["source"] == "project"
    assert sum(map(len, d["scans"].values())) == 414
    for k, points in d["scans"].items():
        axis = payload["scans"][k]
        assert (points[0]["x"], points[-1]["x"], len(points)) == (axis["start"], axis["stop"], axis["points"])
        for p in (points[0], points[len(points)//2], points[-1]):
            reference = solver.solve({**phys.EXAMPLE, k: p["x"]})
            assert p["f01_ghz"] == pytest.approx(reference["f01_ghz"], abs=1e-8)
            assert p["e02_ghz"] == pytest.approx(reference["f01_ghz"]+reference["f12_ghz"])
            assert p["anharmonicity_mhz"] == pytest.approx(reference["anharmonicity_mhz"], abs=1e-6)
    assert d["scans"]["capacitance_ff"][0]["f01_ghz"] > d["scans"]["capacitance_ff"][-1]["f01_ghz"]
    assert d["sensitivity"][0]["key"] == "capacitance_ff"
    inv = d["inverse"]
    assert inv["status"] == "feasible" and inv["candidates"][0]["robust"]
    for p in inv["candidates"]:
        assert p["inputs"]["flux_phi0"] == .5 and p["verified"]
        assert 4 <= p["result"]["f01_ghz"] <= 6
    report = {**d, "sha256": solver.digest(d)}
    assert check(report)["scan_points"] == 414
    report["scans"]["ic1_na"][0]["f01_ghz"] += .1
    with pytest.raises(ValueError, match="SHA-256"):
        check(report)
    report["sha256"] = solver.digest(d)
    with pytest.raises(ValueError, match="f01_ghz"):
        check(report)
    assert before == client.get(URL, params=PROJECT).json()


@pytest.mark.parametrize("flux", [-1., -.5, -.22, 0., .25, .5, 1.])
def test_current_exchange_flux_symmetry_and_degenerate_limit(flux):
    point = {**phys.EXAMPLE, "flux_phi0": flux}
    r = phys.spectrum(point)
    assert phys.spectrum({**point, "ic1_na": 18., "ic2_na": 20.}) == pytest.approx(r)
    assert phys.spectrum({**point, "flux_phi0": -flux}) == pytest.approx(r)
    periodic = flux + 1 if flux < 0 else flux - 1
    assert phys.spectrum({**point, "flux_phi0": periodic}) == pytest.approx(r)
    equal = {**point, "ic2_na": 20.}
    other = phys.spectrum(equal)
    phys.check_solver(equal, other)
    if abs(flux) == .5:
        assert other["ej_eff_ghz"] == pytest.approx(0., abs=1e-10)
        assert other["f12_ghz"] == pytest.approx(0., abs=1e-10)


def test_no_mutation_or_spurious_derivatives_at_boundaries(client):
    body = example(client)
    body.update(mode="manual", inputs={**phys.EXAMPLE, "ic1_na": .01, "capacitance_ff": 1000., "flux_phi0": 0.},
                design=None)
    d = submit(client, body)
    assert d["inverse"] is None and d["inputs"] == body["inputs"]
    rows = {r["key"]: r for r in d["sensitivity"]}
    assert rows["ic1_na"]["scheme"] == "forward" and rows["ic1_na"]["minus"] is None
    assert rows["capacitance_ff"]["scheme"] == "backward" and rows["capacitance_ff"]["plus"] is None
    assert rows["flux_phi0"]["df01_mhz_per_unit"] == pytest.approx(0., abs=1e-6)
    assert rows["flux_phi0"]["max_df01_mhz"] > 0


def test_study_uses_reviewed_ids_and_rejects_revoked_sources(client):
    ids = {}
    for key, value in phys.EXAMPLE.items():
        res = client.post(URL+"/parameters", json={
            **PROJECT, "key": key, "unit": solver.UNITS[key], "value": value,
            "source_kind": "assumption", "source_ref": "explicit fixture",
        })
        assert res.status_code == 201, res.text
        ids[key] = res.json()["id"]
    body = {**example(client), "mode": "records", "value_ids": ids, "design": None}
    data = submit(client, body)
    assert {v["key"]:v["id"] for v in data["parameters"]} == ids
    assert data["inputs"] == phys.EXAMPLE and any("假设" in w for w in data["warnings"])
    assert client.post(URL+"/parameters/"+ids["ic1_na"]+"/review",
                       json={**PROJECT, "status": "rejected", "note": "fixture"}).status_code == 200
    assert client.post(URL+"/design", json=body).status_code == 422


def test_input_validation_and_project_binding(client):
    valid = example(client)
    for a, b, value in (
            ("ic1_na", "points", True), ("ic1_na","points",2), ("capacitance_ff", "points",302),
            ("flux_phi0","start",-1.01), ("ic1_na","stop",5.), ("ic2_na","start","3.0")):
        payload = deepcopy(valid)
        payload["scans"][a][b] = value
        with pytest.raises(ValidationError):
            study.Study(**payload)
    for section, key, value in (
            ("targets","f01_ghz",[3.,6.]), ("bounds","flux_phi0",[.1,.1]),
            ("bounds","ic2_na",[22,2]), ("targets","anharmonicity_mhz",[-200,-400]),
            ("tolerances","capacitance_ff",0)):
        payload = deepcopy(valid)
        payload["design"][section][key] = value
        assert client.post(URL+"/design", json=payload).status_code == 422
    assert client.post(URL+"/design", json={**valid, "inputs":phys.EXAMPLE}).status_code == 422
    assert client.post(URL+"/design", json={**valid, "project_id":"OTHER"}).status_code == 422
    payload = deepcopy(valid)
    payload["design"]["requirement_revision_id"] = "STALE"
    assert client.post(URL+"/design", json=payload).status_code == 422
    assert study.defaults({"objects":[]})["design"]["source"] == "custom"


def test_unattainable_custom_target_and_read_permission(client, monkeypatch):
    body = example(client)
    body["design"].update(source="custom", requirement_revision_id=None,
                          bounds={key:[x,x] for key,x in phys.EXAMPLE.items()})
    body["design"]["targets"].update(f01_ghz=[40,41], anharmonicity_mhz=None)
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED","1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS",json.dumps({"readonly":{"principal_id":"A","roles":["reviewer"]}}))
    assert client.post(URL+"/design", json=body).status_code == 401
    r = client.post(URL+"/design", json=body, headers={"Authorization":"Bearer readonly"})
    assert r.status_code == 200, r.text
    inv = r.json()["inverse"]
    assert inv["status"] == "not_found"
    assert inv["candidates"][0]["violations"] and not inv["candidates"][0]["feasible"]
