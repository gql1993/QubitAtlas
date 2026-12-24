"""Bounded goal parsing, actual CAD re-check, stale/foreign plan and saved evidence."""
import io
import json
import hashlib
from zipfile import ZipFile

import pytest

from app.v2 import draft_goals as goals, device_solver
from scripts.replay_goal_check import verify
from scripts.replay_drawing_edit import replay
from test_drawing_edits import A01, BASE, DRAFTS, EDITOR, PEER, PROJECT, TARGET, client, counts, post
from test_timing_edits import _upload, _identify, _execute, _post
from test_drawing_drafts import client as timing_client, TESTER


@pytest.mark.parametrize("prompt,mode,key,value,tol", [
    ("末态激发概率 95% ± 0.1%", "pulse", "p1", .95,.001),
    ("P₁ 0.5 ± 0.004", "pulse", "p1", .5,.004),
    ("通过调整XY脉宽让激发态概率达到90%，容差0.5个百分点","pulse","p1",.9,.005),
    ("R1–Q1 互电容 0.046 pF ± 2 fF","layout","mutual_ff",46,2),
    ("让总岛电容达到1.8皮法，容差5飞法","layout","capacitance_ff",1800,5),
    ("工作频率 1.23 GHz ± 2 MHz","layout","f01_ghz",1.23,.002),
    ("f₀₁ 1230 MHz +/- 0.002 GHz","layout","f01_ghz",1.23,.002),
])
def test_goal_units(prompt,mode,key,value,tol):
    g = goals.parse(prompt,mode)
    assert g["metric"] == key and g["target"] == pytest.approx(value) and g["tolerance"] == pytest.approx(tol)


@pytest.mark.parametrize("p", [
    "互电容 46 fF","互电容 46 ± 2", "工作频率 5 GHz ± 1 fF",
    "互电容46fF ± 2fF，删除原图","不要将互电容达到46fF ± 1fF","R2-Q1互电容46fF±3fF",
    "Q1与Q1互电容46fF±2fF","请使激发概率95% ± 1%","工作频率10GHz±0MHz",
    "通过调整脉宽使工作频率1GHz±2MHz", "将互电容降到40fF以下","互电容46 fF，频率1 GHz±2MHz"
])
def test_unbounded_or_wrong_scope(p):
    with pytest.raises(ValueError):
        goals.parse(p,"layout")


def test_bad_model_or_mismatched_values(monkeypatch):
    prompt = "激发概率95%±1%"
    monkeypatch.setattr(goals.draft_assist,"_model",lambda *a,**k:dict(metric="p1",target=.95,tolerance=.1))
    with pytest.raises(ValueError,match="不一致"):
        goals.parse(prompt,"pulse",True)
    for text in ("激发概率101%±1%","激发概率95%±0.2","激发概率0.95±2%","激发概率0.95±0"):
        with pytest.raises(ValueError):
            goals.parse(text,"pulse")


def test_layout_uses_real_gds_and_rechecks_selected_plan(client):
    c = client
    origin = post(c,"recognize",A01)
    initial = counts(c)
    params = dict(**A01, fingerprint=origin["fingerprint"],lower=149,upper=160,
                  prompt="互电容46fF ± 2fF",budget=2)
    for change in (dict(lower=160),dict(upper=160.1),dict(budget=7),dict(grid=256),dict(target=1)):
        assert c.post(BASE+"/optimize",headers=EDITOR,json={**params,**change}).status_code == 422
    assert c.post(BASE+"/optimize",headers=EDITOR,json={**params,"fingerprint":"1"*64}).status_code == 409
    result = post(c,"optimize",params)
    study = result["study"]
    assert [r["parameter"] for r in study["candidates"]] == [149,160]
    assert study["selected"] is None and study["status"] == "review"
    assert study["sha256"] == device_solver.digest({k:v for k,v in study.items() if k!="sha256"})
    assert counts(c) == initial
    plan = {**PROJECT,"plan_id":result["plans"][0]["plan_id"]}
    assert c.post(BASE+"/execute",headers=PEER,json=plan).status_code == 410
    assert c.post(BASE+"/execute",headers=EDITOR,json={**plan,"grid":768}).status_code == 409
    preview = post(c,"execute",plan)
    e = preview["edit"]
    native = e["readback"]["native"]
    assert e["study"] == study and native["after_gap_um"] == 149
    assert native["after_gds_sha256"] == e["feedback"]["after"]["gds_sha256"]
    check = verify(study,e["feedback"],e["readback"]["selection"])
    assert check["both"] and not check["chosen_by_search"]
    url = BASE+"/"+preview["preview_id"]+"/native"
    assert c.get(url,headers=PEER).status_code == 410
    raw = c.get(url,headers=EDITOR).content
    assert hashlib.sha256(raw).hexdigest() == native["sha256"]
    with ZipFile(io.BytesIO(raw)) as z:
        assert z.read("candidate.oas").startswith(b"%SEMI-OASIS")
    assert counts(c) == initial
    saved = c.post(DRAFTS+"/save",headers=EDITOR,json={**TARGET,"preview_id":preview["preview_id"]})
    assert saved.status_code == 201
    rid = saved.json()["revision_id"]
    history = c.get(DRAFTS+"/revisions/"+rid,params=PROJECT,headers=EDITOR).json()
    assert history["edit"] == e
    with ZipFile(c.app.state.storage.path_for(history["package_sha256"])) as z:
        assert z.read("KLayout-review.zip") == raw
        assert json.loads(z.read("report.json"))["sha256"]["KLayout-review.zip"] == native["sha256"]
    assert post(c,"recognize",{**A01,"revision_id":rid})["value"] == 149


def test_pulse_goal_is_tied_to_uploaded_waveform_and_drive(timing_client, tmp_path):
    c = timing_client
    rid, before = _upload(c)
    origin = _identify(c,rid)
    params = dict(**origin["source"],fingerprint=origin["fingerprint"],lower=1,upper=42,
                  prompt="末态激发概率95%±0.1%")
    result = _post(c,"/optimize",params)
    study = result["study"]
    assert study["selected"] == 34.866 and len(result["plans"]) > 1 and study["grid_count"] == 41001
    plan = result["plans"][0]
    assert c.post(BASE+"/execute",headers=TESTER,json={
        **PROJECT,"plan_id":plan["plan_id"],"drive_mhz":25}).status_code == 409
    preview = _execute(c,plan)
    e = preview["edit"]
    base = DRAFTS+"/"+preview["preview_id"]+"/files/"
    (tmp_path/"before.dxf").write_bytes(before)
    for ext in ("json","dxf"):
        (tmp_path/("output."+ext)).write_bytes(c.get(base+ext,headers=TESTER).content)
    report = replay(tmp_path/"output.json",tmp_path/"before.dxf",tmp_path/"output.dxf",
                    report_sha256=preview["report_sha256"])
    assert report["selection"]["ok"] and report["selection"]["chosen_by_search"]
    assert e["semantics"] == origin["record"]["semantics"]
    assert e["readback"]["after"]["read_start_ns"] == 42
    assert verify(e["study"],e["feedback"],e["readback"]["selection"])["chosen_by_search"]
    other = _execute(c,result["plans"][1])["edit"]
    assert not other["readback"]["selection"]["chosen_by_search"]
    assert other["feedback"]["after"]["p1"] == pytest.approx(.95,abs=.001)
    unreachable = _post(c,"/optimize",{**params,"detuning_mhz":10})["study"]
    assert unreachable["selected"] is None and unreachable["status"] == "unreachable"
