"""Exercise the actual submission, replay, approval and supersession paths in a disposable DB."""
from copy import deepcopy
import json
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient

from app.v2 import device_solver as solver, models as m, impact
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from test_field_api import _delivery

P = {"project_id": "PRJ-SQ01"}
BASE = "/v1/device"
ST = BASE + "/studies"
AUTH = {"Authorization": "Bearer second"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "owner": {"principal_id":"designer", "roles":["admin"]},
        "second": {"principal_id":"reviewer", "roles":["reviewer"]},
        "test-reader": {"principal_id":"reader", "roles":["reviewer"]},
    }))
    app = create_v2_app(f"sqlite:///{(tmp_path / 'isolated.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as s:
        seed_golden_cases(s)
    with TestClient(app, headers={"Authorization":"Bearer owner"}) as c:
        yield c
    app.state.engine.dispose()


def setup(c, root, verified=True):
    settings = c.get(BASE, params=P).json()["field_defaults"]
    settings["geometry"] = _delivery(c, root)
    if verified:
        with c.app.state.sessions() as session:
            f = session.get(m.DeliveryFile, settings["geometry"]["file_id"])
            rev = session.get(m.DesignDeliveryRevision, f.delivery_revision_id)
            delivery = session.get(m.DesignDelivery, rev.delivery_id)
            rev.status = delivery.status = "verified"  # synthetic reviewed fixture, no real delivery
            delivery.current_revision_id, delivery.candidate_revision_id = rev.id, None
            session.commit()
    return {**P, **settings, "grid":256}


def post(c, url, body, status=200, **opts):
    r = c.post(url, json={**P, **body}, **opts)
    assert r.status_code == status, r.text[:500]
    return r.json()


def save(c, config, kind="field"):
    doc = post(c, BASE + "/" + kind, config)
    controls = {"request":config,"sha256":doc["sha256"]}
    item = post(c, ST, controls)
    assert item["created"]
    assert c.get(ST+"/"+item["id"],params=P).json() == doc
    return doc, item["id"]


def test_snapshot_candidate_and_corruption(client, tmp_path):
    c = client
    config = setup(c, tmp_path, False)
    doc, identifier = save(c, config)
    body = {"sha256":doc["sha256"]}
    assert not post(c, ST, {**body,"request":config})["created"]
    post(c, ST, {**body,"request":config},403,headers=AUTH)
    post(c, ST, {"sha256":"a"*64,"request":config},422)
    post(c, ST+"/"+identifier+"/adopt", {"sha256":"a"*64},422)
    value = post(c, ST+"/"+identifier+"/adopt",body,201)
    assert value["value"] == doc["energy"]["capacitance_ff"]
    assert value["field_blockers"] and value["status"]=="candidate"
    post(c, ST+"/"+identifier+"/adopt",body,422)
    post(c, BASE+"/parameters/"+value["id"]+"/review", {"status":"confirmed","note":"test"},422,headers=AUTH)
    c.app.state.storage.path_for(value["sha256"]).write_bytes(b"invalid")
    assert c.get(ST+"/"+identifier,params=P).status_code==422
    assert c.get(ST,params=P).json()["items"][0]["stale_reasons"]
    assert next(p for p in c.get(BASE,params=P).json()["parameters"] if p["key"]=="capacitance_ff")["values"][0]["stale"]


def test_design_link_contrast(client, tmp_path, monkeypatch):
    c = client
    config = setup(c, tmp_path)
    doc, identifier = save(c, config)
    defaults = c.get(BASE, params=P).json()["design_defaults"]
    design = {**P,"mode":"manual","inputs":doc["energy"]["inputs"],"scans":defaults["scans"],
              "field_reference_sha256":doc["sha256"]}
    _, d = save(c, design, "design")
    assert next(i for i in c.get(ST,params=P).json()["items"] if i["id"]==d)["field_id"] == identifier
    wrong = deepcopy(design)
    wrong["inputs"]["ic1_na"] += 1
    altered = post(c, BASE+"/design",wrong)
    post(c, ST, {"sha256":altered["sha256"],"request":wrong},422)
    config["circuit"]["ic1_na"] += 1
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise AssertionError("unexpected new field solve")
        patch.setattr("app.v2.field_solver.solve", fail)
        body={"sha256":doc["sha256"],"circuit":config["circuit"]}
        preview=post(c, ST+"/"+identifier+"/circuit", body)
        post(c,ST+"/"+identifier+"/circuit",{**body,"grid":768},422)
        post(c,ST+"/"+identifier+"/circuit",{**body,"sha256":"0"*64},422)
    other_doc, other = save(c, config)
    assert preview["sha256"]==other_doc["sha256"]
    diff = c.get(ST+"/diff",params={**P,"before":identifier,"after":other}).json()
    assert diff["recompute"]==["能谱"]
    assert diff["before"]["CΣ (fF)"] == diff["after"]["CΣ (fF)"]


def test_adopt_approve_simulate_and_replace(client, tmp_path):
    c=client
    config=setup(c,tmp_path)
    doc, fid = save(c,config)
    value = post(c, ST+"/"+fid+"/adopt",{"sha256":doc["sha256"]},201)
    assert not value["field_blockers"], (value["field_blockers"],doc["mesh"]["delta_mutual_percent"])
    url=BASE+"/parameters/"+value["id"]+"/review"
    approve={"status":"confirmed","note":"two-grid check"}
    assert "独立" in post(c,url,approve,422)["detail"]
    post(c,url,approve,headers=AUTH)
    ids={"capacitance_ff":value["id"]}
    for key, x in doc["energy"]["inputs"].items():
        if key not in ids:
            ids[key]=post(c,BASE+"/parameters", {"key":key,"value":x,"unit":solver.UNITS[key],
                          "source_kind":"assumption","source_ref":"fixture"},201)["id"]
    sim=post(c,BASE+"/simulate",{"mode":"save","value_ids":ids})
    assert sim["result"]["f01_ghz"]==pytest.approx(doc["energy"]["spectrum"]["f01_ghz"])
    with c.app.state.sessions() as s:
        s.add(m.ChangeRequest(id="CR-FIELD",project_id=P["project_id"],change_type="design_delivery",
            entity_type="design_delivery",entity_id=doc["geometry"]["delivery_id"],scope="geometry",
            reason="fixture",created_by="designer"))
        s.flush()
        report=impact.calculate_impact(s,"CR-FIELD",{"geometry":"changed"},created_by="designer")
        s.flush()
        paths={i.target_id:i for i in s.scalars(select(m.ImpactItem).where(m.ImpactItem.assessment_id==report.id))}
        assert paths[sim["id"]].causal_path[1:]==[fid,value["id"],sim["id"]]
    config["circuit"]["junction_ff"] = 2.5
    newdoc, other = save(c,config)
    next_value=post(c,ST+"/"+other+"/adopt",{"sha256":newdoc["sha256"]},201)
    url=BASE+"/parameters/"+next_value["id"]+"/review"
    post(c,url,approve,422,headers=AUTH)
    post(c,url,{**approve,"replaces":value["id"]},headers=AUTH)
    assert c.get(BASE+"/runs/"+sim["id"],params=P).json()["stale"]
    retract={"sha256":newdoc["sha256"], "note":"fixture withdrawal"}
    post(c, ST+"/"+other+"/withdraw", retract, 422)
    post(c, ST+"/"+other+"/withdraw", retract, headers=AUTH)
    post(c, ST+"/"+other+"/withdraw", retract, 422, headers=AUTH)
    config["circuit"]["junction_ff"] = 3
    fresh, later = save(c,config)
    new_value=post(c,ST+"/"+later+"/adopt",{"sha256":fresh["sha256"]},201)
    post(c,BASE+"/parameters/"+new_value["id"]+"/review",approve,headers=AUTH)
    items=c.get(ST,params=P).json()["items"]
    assert next(r for r in items if r["id"]==other)["adoption"]["withdrawal"]["note"]=="fixture withdrawal"
    post(c,BASE+"/simulate",{"mode":"save","value_ids":ids},422)
    with c.app.state.sessions() as s:
        s.get(m.DesignDelivery,doc["geometry"]["delivery_id"]).status="superseded"
        s.commit()
    assert all(r["stale_reasons"] for r in c.get(ST,params=P).json()["items"])
    assert c.get(ST+"/"+fid,params=P).json()==doc
