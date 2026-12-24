"""No external model or private files are needed for API regression tests."""
from hashlib import sha256
import io
import json

import ezdxf
from PIL import Image
import pytest
from reportlab.pdfgen.canvas import Canvas

from app.v2 import draft_consult, draft_ocr, drawing_entities
from test_drawing_drafts import EDITOR, PEER, REVIEWER, client, counts, file_url
from test_drawing_markups import _source, _identify, BASE
from test_draft_timing import _example
from test_drawing_entities import native


def upload(c, raw, filename):
    return _identify(c, _source(c, raw, filename))


def post(c, key, data, code=200, headers=EDITOR):
    response = c.post(f"{BASE}/{key}", json=data, headers=headers)
    assert response.status_code == code, response.text[:300]
    if code == 200:
        assert response.headers["cache-control"] == "no-store"
    return response.json()


def drawing():
    doc = ezdxf.new("R2013")
    space = doc.modelspace()
    handle = space.add_text("V1", height=4).set_placement((10, 10)).dxf.handle
    space.add_line((10, 12), (50, 12))
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode(), handle


@pytest.mark.parametrize("format,extension", [("PNG", "png"), ("JPEG", "jpg"), ("JPEG", "jpeg")])
def test_raster_requires_explicit_ocr_and_pins_page(client, monkeypatch, format, extension):
    stream = io.BytesIO()
    Image.new("RGB", (200, 70), "white").save(stream, format)
    called = []
    def recognize(raw, kind, page):
        called.append((raw, kind, page))
        return {"rows":[{"text":"20 ns","confidence":.93,"bbox":[.1,.2,.1,.1]}]}
    monkeypatch.setattr(draft_ocr, "recognize", recognize)
    source = upload(client, stream.getvalue(), "scan."+extension)
    assert not called
    data = post(client, "ocr", source)
    assert data["source"]["sha256"] == sha256(stream.getvalue()).hexdigest()
    assert called == [(stream.getvalue(), format.lower(), 1)]
    assert data["result"]["rows"][0]["text"] == "20 ns"
    post(client, "ocr", dict(source, fingerprint="0"*64), 409)
    post(client, "ocr", dict(source, project_id="OTHER"), 404)
    post(client, "topology", source, 422)
    assert len(called) == 1
    all_drawings = client.get("/v1/drawings?project_id=PRJ-SQ01", headers=EDITOR).json()["items"]
    assert any(x["revision_id"]==source["revision_id"] for d in all_drawings for x in d["edit_sources"])


def test_vector_topology_is_only_candidate(client):
    stream = io.BytesIO()
    page = Canvas(stream, pagesize=(450,230))
    for x,name in [(30, "Source"), (270,"Probe")]:
        page.rect(x, 100, 100, 40)
        page.drawString(x+10,115,name)
    page.line(130,120,270,120)
    page.save()
    source = upload(client, stream.getvalue(), "vector.pdf")
    old = counts(client)
    result = post(client, "topology", source)
    assert result["vector_sha256"] == result["source"]["sha256"]
    assert result["result"]["status"] == "candidate"
    assert len(result["result"]["nets"]) == 1
    assert counts(client) == old
    post(client, "entities", source, 422)


def test_entity_candidate_rechecks_source_and_has_history(client):
    raw, handle = drawing()
    source = upload(client, raw, "a.dxf")
    old = counts(client)
    index = post(client,"entities",source)
    assert index["result"]["editable_count"] == 2
    edit = dict(source,handle=handle,action="text",text="V2")
    post(client,"entity-preview",edit,403,REVIEWER)
    post(client,"entity-preview",dict(edit,dx=3),422)
    post(client,"entity-preview",dict(edit,fingerprint="0"*64),409)
    result = post(client,"entity-preview",edit)
    assert result["files"] == ["dxf","json"]
    assert counts(client) == old
    assert result["edit"]["feedback"]["report"]["unchanged_count"] == 1
    assert client.get(file_url(result),headers=PEER).status_code==410
    content = client.get(file_url(result),headers=EDITOR).content
    assert sha256(content).hexdigest()==result["sha256"]!=sha256(raw).hexdigest()
    assert drawing_entities.inspect(content)["entities"][0]["text"]=="V2"
    saved = client.post("/v1/drawing-drafts/save",headers=EDITOR,json={
        "project_id":"PRJ-SQ01","object_id":"OBJ-WAVE","preview_id":result["preview_id"]})
    assert saved.status_code==201, saved.text
    rid = saved.json()["revision_id"]
    recipe = client.get(f"/v1/drawing-drafts/revisions/{rid}?project_id=PRJ-SQ01",headers=EDITOR).json()
    assert recipe["edit"]==result["edit"]
    original = client.app.state.storage.path_for(index["source"]["sha256"])
    assert original.read_bytes()==raw
    original.write_bytes(b"invalid")
    assert client.get(file_url(result),headers=EDITOR).status_code==409


def test_timing_cannot_escape_specialized_guards(client):
    source = upload(client, _example(),"timing.dxf")
    post(client,"entity-preview",dict(source,handle="32",action="move",dx=1,dy=3),422)


def test_native_edit_keeps_original_handles_and_exchange_copy(client, native):
    source = upload(client,native,"example.dwg")
    catalog = post(client,"entities",source)["result"]
    label = next(x for x in catalog["entities"] if x["type"]=="TEXT")
    item = post(client,"entity-preview",dict(source,handle=label["handle"],action="text",text="电压表 V1"))
    assert item["primary"] == "dwg" and item["edit"]["revision_format"] == "dwg"
    for ext, key in [("dwg","sha256"),("dxf","exchange_sha256"),("json","report_sha256")]:
        raw = client.get(file_url(item,ext),headers=EDITOR).content
        assert sha256(raw).hexdigest()==item[key]
    saved = client.post("/v1/drawing-drafts/save",headers=EDITOR,json={
        "project_id":"PRJ-SQ01","object_id":"OBJ-WAVE","preview_id":item["preview_id"]})
    assert saved.status_code==201, saved.text
    rid = saved.json()["revision_id"]
    recipe = client.get(f"/v1/drawing-drafts/revisions/{rid}?project_id=PRJ-SQ01",headers=EDITOR).json()
    assert recipe["exchange_sha256"] == item["exchange_sha256"]
    revised = post(client,"entities",_identify(client,rid))["result"]
    assert revised["format"]=="dwg" and revised["sha256"]==item["sha256"]
    assert next(x for x in revised["entities"] if x["handle"]==label["handle"])["text"]=="电压表 V1"
    assert client.app.state.storage.path_for(catalog["sha256"]).read_bytes()==native


def test_consult_consent_scope_and_numeric_disagreement(client,monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","fake")
    monkeypatch.setenv("QUBITATLAS_ENABLE_DEEPSEEK","1")
    seen = []
    def call(text):
        seen.append(text)
        return {"command":"把 XY 脉宽缩短 3 ns","checks":["核对读出起点"]}
    monkeypatch.setattr(draft_consult,"_ask",call)
    source = upload(client,_example(),"secret.dxf")
    body = dict(source,prompt="请把 XY 脉宽缩短 3 ns")
    post(client,"consult",body,422)
    body.update(send_text="deepseek")
    post(client,"consult",dict(body,prompt="Bearer not-a-token"),422)
    post(client,"consult",body,422,{**EDITOR,"Origin":"https://example.invalid"})
    assert not seen
    data=post(client,"consult",body)["result"]
    assert seen==[body["prompt"]] and data["applicable"] and data["diff"]["target"]==37
    conflict=post(client,"consult",dict(body,prompt="把 XY 脉宽缩短 4 ns"))["result"]
    assert not conflict["applicable"]
    post(client,"consult",body,403,REVIEWER)
    monkeypatch.setenv("QUBITATLAS_ENABLE_DEEPSEEK","0")
    post(client,"consult",body,422)


def test_model_bounded_transport(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY","fake")
    content = ['{"command":"","checks":["核对单位"]}']
    class Connection:
        def __init__(self,host,timeout):
            assert host=="api.deepseek.com" and timeout<=30
        def request(self,method,url,body,headers):
            assert method=="POST" and url=="/chat/completions"
            assert json.loads(body)["messages"][1]=={"role":"user","content":"dummy"}
        def getresponse(self):
            return self
        status=200
        def read(self,n):
            return json.dumps({"choices":[{"finish_reason":"stop","message":{"content":content[0]}}]}).encode()
        def close(self):
            pass
    monkeypatch.setattr(draft_consult,"HTTPSConnection",Connection)
    assert draft_consult._ask("dummy")["checks"]==["核对单位"]
    for text in ('{"command":"","checks":["x"],"code":"no"}','{"command":"a","command":"b","checks":["c"]}',"x"*70000):
        content[0]=text
        with pytest.raises(ValueError):
            draft_consult._ask("dummy")
