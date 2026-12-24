"""End-to-end server review → verified model → derived CAD → immutable run."""
from copy import deepcopy
from hashlib import sha256
import io
import json

import ezdxf
import pytest
from sqlalchemy import select

from app.v2 import circuit_bridge, circuit_model, draft_topology, models as m
from test_circuit_model import graph, _select
from test_drawing_analysis import upload, post
from test_drawing_drafts import client, counts, EDITOR, PEER, REVIEWER, TESTER
from test_drawing_markups import _identify, _source, BASE
from test_dwg_station import case, review_case, _squid, _revise


def _cad(remove=None):
    doc = ezdxf.new("R2013")
    ms = doc.modelspace()
    def line(a, b):
        return ms.add_line(a, b).dxf.handle
    for y in (20,120):
        bar = line((40,y), (160,y))
    for y in (67,73):
        line((28,y),(52,y))
    ms.add_text("CJ", height=4).set_placement((56,70))
    line((40,20),(40,67))
    line((40,120),(40,73))
    for x, name in ((100,"J1"),(160,"J2")):
        pts = [(x-10,60),(x+10,60),(x+10,80),(x-10,80)]
        for a,b in zip(pts, pts[1:]+pts[:1]):
            line(a,b)
        line(pts[0],pts[2])
        if remove != "diagonal":
            line(pts[1],pts[3])
        if remove != "tag":
            label = ms.add_text(name, height=4).set_placement((x+16,70)).dxf.handle
        line((x,20), (x,60))
        line((x,120),(x,80))
    buf=io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode(), (label if remove != "tag" else None), bar


def _solve(source, review):
    candidate, = review["discovery"]["candidates"]
    selection = dict(candidate_id=candidate["id"], confirmed=True, origin="example",
                     parameters={f["key"]:f["example"] for f in candidate["fields"]})
    return dict(source, review_id=review["review_id"], reviewed=True, selection=selection)


def _review(client):
    data, label, bar = _cad()
    src = upload(client,data,"circuit.dxf")
    review = post(client,"circuit-review",src)
    assert review["mode"] == "source" and not review["diff"]
    return src, _solve(src,review)


def _archive(client, src, payload):
    before = counts(client)
    solved = post(client,"circuit-simulate",payload)
    assert len(solved["model"]["curve"]["points"]) >= 201
    assert solved["model"]["metrics"][0]["value"] == pytest.approx(5.643702, abs=1e-6)
    checked = dict(payload,model_sha256=solved["model_sha256"])
    response = client.post(BASE+"/circuit-dxf",headers=EDITOR,json=checked)
    assert response.status_code == 200, response.text[:200]
    assert sha256(response.content).hexdigest() == response.headers["X-DXF-SHA256"]
    graph = draft_topology.analyze(response.content,"dxf")
    assert sorted(graph["parallel_groups"][0]["labels"]) == sorted(solved["model"]["candidate"]["labels"])
    assert counts(client) == before
    saved = post(client,"circuit-archive",checked)
    assert saved["created"]
    assert post(client,"circuit-archive",checked) == dict(saved, created=False)
    after = counts(client)
    for identity in (m.Drawing, m.DrawingRevision, m.DrawingRelease):
        assert after[identity] == before[identity]
    assert after[m.SimulationRun] == before[m.SimulationRun] + 1
    with client.app.state.sessions() as db:
        run = db.get(m.SimulationRun, saved["id"])
        assert run.kind == "drawing_subcircuit" and run.calibration_status == "uncalibrated"
        assert run.object_id == saved["object_id"] == "OBJ-WAVE"
        origins = db.scalars(select(m.ProvenanceEdge).where(m.ProvenanceEdge.output_id == run.id)).all()
        assert {e.input_id for e in origins} == {src["revision_id"], "OBJ-WAVE"}
        assert len(db.scalars(select(m.DependencyEdge).where(m.DependencyEdge.target_id == run.id)).all()) == 2
    url = BASE + "/circuit-archives"
    items = client.get(url,params=src,headers=PEER).json()["items"]
    assert len(items) == 1 and items[0]["sha256"] == saved["sha256"]
    assert not client.get(url,params=dict(src,page=2),headers=EDITOR).json()["items"]
    doc = url+"/"+saved["id"]
    original = client.get(doc,headers=PEER,params=src)
    assert original.status_code == 200 and sha256(original.content).hexdigest() == saved["sha256"]
    content = original.json()
    assert "review_id" not in content and content["model"] == solved["model"]
    vector = client.get(doc+"/vector",headers=PEER,params=src)
    assert vector.status_code == 200 and sha256(vector.content).hexdigest() == solved["vector_sha256"]
    assert draft_topology.analyze(vector.content,"dxf") == content["result"]
    assert client.get(doc,headers=EDITOR,params=dict(src,project_id="OTHER")).status_code in (403,404)
    return saved, doc, content


def test_review_archive_replay_and_artifact_integrity(client):
    src, payload = _review(client)
    saved, url, content = _archive(client, src,payload)
    client.app.state.storage.path_for(saved["sha256"]).write_bytes(b"broken")
    assert client.get(url,headers=EDITOR,params=src).status_code == 409


def test_review_denies_substitution_and_expired_review(client):
    src, payload = _review(client)
    post(client,"circuit-review",src,403,REVIEWER)
    post(client,"circuit-simulate",payload,410,PEER)
    post(client,"circuit-simulate",dict(payload,reviewed=False),422)
    post(client,"circuit-simulate",dict(payload,fingerprint="0"*64),409)
    post(client,"circuit-simulate",dict(payload,graph={}),422)
    post(client,"circuit-simulate",dict(payload,selection=dict(payload["selection"],candidate_id="x")),422)
    unrelated = _identify(client, _source(client,_cad()[0],"other.dxf","OTHER"))
    post(client,"circuit-simulate",dict(payload,**unrelated),409)
    for action in ("circuit-archive","circuit-dxf"):
        post(client,action,dict(payload,model_sha256="0"*64),409)
    client.app.state.circuit_reviews.clear()
    post(client,"circuit-simulate",payload,410)


def test_stale_object_and_source_guard(client):
    src, payload = _review(client)
    with client.app.state.sessions() as db:
        db.get(m.Object,"OBJ-WAVE").current_revision_id = None
        db.commit()
    post(client,"circuit-simulate",payload,409)


def test_actual_entity_change_and_disconnected_branch(client):
    data, label, bar = _cad()
    src = upload(client,data,"circuit.dxf")
    old = post(client,"circuit-review",src)
    preview = post(client,"entity-preview",dict(src,handle=label,action="text",text="J3"))
    check = dict(src,preview_id=preview["preview_id"])
    post(client,"circuit-review",check,410,PEER)
    review = post(client,"circuit-review",check)
    assert review["mode"] == "preview" and review["candidate_sha256"] == preview["sha256"]
    assert review["before"] == old["result"] and review["diff"]["changed"]
    assert any("J3" in change for change in review["diff"]["added"])
    payload = _solve(src,review)
    post(client,"circuit-simulate",dict(payload,selection=_solve(src,old)["selection"]),422)
    _, doc, report = _archive(client,src,payload)
    client.app.state.storage.path_for(report["files"]["candidate.dxf"]).write_bytes(b"changed")
    assert client.get(doc,headers=EDITOR,params=src).status_code == 409
    opened = post(client,"entity-preview",dict(src,handle=bar,action="move",dx=0,dy=6))
    unsafe = post(client,"circuit-review",dict(src,preview_id=opened["preview_id"]))
    assert unsafe["diff"]["changed"] and not unsafe["discovery"]["candidates"]
    post(client,"circuit-simulate",dict(payload,review_id=unsafe["review_id"]),422)


def _station(client, case, source, code=200, headers=EDITOR, replace=None):
    files = dict(task=("job.json",case.task.read_bytes()), candidate=("candidate.dwg",case.output.read_bytes()),
                 review=("candidate.dwg.review.json",case.report.read_bytes()))
    response = client.post(BASE+"/station-return",headers=headers,data=source,files={**files,**(replace or {})})
    assert response.status_code == code, response.text[:250]
    return response.json()


def test_station_to_simulation_with_receipt_and_projection(client,review_case):
    _squid(review_case)
    src = upload(client,review_case.source.read_bytes(),"station.dwg")
    _station(client,review_case,src,403,REVIEWER)
    _station(client,review_case,src,422,replace={"candidate":("mix.dwg",b"AC1032wrong")})
    _station(client,review_case,src,413,replace={"task":("job.json",b"X"*16385)})
    _station(client,review_case,dict(src,fingerprint="0"*64),409)
    review = _station(client,review_case,src)
    assert review["station_report"]["trust"] == "inventory_only"
    assert review["mode"] == "station" and review["diff"]["changed"]
    assert review["before"]["parallel_groups"][0]["labels"] == ["CJ","J1","J2"]
    assert review["result"]["parallel_groups"][0]["labels"] == ["CJ","J1","J3"]
    _, _, doc = _archive(client,src,_solve(src,review))
    assert set(doc["files"]) == {"source.dxf","candidate.dxf","task.json","review.json","candidate.dwg"}


def test_no_simulation_on_incomplete_station_projection(client,review_case):
    _revise(review_case)
    src = upload(client,review_case.source.read_bytes(),"station.dwg")
    review = _station(client,review_case,src)
    assert not review["station_report"]["simulation_ready"] and not review["discovery"]["candidates"]
    post(client,"circuit-simulate",dict(src,reviewed=True,review_id=review["review_id"],selection={}),422)


@pytest.mark.parametrize("missing",["tag","diagonal"])
def test_no_invented_junction(missing):
    g = draft_topology.analyze(_cad(missing)[0],"dxf")
    assert not circuit_model.discover(g)["candidates"]


def test_network_diff_ignores_numbering():
    g = draft_topology.analyze(_cad()[0],"dxf")
    after = deepcopy(g)
    after["nets"].reverse()
    for n in after["nets"]:
        n["id"] += "0"
        n["terminals"].reverse()
    assert not circuit_bridge.compare(g,after)["changed"]


@pytest.mark.parametrize("kind", ["lc", "squid"])
def test_equivalent_dxf_retains_only_the_reviewed_parallel_pair(graph, kind):
    model = circuit_model.simulate(graph, _select(graph,kind))
    raw = circuit_bridge.equivalent(graph,model,"f"*64)
    assert raw == circuit_bridge.equivalent(graph,model,"f"*64)
    new = draft_topology.analyze(raw, "dxf")
    assert len(new["nets"]) == 2 and not new["issues"]
    candidate, = circuit_model.discover(new)["candidates"]
    assert candidate["kind"] == kind and not candidate["external"]
    assert circuit_model.simulate(new,_select(new,kind))["metrics"] == model["metrics"]


def test_archive_at_explicit_target_preserves_original_object_and_page(client):
    src, payload = _review(client)
    solved = post(client,"circuit-simulate",payload)
    checked = dict(payload,model_sha256=solved["model_sha256"])
    assert "targets" not in solved
    post(client,"circuit-archive",checked,403,TESTER)
    post(client,"circuit-archive",dict(checked,target_object_id="NOT_IN_PROJECT"),422)
    saved = post(client,"circuit-archive",dict(checked,target_object_id="OBJ-Q1"))
    assert saved["object_id"] == "OBJ-Q1"
    url = BASE+"/circuit-archives"
    row, = client.get(url,headers=EDITOR,params=src).json()["items"]
    assert row["object_id"] == "OBJ-Q1"
    doc = client.get(url+"/"+row["id"],headers=EDITOR,params=src).json()
    assert doc["model_target"]["id"] == "OBJ-Q1" and doc["source"]["object_id"] == "OBJ-WAVE"
    with client.app.state.sessions() as db:
        edges = db.scalars(select(m.ProvenanceEdge).where(m.ProvenanceEdge.output_id == row["id"])).all()
        assert {e.input_id for e in edges} == {src["revision_id"], "OBJ-Q1", "OBJ-WAVE"}
        db.get(m.Object, "OBJ-Q1").lifecycle_status = "frozen"
        db.commit()
    post(client,"circuit-archive",dict(checked,target_object_id="OBJ-Q1"),409)
