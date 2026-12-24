"""A markup belongs to an original, its revision and its visible page, never to a related CAD file."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import io
import json

from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app.v2 import drawing_drafts, drawing_markups, drawing_sheets, models as m
from test_draft_recognition import _add, _dxf
from test_draft_timing import _example
from test_drawing_drafts import EDITOR, PEER, REVIEWER, client, counts

BASE = "/v1/drawing-edits"
URL = BASE + "/markups"
NOTE = {"note": "请核对读出端口", "bbox": [0, .25, 1, .75]}


def _source(c, raw, filename="signal.dxf", number="SIGNAL"):
    with c.app.state.sessions() as db:
        _, revision = _add((db, c.app.state.storage, None), raw, filename, number)
        return revision.id


def _identify(c, rid, page=1):
    r = c.post(BASE + "/recognize", headers=EDITOR,
               json=dict(project_id="PRJ-SQ01", revision_id=rid, page=page))
    assert r.status_code == 200, r.text
    data = r.json()
    return {**data["source"], "fingerprint": data["fingerprint"]}


def _get(c, source, headers=EDITOR):
    r = c.get(URL, headers=headers, params=source)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def _post(c, source, headers=EDITOR, **changes):
    r = c.post(URL, headers=headers, json={**source, **NOTE, **changes})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def _reject(c, source, code, headers=EDITOR):
    assert c.get(URL, headers=headers, params=source).status_code == code
    assert c.post(URL, headers=headers, json={**source, **NOTE}).status_code == code


def test_markups_are_append_only_and_scoped_to_original_revision_page_and_actor(client):
    stream = io.BytesIO()
    doc = Canvas(stream)
    for i in (1, 2):
        doc.drawString(10, 12, f"Rabi {i}")
        doc.showPage()
    doc.save()
    raw = stream.getvalue()
    rid = _source(client, raw, "album.pdf")
    other = _source(client, raw, "copy.pdf", "COPY")
    source = _identify(client, rid)
    initial = counts(client)
    empty = {"items": [], "sha256": sha256(raw).hexdigest()}
    assert _get(client, source) == empty
    first = _post(client, source, note="  " + NOTE["note"] + "  ")
    assert first == _post(client, source) == _get(client, source, REVIEWER)
    item, = first["items"]
    assert item["actor_id"] == "AUTHOR" and item["bbox"] == NOTE["bbox"] and item["note"] == NOTE["note"]
    assert item["id"] and datetime.fromisoformat(item["created_at"]).tzinfo
    latest = _post(client, source, PEER)
    assert latest == _get(client, source)
    assert [m["actor_id"] for m in latest["items"]] == ["AUTHOR", "PEER"]
    assert _get(client, _identify(client, rid, 2)) == _get(client, _identify(client, other)) == empty
    _reject(client, dict(source, page=2), 409)
    _reject(client, dict(source, page=3), 422)
    assert counts(client) == {**initial, m.AuditEvent: initial[m.AuditEvent] + 2}
    with client.app.state.sessions() as db:
        event = db.get(m.AuditEvent, item["id"])
        assert event.entity_id == rid and event.action == drawing_markups.ACTION
        assert event.metadata_["sha256"] == empty["sha256"] and event.metadata_["page"] == 1
        assert event.metadata_["fingerprint"] == source["fingerprint"]
        revision = db.get(m.DrawingRevision, rid)
        drawing = db.get(m.Drawing, revision.drawing_id)
        assert (drawing.status, drawing.candidate_revision_id, revision.status) == ("submitted", rid, "candidate")
        assert client.app.state.storage.path_for(revision.artifact_sha).read_bytes() == raw
        drawing.current_revision_id, drawing.candidate_revision_id = rid, None
        revision.status = drawing.status = "verified"
        db.commit()
    _reject(client, source, 409)
    assert _get(client, _identify(client, rid)) == latest


def test_page_four_marks_the_selected_book_not_its_editable_rabi_companion(client, monkeypatch):
    stream = io.BytesIO()
    doc = Canvas(stream)
    for i in range(1, 12):
        doc.drawString(10, 12, f"Measurement sheet {i}")
        doc.showPage()
    doc.save()
    pdf, timing = stream.getvalue(), _example()
    book = _source(client, pdf, "book.pdf", "SQ01-MEAS-PDF")
    companion = _source(client, timing, "rabi.dxf", "SQ01-RABI-TIMING")
    for number, raw in [("SQ01-MEAS-PDF", pdf), ("SQ01-RABI-TIMING", timing)]:
        monkeypatch.setitem(drawing_sheets.DIGESTS, number, sha256(raw).hexdigest())
    page = {"project_id": "PRJ-SQ01", "revision_id": book, "page": 4}
    context = client.post(BASE + "/recognize", headers=EDITOR, json=page).json()
    assert context["mode"] == "pulse" and context["inputs"][1]["revision_id"] == companion
    source = dict(page, fingerprint=context["fingerprint"])
    result = _post(client, source)
    assert result["sha256"] == sha256(pdf).hexdigest() and len(result["items"]) == 1
    assert not _get(client, _identify(client, companion))["items"]
    monkeypatch.delitem(drawing_sheets.DIGESTS, "SQ01-RABI-TIMING")
    _reject(client, source, 409)
    assert _get(client, _identify(client, book, 4)) == result


def test_markup_requires_readable_source_and_project_writer(client):
    source = _identify(client, _source(client, _dxf()))
    _reject(client, source, 401, {})
    _reject(client, dict(source, project_id="OTHER"), 404)
    _reject(client, dict(source, fingerprint="1" * 64), 409)
    _reject(client, dict(source, page=2), 422)
    _reject(client, {k: v for k, v in source.items() if k != "revision_id"}, 422)
    assert not _get(client, source, REVIEWER)["items"]
    assert client.post(URL, headers=REVIEWER, json={**source, **NOTE}).status_code == 403
    with client.app.state.sessions() as db:
        db.add(m.Principal(id="AUTHOR", username="designer", display_name="绘图员"))
        db.flush()
        db.add(m.RoleAssignment(id="GRANT", role_id="chip_designer", principal_id="AUTHOR",
                                project_id="PRJ-SQ01", granted_by="USR-SYSTEM", revoked_at=m.utcnow()))
        db.get(m.Project, "PRJ-SQ01").status = "archived"
        db.commit()
    _reject(client, source, 403)
    assert client.post(URL, headers=PEER, json={**source, **NOTE}).status_code == 409
    assert not _get(client, source, PEER)["items"]


def test_markup_rejects_invalid_normalized_rectangles_notes_or_forged_identity(client):
    source = _identify(client, _source(client, _dxf()))
    invalid = [[0, 0, 0, .5], [0, 0, .5, 0], [-.1, 0, 1, 1], [0, -.1, 1, 1], [.1, 0, 1, 1],
               [0, .1, 1, 1], [0, 0, -1, 1], [True, 0, .1, 1], [0, "0", 1, 1], [0, 0, 1], [0, 0, 1, 1, 0]]
    for changes in ([{"bbox": box} for box in invalid] + [
        {"note": " "}, {"note": "一" * 241}, {"note": "端\x00口"}, {"actor_id": "PEER"},
        {"revision_id": None}, {"revision_id": " "}, {"page": True}, {"fingerprint": "bad"},
    ]):
        assert client.post(URL, headers=EDITOR, json={**source, **NOTE, **changes}).status_code == 422
    assert not _get(client, source)["items"]
    assert _post(client, source, bbox=[0, 0, 1, 1], note="一"*240)["items"][0]["note"] == "一"*240


def test_dwg_markup_requires_exact_preview_and_hides_old_rectangles_after_reexport(client):
    raw = b"AC1032"
    rid = _source(client, raw, "device.dwg")
    source = _identify(client, rid)
    _reject(client, source, 422)
    sha = sha256(raw).hexdigest()
    directory = client.app.state.storage.root.parent / "previews"
    directory.mkdir(exist_ok=True)
    image = directory / f"{sha}.dwg.png"
    for color in ("white", "black"):
        Image.new("RGB", (40, 20), color).save(image)
        evidence = {"sha256": sha, "texts": [], "png_sha256": sha256(image.read_bytes()).hexdigest()}
        (directory / f"{sha}.dwg.json").write_text(json.dumps(evidence))
        _reject(client, source, 409)
        source = _identify(client, rid)
        assert not _get(client, source)["items"]
        assert len(_post(client, source)["items"]) == 1
    image.unlink()
    _reject(client, source, 409)


def test_markup_rechecks_original_after_acquiring_lock(client, monkeypatch):
    raw = _dxf()
    source = _identify(client, _source(client, raw))
    path = client.app.state.storage.path_for(sha256(raw).hexdigest())
    access = drawing_drafts._access

    def change_on_lock(*args, **kwargs):
        result = access(*args, **kwargs)
        if kwargs.get("lock"):
            path.write_bytes(raw[:-1] + b"?")
        return result

    monkeypatch.setattr(drawing_drafts, "_access", change_on_lock)
    initial = counts(client)
    assert client.post(URL, headers=EDITOR, json={**source, **NOTE}).status_code == 409
    _reject(client, source, 409)
    assert counts(client) == initial
    path.write_bytes(raw)
    with client.app.state.sessions() as db:
        db.get(m.DrawingRevision, source["revision_id"]).status = "superseded"
        db.commit()
    _reject(client, source, 409)


def test_markup_concurrent_retries_only_append_once(client):
    source = _identify(client, _source(client, _dxf()))
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda note: _post(client, source, note=note), ["复核", "复核", "确认端口", "复核"]))
    assert all(r["items"] for r in responses)
    assert sorted(i["note"] for i in _get(client, source)["items"]) == ["复核", "确认端口"]
    with client.app.state.sessions() as db:
        assert len(db.scalars(select(m.AuditEvent).where(m.AuditEvent.action == drawing_markups.ACTION)).all()) == 2
