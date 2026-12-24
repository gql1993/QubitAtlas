"""A source DXF through the drawing-edit API, without local files or a model server."""
import base64
from hashlib import sha256
import io
import json
import math

import pytest
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import func, select

from app.v2 import device_solver, draft_assist, draft_timing, drawing_drafts, drawing_sheets, models as m
from app.v2.preview import render_dxf_svg
from test_draft_timing import _example
from test_drawing_drafts import PEER, REVIEWER, TESTER, client, counts as draft_counts


EDITS = "/v1/drawing-edits"
DRAFTS = "/v1/drawing-drafts"
PROJECT = {"project_id": "PRJ-SQ01"}
TARGET = {**PROJECT, "object_id": "OBJ-WAVE"}


def counts(c):
    with c.app.state.sessions() as db:
        measurements = db.scalar(select(func.count()).select_from(m.MeasurementRun))
    return {**draft_counts(c), m.MeasurementRun: measurements}


def _upload(c, kind="rabi", *, number=None):
    raw = _example(kind)
    drawing = c.post("/v1/drawings", headers=TESTER,
                     json={**TARGET, "title": "测试时序底图", "kind": "test_timing", "number": number})
    assert drawing.status_code == 201, drawing.text
    response = c.post(f"/v1/drawings/{drawing.json()['id']}/revisions",
                      headers=TESTER, files={"file": ("source.dxf", raw, "image/vnd.dxf")},
                      data={"source_revision": "fixture-1"})
    assert response.status_code == 201, response.text
    return response.json()["id"], raw


def _post(c, path, data):
    response = c.post(EDITS + path, headers=TESTER, json={**PROJECT, **data})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _identify(c, rid):
    return _post(c, "/recognize", {"revision_id": rid})


def _intent(c, source, prompt="把 XY 脉宽缩短 8 ns", **options):
    return _post(c, "/plan", {**source["source"], "fingerprint": source["fingerprint"],
                               "prompt": prompt, **options})


def _execute(c, plan, **options):
    return _post(c, "/execute", {"plan_id": plan["plan_id"], **options})


def _file(c, draft, ext):
    url = f"{DRAFTS}/{draft['preview_id']}/files/{ext}"
    result = c.get(url, headers=TESTER)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    return result.content


def _svg(data):
    prefix, encoded = data["image"].split(",", 1)
    assert prefix == "data:image/svg+xml;base64"
    return base64.b64decode(encoded, validate=True)


def test_source_and_derived_dxf_keep_exact_feedback_and_provenance(client):
    c = client
    origin_id, original = _upload(c)
    initial = counts(c)
    src = _identify(c, origin_id)
    assert src["mode"] == "pulse" and src["limits"] == [1, 42]
    assert src["value"] == 40 and src["timing"]["read_start_ns"] == 42
    assert src["dxf_sha256"] == sha256(original).hexdigest()
    assert _svg(src) == render_dxf_svg(original)
    assert src["inputs"][0]["revision_id"] == origin_id
    plan = _intent(c, src)
    assert plan["intent"]["target"] == 32 and plan["intent"]["delta"] == -8
    assert plan["intent"]["unit"] == "ns" and plan["intent"]["parameter"] == "pulse_ns"
    assert "prompt" not in plan and not c.app.state.draft_previews
    preview = _execute(c, plan, number="XY-R1", drive_mhz=27.5)
    assert preview["files"] == ["dxf", "json"]
    raw = _file(c, preview, "dxf")
    report = _file(c, preview, "json")
    assert _svg(preview) == render_dxf_svg(raw)
    edit = json.loads(report)
    assert edit == preview["edit"]
    assert edit["fingerprint"] == src["fingerprint"] and edit["intent"] == plan["intent"]
    assert edit["before_sha256"] == src["dxf_sha256"]
    assert edit["after_sha256"] == preview["sha256"] == sha256(raw).hexdigest()
    assert sha256(report).hexdigest() == preview["report_sha256"]
    assert edit["readback"]["before"] == src["timing"]
    assert edit["readback"]["after"] == draft_timing.recognize(raw)
    assert edit["readback"]["after"]["working_copy"]
    feedback = edit["feedback"]
    assert feedback["evidence_kind"] == "calculation" and feedback["status"] == "predicted"
    assert feedback["solver"]["name"] == "qutip.sesolve"
    assert feedback["sha256"] == device_solver.digest({k:v for k,v in feedback.items() if k != "sha256"})
    for stage, pulse in (("before", 40), ("after", 32)):
        point = feedback[stage]
        assert point["pulse_ns"] == edit["readback"][stage]["pulse_ns"] == pulse
        # Analytic check at zero detuning with the normalized area read from the DXF.
        p1 = math.sin(math.pi*27.5*pulse*edit["readback"][stage]["normalized_area"]/1000)**2
        assert point["p1"] == pytest.approx(p1, abs=1e-8)
        assert point["trace"][-1] == [pulse, point["p1"]]
    assert counts(c) == initial

    saved = c.post(DRAFTS + "/save", headers=TESTER, json={**TARGET, "preview_id": preview["preview_id"]})
    assert saved.status_code == 201, saved.text
    rid = saved.json()["revision_id"]
    assert rid != origin_id and saved.json()["status"] == "candidate"
    assert saved.json()["sha256"] == edit["after_sha256"]
    c.app.state.draft_previews.clear()
    c.app.state.edit_plans.clear()
    history = c.get(f"{DRAFTS}/revisions/{rid}", headers=REVIEWER, params=PROJECT)
    assert history.status_code == 200
    assert history.json()["edit"] == edit and history.json()["report_sha256"] == sha256(report).hexdigest()
    with c.app.state.sessions() as db:
        source = db.get(m.DrawingRevision, origin_id)
        derived = db.get(m.DrawingRevision, rid)
        assert source.artifact_sha == sha256(original).hexdigest() and source.status == "candidate"
        assert derived.status == "candidate" and derived.source_revision == drawing_drafts.EDIT_SOURCE
        assert source.drawing_id != derived.drawing_id and derived.change_id is None
        links = {x.role:x.artifact_sha for x in db.scalars(
            select(m.ArtifactLink).where(m.ArtifactLink.owner_id == rid))}
        assert links == {"source": edit["after_sha256"], "feedback_report": sha256(report).hexdigest()}
        edges = {x.relation:x for x in db.scalars(
            select(m.ProvenanceEdge).where(m.ProvenanceEdge.output_id == rid))}
        assert edges["derived_from"].input_id == origin_id
        assert edges["derived_from"].artifact_sha == src["dxf_sha256"]
        assert edges["produced_from"].input_id == TARGET["object_id"]
        assert edges["produced_from"].input_revision == src["object_revision_id"]
    for data in (original, raw, report):
        assert c.get(f"/v1/artifacts/{sha256(data).hexdigest()}/download", headers=TESTER).content == data
    final = counts(c)
    assert final[m.Drawing] == initial[m.Drawing]+1
    for table in (m.DrawingRelease, m.ReviewRecord, m.MeasurementRun, m.SimulationRun):
        assert final[table] == initial[table]

    # A subsequent edit must start from the working copy, not the first source.
    again = _identify(c, rid)
    assert again["value"] == 32 and again["timing"] == edit["readback"]["after"]
    assert again["inputs"][0]["revision_id"] == rid
    second = _execute(c, _intent(c, again, "XY 脉宽增加 3 ns"), detuning_mhz=1.)
    assert second["edit"]["before_sha256"] == preview["sha256"]
    assert second["edit"]["readback"]["after"]["pulse_ns"] == 35
    assert second["edit"]["feedback"]["before"]["pulse_ns"] == 32
    assert second["edit"]["feedback"]["after"]["pulse_ns"] == 35
    assert counts(c) == final
    with c.app.state.sessions() as db:
        db.get(m.Object, TARGET["object_id"]).current_revision_id = None
        db.commit()
    assert c.post(EDITS + "/recognize", headers=TESTER, json={**PROJECT, "revision_id": rid}).status_code == 409
    assert c.get(f"{DRAFTS}/{second['preview_id']}/files/json", headers=TESTER).status_code == 409


def test_bound_source_and_project_are_required_at_plan_execute_and_save(client):
    c = client
    rid, raw = _upload(c)
    src = _identify(c, rid)
    initial = counts(c)
    body = {**PROJECT, "revision_id": rid, "fingerprint": src["fingerprint"], "prompt": "脉宽改成 32 ns"}
    for change, status in (({"fingerprint": "f"*64},409), ({"project_id": "OTHER"},404),
                           ({"prompt": "XY 脉宽改成 43 ns"},422), ({"page": 2},422)):
        assert c.post(EDITS + "/plan", headers=TESTER, json={**body, **change}).status_code == status
    plan = _intent(c, src)
    job = {**PROJECT, "plan_id": plan["plan_id"]}
    assert c.post(EDITS + "/execute", headers=PEER, json=job).status_code == 410
    assert c.post(EDITS + "/execute", headers=TESTER, json={**job, "target": 41}).status_code == 422
    assert c.post(EDITS + "/execute", headers=TESTER, json={**job, "project_id": "OTHER"}).status_code == 409
    draft = _execute(c, plan)
    save = {**TARGET, "preview_id": draft["preview_id"]}
    # Simulate bit rot with no size change in this test's temporary store.
    path = c.app.state.storage.path_for(src["dxf_sha256"])
    path.write_bytes(raw.replace(b"Rabi", b"RABi", 1))
    assert c.post(EDITS + "/execute", headers=TESTER, json=job).status_code == 409
    for ext in ("dxf", "json"):
        assert c.get(f"{DRAFTS}/{draft['preview_id']}/files/{ext}", headers=TESTER).status_code == 409
    assert c.post(DRAFTS + "/save", headers=TESTER, json=save).status_code == 409
    path.write_bytes(raw)
    with c.app.state.sessions() as db:
        db.get(m.Drawing, src["record"]["drawing_id"]).number = "REVISION-RENUMBERED"
        db.commit()
    assert _identify(c, rid)["fingerprint"] != src["fingerprint"]
    assert c.post(EDITS + "/execute", headers=TESTER, json=job).status_code == 409
    assert c.post(DRAFTS + "/save", headers=TESTER, json=save).status_code == 409
    assert counts(c) == initial


def test_pinned_book_page_edits_companion_only_and_records_both_inputs(client, monkeypatch):
    c = client
    dxf_id, raw = _upload(c, number="SQ01-RABI-TIMING")
    buf = io.BytesIO()
    pdf = Canvas(buf)
    for n in range(1, 12):
        pdf.drawString(25, 30, f"Measurement sheet {n}")
        pdf.showPage()
    pdf.save()
    book = buf.getvalue()
    drawing = c.post("/v1/drawings", headers=TESTER, json={
        **PROJECT, "object_id": "OBJ-Q1", "number": "SQ01-MEAS-PDF", "title": "测试图册", "kind": "measurement_diagram"})
    assert drawing.status_code == 201, drawing.text
    uploaded = c.post(f"/v1/drawings/{drawing.json()['id']}/revisions", headers=TESTER,
                      files={"file": ("book.pdf", book, "application/pdf")}, data={"source_revision": "fixture-1"})
    assert uploaded.status_code == 201, uploaded.text
    book_id = uploaded.json()["id"]
    page = {"revision_id": book_id, "page": 4}
    monkeypatch.setitem(drawing_sheets.DIGESTS, "SQ01-MEAS-PDF", sha256(book).hexdigest())
    assert _post(c, "/recognize", page)["mode"] == "read_only"
    monkeypatch.setitem(drawing_sheets.DIGESTS, "SQ01-RABI-TIMING", sha256(raw).hexdigest())
    assert _post(c, "/recognize", {**page, "page": 5})["mode"] == "read_only"
    source = _post(c, "/recognize", page)
    assert source["mode"] == "pulse" and source["object_id"] == TARGET["object_id"]
    assert source["record"]["format"] == "pdf" and source["record"]["page"] == 4
    assert [r["revision_id"] for r in source["inputs"]] == [book_id, dxf_id]
    preview = _execute(c, _intent(c, source))
    assert preview["edit"]["before_sha256"] == sha256(raw).hexdigest()
    save = {**TARGET, "preview_id": preview["preview_id"]}
    for data in (book, raw):
        path = c.app.state.storage.path_for(sha256(data).hexdigest())
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        assert c.post(DRAFTS + "/save", headers=TESTER, json=save).status_code == 409
        assert c.get(f"{DRAFTS}/{preview['preview_id']}/files/dxf", headers=TESTER).status_code == 409
        path.write_bytes(data)
    saved = c.post(DRAFTS + "/save", headers=TESTER, json=save)
    assert saved.status_code == 201, saved.text
    with c.app.state.sessions() as db:
        inputs = {edge.input_id: edge.artifact_sha for edge in db.scalars(select(m.ProvenanceEdge).where(
            m.ProvenanceEdge.output_id == saved.json()["revision_id"], m.ProvenanceEdge.relation == "derived_from"))}
        assert inputs == {book_id: sha256(book).hexdigest(), dxf_id: sha256(raw).hexdigest()}
    for data in (book, raw):
        assert c.app.state.storage.path_for(sha256(data).hexdigest()).read_bytes() == data


@pytest.mark.parametrize("kind", ["t1", "t2star"])
def test_non_rabi_timing_is_recognized_but_not_editable(client, kind):
    rid, _ = _upload(client, kind)
    src = _identify(client, rid)
    assert src["mode"] == "read_only" and src["timing"]["kind"] == kind
    assert not src["timing"]["editable"]
    response = client.post(EDITS + "/plan", headers=TESTER, json={
        **src["source"], "fingerprint": src["fingerprint"], "prompt": "脉宽改成 12 ns"})
    assert response.status_code == 422
    assert not client.app.state.edit_plans and not client.app.state.draft_previews


def test_model_is_given_bounded_values_and_cannot_override_number(client, monkeypatch):
    rid, _ = _upload(client)
    src = _identify(client, rid)
    proposed = {"parameter": "pulse_ns", "target": 32}
    calls = []

    def model(prompt, current, *, system):
        calls.append((prompt, current))
        return proposed

    monkeypatch.setattr(draft_assist, "_model", model)
    plan = _intent(client, src, use_model=True)
    assert plan["intent"]["engine"] == "local_model" and plan["intent"]["target"] == 32
    assert calls[0][1]["value"] == 40 and calls[0][1]["range"] == [1,42]
    assert rid not in json.dumps(calls) and src["record"]["filename"] not in json.dumps(calls)
    proposed["target"] = 31
    response = client.post(EDITS + "/plan", headers=TESTER, json={
        **src["source"], "fingerprint": src["fingerprint"], "prompt": "脉宽改成 32 ns", "use_model": True})
    assert response.status_code == 422
    assert len(client.app.state.edit_plans) == 1 and not client.app.state.draft_previews
