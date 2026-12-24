"""Temporary fixtures only. The private engineering drawings are not part of CI."""

import hashlib
import io
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from app.v2.api import create_v2_app
from app.v2.drawing_sheets import DIGESTS, SHEETS
from app.v2.seed import seed_golden_cases
from scripts.import_sq01_drawings import PACKAGE_NAME, _drawing_specs, _measurement_members


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    app = create_v2_app(f"sqlite:///{(tmp_path / 'sheets.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def _upload(c, number, filename, data):
    drawing = c.post("/v1/drawings", json={
        "project_id": "PRJ-SQ01", "number": number, "title": "Test fixture",
        "object_id": "OBJ-ACQ", "kind": "measurement_diagram",
    }).json()
    response = c.post(
        f"/v1/drawings/{drawing['id']}/revisions", data={"source_revision": "test"},
        files={"file": (filename, data, "application/octet-stream")},
    )
    assert response.status_code == 201, response.text
    return f"/v1/drawings/{drawing['id']}", response.json()


def _book():
    stream = io.BytesIO()
    canvas = Canvas(stream, pagesize=(240, 180))
    for n in range(1, 12):
        canvas.drawString(20, 80, f"Page {n}")
        canvas.showPage()
    canvas.save()
    return stream.getvalue()


INDEX = "/v1/drawing-sheets?project_id=PRJ-SQ01"


def test_multi_page_preview_cache_and_artifact_binding(client, monkeypatch):
    data = _book()
    url, rev = _upload(client, "SQ01-MEAS-PDF", "unknown.pdf", data)
    assert client.get(url).json()["revisions"][0]["page_count"] == 11
    preview = f"{url}/revisions/{rev['id']}/preview"
    first = client.get(preview).content
    assert first.startswith(b"\x89PNG")
    assert client.get(preview + "?page=1").content == first
    assert client.get(preview + "?page=4").content != first
    assert client.get(preview + "?page=12").status_code == 422
    assert client.get(preview + "?page=0").status_code == 422
    assert client.get(INDEX).json()["book"] is None  # same number, different bytes
    monkeypatch.setitem(DIGESTS, "SQ01-MEAS-PDF", rev["artifact_sha"])
    _, dwg = _upload(client, "SQ01-MEAS-SCHEMATIC", "rabi.dwg", b"AC1014")
    monkeypatch.setitem(DIGESTS, "SQ01-MEAS-SCHEMATIC", dwg["artifact_sha"])
    index = client.get(INDEX).json()
    assert index["book"]["status"] == "candidate"
    sheets = index["sheets"]
    assert [s["page"] for s in sheets] == list(range(1, 12))
    assert sheets[9]["code"] == sheets[10]["code"]
    assert sheets[9]["title"] != sheets[10]["title"]
    assert sheets[3]["related"][0]["revision_id"] == dwg["id"]
    assert sum(len(s["related"]) for s in sheets) == 1
    assert sheets[3]["recipe_ids"] == []  # golden recipe must not bind by name
    assert "OBJ-Q1" in {o["id"] for o in sheets[3]["objects"]}
    assert client.get(INDEX.replace("SQ01", "OTHER")).json()["sheets"] == []
    client.app.state.storage.path_for(rev["artifact_sha"]).write_bytes(b"changed")
    assert client.get(INDEX).json()["sheets"] == []
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    assert client.get(INDEX).status_code == 401


def test_dwg_derivatives_match_original_and_image(client, tmp_path):
    url, rev = _upload(client, "BLOCK", "test.dwg", b"AC1032")
    base = f"{url}/revisions/{rev['id']}"
    sha = rev["artifact_sha"]
    preview = tmp_path / "previews"
    preview.mkdir(exist_ok=True)
    image = preview / f"{sha}.dwg.png"
    image.write_bytes(b"image-bytes")
    index = preview / f"{sha}.dwg.json"
    index.write_text(json.dumps({
        "texts": [{"handle": "C5", "text": "test"}], "sha256": sha,
        "png_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
    }))
    assert client.get(url).json()["revisions"][0]["dwg_preview"]
    assert client.get(base + "/inspection").json()["inspection"]["texts"][0]["handle"] == "C5"
    assert client.get(base + "/preview").content == image.read_bytes()
    image.write_bytes(b"changed")
    assert client.get(base + "/preview").status_code == 415
    assert not client.get(url).json()["revisions"][0]["dwg_preview"]
    index.write_text("invalid")
    assert client.get(base + "/inspection").json()["inspection"]["status"] == "unsupported"


def test_source_directory_and_archive_agree(tmp_path):
    specs = _drawing_specs({}, tmp_path)
    assert {s["number"] for s in specs} == set(DIGESTS)
    assert {"SQ01-" + name for page in SHEETS for name in page["related"]} == (
        set(DIGESTS) - {"SQ01-MEAS-PDF", "SQ01-MEAS-VSDX"}
    )
    nested = tmp_path / PACKAGE_NAME / PACKAGE_NAME
    nested.mkdir(parents=True)
    filename = next(s["archive_member"] for s in specs if "archive_member" in s)
    (nested / filename).write_bytes(b"same")
    (nested / "backup.bak").write_bytes(b"backup")
    assert _measurement_members(tmp_path) == {filename: b"same"}
    with ZipFile(tmp_path / f"{PACKAGE_NAME}.zip", "w") as archive:
        archive.writestr(f"sub/{filename}", b"same")
    assert _measurement_members(tmp_path) == {filename: b"same"}
    (nested / filename).write_bytes(b"different")
    with pytest.raises(ValueError, match="同名"):
        _measurement_members(tmp_path)
