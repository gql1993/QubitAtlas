"""Source recognition against disposable documents only. No private files are required."""
from hashlib import sha256
import io
import json

import ezdxf
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image, ImageChops
import pytest
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app.storage import ArtifactStore
from app.v2 import db as database, device_concept as concept, drawing_drafts, drawing_guide
from app.v2 import drawing_sheets, models as m, preview
from app.v2.draft_recognition import recognize
from app.v2.seed import seed_golden_cases


PROJECT = "PRJ-SQ01"


def test_read_allocates_only_registered_size_and_detects_growth(tmp_path, monkeypatch):
    from app.v2.draft_recognition import _read
    store = ArtifactStore(tmp_path)
    original = b"small-source"
    item = store.save_bytes(original, "layout.dxf")
    path = store.path_for(item.sha256)

    class Sized(io.BytesIO):
        def read(self, n=-1):
            assert n == len(original) + 1
            return super().read(n)

    monkeypatch.setattr(type(path), "open", lambda self, mode: Sized(original))
    assert _read(store, item) == (path, original)
    monkeypatch.setattr(type(path), "open", lambda self, mode: Sized(original + b"!"))
    with pytest.raises(HTTPException) as exc:
        _read(store, item)
    assert exc.value.status_code == 409


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    monkeypatch.setattr(drawing_guide, "ROOT", tmp_path / "no-guide")
    engine = database.create_engine_for_url("sqlite:///" + (tmp_path / "source.db").as_posix())
    database.create_schema(engine)
    sessions = database.make_session_factory(engine)
    store = ArtifactStore(tmp_path)
    try:
        with sessions() as db:
            seed_golden_cases(db)
            yield db, store, sessions
    finally:
        engine.dispose()


def _add(workspace, data, name, number="TEST-SOURCE"):
    db, store, _ = workspace
    src = store.save_bytes(data, name)
    if not db.get(m.Artifact, src.sha256):
        db.add(m.Artifact(sha256=src.sha256, byte_size=len(data), media_type=src.media_type))
    drawing = m.Drawing(id="D-"+number, project_id=PROJECT, object_id="OBJ-WAVE",
                        number=number, kind="test_timing", title=name, tool_route="external",
                        status="submitted", candidate_revision_id="R-"+number)
    db.add(drawing)
    db.flush()
    revision = m.DrawingRevision(id=drawing.candidate_revision_id, drawing_id=drawing.id,
                                 revision_no=1, source_revision="A", artifact_sha=src.sha256,
                                 filename=name, status="candidate", created_by="USR-SYSTEM")
    db.add(revision)
    db.commit()
    return drawing, revision


def _dxf():
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    doc.layers.add("SIGNAL")
    doc.modelspace().add_text("TIME (ns)")
    doc.modelspace().add_line((0, 0), (1, 1), dxfattribs={"layer": "SIGNAL"})
    doc.blocks.new("DRIVE").add_text("XY")
    doc.modelspace().add_blockref("DRIVE", (5, 5))
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def test_linked_pdf_pages_and_dxf_require_pinned_bytes(workspace, monkeypatch):
    db, store, _ = workspace
    stream = io.BytesIO()
    doc = Canvas(stream)
    for page in range(1, 12):
        if page != 10:
            doc.drawString(25, 30, f"Rabi example {page}")
        doc.showPage()
    doc.save()
    _, book = _add(workspace, stream.getvalue(), "book.pdf", "SQ01-MEAS-PDF")
    _, timing = _add(workspace, _dxf(), "timing.dxf", "SQ01-RABI-TIMING")
    assert recognize(db, store, PROJECT, book.id, 4)["sheet"] is None
    monkeypatch.setitem(drawing_sheets.DIGESTS, "SQ01-MEAS-PDF", book.artifact_sha)
    monkeypatch.setitem(drawing_sheets.DIGESTS, "SQ01-RABI-TIMING", timing.artifact_sha)
    root = store.root.parent / "reference" / concept.DIRECTORY
    root.mkdir(parents=True)
    manifest = root / concept.FILES["manifest"][0]
    manifest.write_text(json.dumps({
        "topcell": concept.TOP, "revision": "A01", "status": "concept", "unit": "µm",
        "groups": [{}]*10, "sources": {"pdf": {"sha256": book.artifact_sha, "pages": {"4": {}}}},
    }), encoding="utf-8")
    (root / "checksums.json").write_text(json.dumps({manifest.name: sha256(manifest.read_bytes()).hexdigest()}))
    info = recognize(db, store, PROJECT, book.id, 4)
    assert info["annotations"] == ["Rabi example 4"] and info["page_count"] == 11
    assert info["a01_reference"] and info["a01_pages"] == [4]
    assert info["sheet"]["related"][0]["revision_id"] == timing.id
    assert "OBJ-Q1" in {o["id"] for o in info["sheet"]["objects"]}
    assert all("bbox" not in f for f in info["semantics"]["facts"])
    assert info["spec"] is None and info["status"] == "candidate"
    assert not recognize(db, store, PROJECT, book.id, 3)["a01_reference"]
    assert recognize(db, store, PROJECT, book.id, 10)["structure"]["status"] == "no_text"
    for n in [0, -1, 12, True]:
        with pytest.raises(HTTPException) as e:
            recognize(db, store, PROJECT, book.id, n)
        assert e.value.status_code == 422
    manifest.write_bytes(b"changed")
    assert not recognize(db, store, PROJECT, book.id, 4)["a01_reference"]
    cad = recognize(db, store, PROJECT, timing.id)
    assert cad["sheet"]["page"] == 4 and not cad["a01_reference"]
    assert cad["structure"]["units"] == "m" and cad["structure"]["entity_count"] == 3
    assert "XY" in cad["annotations"] and "SIGNAL" in cad["structure"]["layers"]
    assert any("ns" in t for t in cad["alerts"])
    assert all("bbox" not in f for f in cad["semantics"]["facts"])


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_pdf_fact_box_matches_visible_ink_in_rotated_cropped_preview(workspace, rotation):
    db, store, _ = workspace
    stream = io.BytesIO()
    doc = Canvas(stream, pagesize=(300, 220))
    doc.setPageRotation(rotation)
    doc.setCropBox((40, 35, 195, 180))
    doc.drawString(64, 144, "Ic 20 nA")
    doc.showPage()
    doc.save()
    data = stream.getvalue()
    _, book = _add(workspace, data, "test.pdf")
    fact, = recognize(db, store, PROJECT, book.id)["semantics"]["facts"]
    x, y, width, height = fact["bbox"]
    assert 0 <= x < x+width <= 1 and 0 <= y < y+height <= 1
    with Image.open(io.BytesIO(preview.render_pdf_png(data))) as image:
        expected = ImageChops.invert(image.convert("L")).getbbox()
        pixels = (x*image.width, y*image.height, (x+width)*image.width, (y+height)*image.height)
        assert pixels == pytest.approx(expected, abs=2)


def test_pdf_box_uses_cited_line_and_skips_ambiguous_hidden_or_clipped_labels(workspace):
    db, store, _ = workspace
    stream = io.BytesIO()
    doc = Canvas(stream, pagesize=(500, 400))
    doc.drawString(60, 330, "Ic   10    nA    Ic 20 nA  S21")
    doc.drawString(60, 290, "S21")
    doc.drawString(60, 250, "Ic 30 nA    Ic 30 nA")
    doc.drawString(40, 190, "Q1")
    doc.drawString(110, 160, "R1")
    doc.drawString(485, 100, "Ic 40 nA")
    doc.drawString(70, 70, "Ic 50 nA", mode=3)
    doc.drawString(70, 40, "Read-out")
    doc.showPage()
    doc.save()
    _, book = _add(workspace, stream.getvalue(), "test.pdf")
    facts = {f["value"]: f for f in recognize(db, store, PROJECT, book.id)["semantics"]["facts"]}
    x, y, width, _ = facts["10 nA"]["bbox"]
    assert x + width < facts["20 nA"]["bbox"][0] < facts["S₂₁"]["bbox"][0]
    assert facts["S₂₁"]["bbox"][1] == pytest.approx(y, abs=0.003)
    assert facts["READ OUT"]["bbox"][1] > 0.8
    for value in ("30 nA", "40 nA", "50 nA", "Q1 · R1"):
        assert "bbox" not in facts[value]


def test_filenames_are_not_identity_and_dwg_evidence_is_scoped(workspace):
    db, store, _ = workspace
    _, revision = _add(workspace, b"AC1032", "timing.dxf")
    r = recognize(db, store, PROJECT, revision.id)
    assert r["format"] == "dwg" and r["structure"]["status"] == "unsupported"
    assert r["spec"] is None and not r["annotations"] and any("扩展名" in a for a in r["alerts"])
    folder = store.root.parent / "previews"
    folder.mkdir()
    sidecar = folder / f"{revision.artifact_sha}.dwg.json"
    evidence = {"sha256": "1"*64, "texts": [{"text": "Rabi"}]}
    sidecar.write_text(json.dumps(evidence))
    assert not recognize(db, store, PROJECT, revision.id)["annotations"]
    evidence["sha256"] = revision.artifact_sha
    sidecar.write_text(json.dumps(evidence))
    info = recognize(db, store, PROJECT, revision.id)
    assert info["annotations"] == ["Rabi"] and not info["structure"]["preview"]
    with pytest.raises(HTTPException) as e:
        recognize(db, store, PROJECT, revision.id, 2)
    assert e.value.status_code == 422


def test_unrelated_stale_missing_and_tampered_inputs(workspace):
    db, store, _ = workspace
    drawing, rev = _add(workspace, _dxf(), "rabi.dxf")
    with pytest.raises(HTTPException) as e:
        recognize(db, store, "OTHER", rev.id)
    assert e.value.status_code == 404
    drawing.candidate_revision_id = None
    db.flush()
    with pytest.raises(HTTPException) as e:
        recognize(db, store, PROJECT, rev.id)
    assert e.value.status_code == 409
    drawing.current_revision_id = rev.id
    drawing.status = rev.status = "verified"
    db.flush()
    assert recognize(db, store, PROJECT, rev.id)["status"] == "verified"
    path = store.path_for(rev.artifact_sha)
    original = path.read_bytes()
    path.write_bytes(original[:-1] + b"?")
    with pytest.raises(HTTPException) as e:
        recognize(db, store, PROJECT, rev.id)
    assert e.value.status_code == 409
    path.unlink()
    with pytest.raises(HTTPException) as e:
        recognize(db, store, PROJECT, rev.id)
    assert e.value.status_code == 409


@pytest.mark.parametrize("data,status", [
    (b"PK\x03\x04", 415), (b"0\nSECTION\n2\nHEADER\n", 422),
    (b"0\nSECTION\n"+b"?"*(2*1024**2), 413), (b"%PDF-not-a-document", 422),
], ids=["unknown", "short-dxf", "long-dxf", "bad-pdf"])
def test_reject_invalid_or_oversized_content(workspace, data, status):
    db, store, _ = workspace
    _, rev = _add(workspace, data, "source.dxf")
    with pytest.raises(HTTPException) as e:
        recognize(db, store, PROJECT, rev.id)
    assert e.value.status_code == status


@pytest.mark.parametrize("prompt,kind", [
    ("画测量链路：微波源 → Q1 → 放大器", "chain"),
    ("画 Rabi 时序图，脉宽 40 ns", "timing"),
    ("画四孔封装底板，孔径 4 mm", "plate"),
])
def test_editable_parameters_are_bound_to_audited_revision(workspace, prompt, kind):
    db, store, sessions = workspace
    app = FastAPI()
    app.state.sessions, app.state.storage = sessions, store
    drawing_drafts.register_drafts(app)
    with TestClient(app) as client:
        base = {"project_id": PROJECT, "object_id": "OBJ-Q1"}
        draft = client.post("/v1/drawing-drafts/preview", json={**base, "prompt": prompt})
        assert draft.status_code == 200, draft.text
        result = client.post("/v1/drawing-drafts/save", json={**base, "preview_id": draft.json()["preview_id"]})
        assert result.status_code == 201, result.text
    rid = result.json()["revision_id"]
    info = recognize(db, store, PROJECT, rid)
    assert info["spec"] == draft.json()["spec"] and info["spec"]["kind"] == kind
    assert info["sha256"] == result.json()["sha256"]
    if kind == "plate":
        dimensions = {f["label"]: f["value"] for f in info["semantics"]["facts"]}
        assert dimensions["模板 · 板长"] == "40 mm" and dimensions["模板 · 板宽"] == "30 mm"
    # A source file must remain readable when the owning object moves on.
    # Parameters from another revision cannot silently seed a new edit.
    db.get(m.Object, "OBJ-Q1").current_revision_id = None
    db.flush()
    stale = recognize(db, store, PROJECT, rid)
    assert not stale["spec"] and stale["structure"]["entity_count"]
    assert any("当前对象修订" in note for note in stale["alerts"])
    db.rollback()
    edge = db.scalar(select(m.ProvenanceEdge).where(m.ProvenanceEdge.output_id == rid))
    edge.input_id = "OBJ-R1"
    db.flush()
    assert recognize(db, store, PROJECT, rid)["spec"] is None
    db.rollback()
    # A fresh upload may claim the generator's revision string. A matching
    # audit record and provenance cannot be inferred from it or from DXF labels.
    other, other_rev = _add(workspace, store.path_for(info["sha256"]).read_bytes(), "copy.dxf")
    other.tool_route = "qubitatlas_cad"
    other_rev.source_revision = drawing_drafts.SOURCE
    db.flush()
    assert recognize(db, store, PROJECT, other_rev.id)["spec"] is None
