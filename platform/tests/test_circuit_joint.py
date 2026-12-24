"""Physical and archive checks on synthetic schematic data with the same port structure."""
from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
import pytest
from sqlalchemy import select

from app.v2 import circuit_bridge, circuit_joint, circuit_model, circuit_replay, models as m
from test_circuit_joint_cad import _source, _candidate, _result
from test_drawing_analysis import post, upload
from test_drawing_drafts import client, counts, EDITOR, PEER
from test_drawing_markups import BASE


@pytest.fixture(scope="module")
def sheet():
    return _source()


def _model(graph, key="port_ground", **changes):
    choice = _result(graph,key)["selection"]
    if changes:
        choice["origin"] = "manual"
        choice["parameters"].update(changes)
    return circuit_model.simulate(graph, choice)


def test_physical_node_matrix_and_charge_coordinate_reduction(sheet):
    data = _model(sheet)
    m = data["model"]
    assert data["candidate"]["roles"] == m["roles"] and len(m["elements"]) == 7
    c = m["capacitance"]
    assert c["nodes"] == [m["roles"][k] for k in ("q","a","b","port")]
    assert c["matrix_ff"] == [[86,-6,0,0],[-6,106,-100,0],[0,-100,112,-12],[0,0,-12,12]]
    assert sum(np.linalg.eigvalsh(c["matrix_ff"]) > 0) == 4
    assert c["effective_ff"] == [[84,-4],[-4,104]]
    assert c["free_nodes"] == [m["roles"]["b"]]
    assert c["fixed_nodes"] == [m["roles"]["ground"],m["roles"]["port"]]
    assert c["max_residual_ff"] < 1e-10 and c["determinant_ff2"] > 0
    np.testing.assert_allclose(c["inverse_per_ff"], np.linalg.inv(c["effective_ff"]))
    np.testing.assert_allclose(c["inverse_per_ff"], m["hamiltonian"]["inverse_cap_per_ff"])
    # Check the stored change of variables by comparing energies in both coordinate systems.
    for y in ([1.,0.],[0.,1.],[.125,-3.]):
        u = 6*(y[0]-y[1])/(6+12)
        v = np.array(c["transform"]) @ [*y,u]
        assert v @ c["matrix_ff"] @ v == pytest.approx(np.array(y) @ c["effective_ff"] @ y)
    assert data["model"]["result"]["g_mhz"] == pytest.approx(112.753929)
    assert data["model"]["convergence"]["passed"]
    assert data["model"]["result"]["split_mhz"] != pytest.approx(2*112.753929)
    assert len(data["curve"]["points"]) == 201
    assert len(data["model"]["result"]["levels"]) == 8
    for point in data["curve"]["points"]:
        assert point["levels_ghz"][0] == 0 and len(point["levels_ghz"]) == 8
        assert point["levels_ghz"] == sorted(point["levels_ghz"])
        if point["x"] == m["result"]["flux_phi0"]:
            assert [item["ghz"] for item in m["result"]["levels"]] == point["levels_ghz"]
    assert json.loads(json.dumps(data,allow_nan=False)) == data
    assert {e["parameter"]:e["label"] for e in m["elements"]} == {
        "ic1_na":"J1","ic2_na":"J2","cq_ff":"CJ","cr_ff":"Cr","crq_ff":"Crq",
        "ct_ff":"Ct","inductance_nh":"Lr"}


def test_boundary_affects_modes_but_not_schematic_or_cq(sheet):
    base = deepcopy(sheet)
    results = [_model(sheet, b) for b in ("port_ground","port_open","return_ground")]
    caps = [r["model"]["capacitance"] for r in results]
    assert all(c["matrix_ff"] == caps[0]["matrix_ff"] for c in caps)
    assert [c["coupling_ff"] for c in caps] == [4.,0.,6.]
    assert len({r["input_sha256"] for r in results}) == 3
    assert results[1]["model"]["result"]["g_mhz"] == 0
    assert results[2]["model"]["result"]["g_mhz"] > results[0]["model"]["result"]["g_mhz"]
    assert base == sheet


@pytest.mark.parametrize("coupling,ct",[(0,12),(1e-8,1.),(3.,3.),(3.,800.),(2.7,.1),(12.,9.)])
def test_limit_cases_and_series_formula(sheet,coupling,ct):
    components = {c["id"]:c for c in sheet["components"]}
    candidate = _candidate(sheet)
    params = dict(_result(sheet)["selection"]["parameters"],crq_ff=coupling,ct_ff=ct)
    elements = circuit_joint._elements(components,candidate,params)
    for key,value in (("port_open",0.),("return_ground",coupling),("port_ground",coupling*ct/(coupling+ct))):
        c = circuit_joint.capacitance(candidate["roles"],elements,key)
        assert c["coupling_ff"] == pytest.approx(value)
        assert np.max(np.abs(np.array(c["effective_ff"])-np.diag([80,100]))) == pytest.approx(value)
        assert c["max_residual_ff"] < 1e-8


def test_grounded_geometry_overrides_unsupported_boundary():
    for graph in (_source(shared=True,taps=0),_source(return_marker=True)):
        c = _candidate(graph)
        assert [b["key"] for b in c["boundaries"]] == ["return_ground"]
        with pytest.raises(ValueError,match="边界"):
            _model(graph)
        assert _model(graph,"return_ground")["model"]["capacitance"]["coupling_ff"] == 6.
    g = _source(taps=0)
    assert {b["key"] for b in _candidate(g)["boundaries"]} == {"port_open","return_ground"}
    assert "ct_ff" not in _candidate(g)["bindings"]


@pytest.mark.parametrize("change",["missing","fraud","nan","negative","no_ct","unsafe_unit","no_confirm",
                                    "outside","invalid","at_ground"])
def test_no_defaulting_to_a_port_or_silent_parameter_change(sheet,change):
    choice = _result(sheet)["selection"]
    if change == "missing":
        del choice["boundary"]
    elif change == "fraud":
        choice["parameters"]["cq_ff"] += 5
    elif change == "no_ct":
        del choice["parameters"]["ct_ff"]
    elif change == "unsafe_unit":
        choice["parameters"]["crq_pf"] = .003
    elif change == "no_confirm":
        choice["confirmed"] = False
    elif change == "invalid":
        choice["boundary"] = "50_ohm"
    elif change == "at_ground":
        choice["boundary"] = None
    else:
        choice["origin"] = "manual"
        if change == "outside":
            choice["parameters"]["flux_phi0"] = .51
        else:
            choice["parameters"]["crq_ff"] = -1 if change == "negative" else float("nan")
    with pytest.raises(ValueError):
        circuit_model.simulate(sheet,choice)


@pytest.mark.parametrize("change",["open","source","missing","short","crossing","unmodeled","arrow"])
def test_ambiguous_port_rejected_instead_of_forcing_a_two_mode_model(sheet,change):
    g = deepcopy(sheet)
    c = _candidate(g)
    port = next(n for n in g["nets"] if n["id"] == c["roles"]["port"])
    if change == "open":
        port["open"] = True
    elif change == "source":
        port["evidence"] = []
    elif change == "missing":
        next(e for e in g["components"] if e["label"]=="Crq")["evidence"] = []
    elif change == "short":
        g["issues"].append(dict(kind="loop",net=c["roles"]["q"]))
    elif change == "crossing":
        g["crossings"].append(dict(nets=[port["id"],c["roles"]["q"]]))
    elif change == "unmodeled":
        next(e for e in g["components"] if e["kind"]=="terminal")["kind"] = "block"
    else:
        port["terminals"][0]["direction"] = "out"
    assert not any(x["kind"] == "coupled" for x in circuit_model.discover(g)["candidates"])


def test_review_archive_and_replay_after_explicit_choice(client,sheet,tmp_path):
    dxf = circuit_bridge.equivalent(sheet, _result(sheet), "a"*64)
    src = upload(client,dxf,"coupled.dxf")
    before = counts(client)
    review = post(client,"circuit-review",src)
    choice = _result(review["result"])["selection"]
    body = dict(src, review_id=review["review_id"], reviewed=True, selection=choice)
    post(client,"circuit-simulate",dict(body,selection=dict(choice,boundary="auto")),422)
    post(client,"circuit-simulate",dict(body,reviewed=False),422)
    post(client,"circuit-simulate",body,410,PEER)
    result = post(client,"circuit-simulate",body)
    checked = dict(body,model_sha256=result["model_sha256"])
    assert "coupled" == result["model"]["candidate"]["kind"]
    assert "C_RQ" in result["model"]["netlist"]
    assert counts(client) == before
    changed = dict(checked,selection=dict(choice,boundary="port_open"))
    post(client,"circuit-archive",changed,409)
    post(client,"circuit-dxf",changed,409)
    exported = client.post(BASE+"/circuit-dxf",headers=EDITOR,json=checked)
    assert exported.status_code == 200 and result["model_sha256"].encode() in exported.content
    saved = post(client,"circuit-archive",dict(checked,target_object_id="OBJ-Q1"))
    assert not post(client,"circuit-archive",dict(checked,target_object_id="OBJ-Q1"))["created"]
    url = BASE+"/circuit-archives"
    row, = client.get(url,params=src,headers=EDITOR).json()["items"]
    assert row["boundary"] == result["model"]["model"]["boundary"]["label"]
    report = client.get(url+"/"+saved["id"],params=src,headers=EDITOR).content
    assert sha256(report).hexdigest() == saved["sha256"]
    path = tmp_path/"archive.json"
    path.write_bytes(report)
    vector = tmp_path/"drawing.dxf"
    vector.write_bytes(dxf)
    assert circuit_replay.verify(path,vector,expected_sha256=saved["sha256"]) == result["model"]
    with client.app.state.sessions() as db:
        run = db.get(m.SimulationRun,saved["id"])
        assert run.solver_version == circuit_joint.VERSION
        assert run.units["crq_ff"] == "fF" and run.parameters["ct_ff"] == 12
        snap = db.scalar(select(m.RunInputSnapshot).where(m.RunInputSnapshot.run_id==saved["id"]))
        assert snap.items[0]["selection"]["boundary"] == choice["boundary"]
    forged = json.loads(report)
    forged["model"]["model"]["capacitance"]["matrix_ff"][0][0] += 1
    with pytest.raises(ValueError):
        circuit_replay.replay(forged)
