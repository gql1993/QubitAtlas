"""Drawing references are immutable, independent of the current project and subject to auth."""
import csv
from hashlib import sha256
import io
import json
from urllib.parse import quote

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event

from app.v2 import drawing_guide
from app.v2.api import create_v2_app


API = "/v1/drawing-guide"


@pytest.fixture
def requires_reference():
    if not (drawing_guide.ROOT / "catalog.json").is_file():
        pytest.skip("only the optional on-site installation includes the pinned V0.1 library")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({"read-only": {"principal_id": "reader", "roles": []}}))
    app = create_v2_app(f"sqlite:///{(tmp_path / 'reference.db').as_posix()}", data_dir=tmp_path)

    @event.listens_for(app.state.engine, "before_cursor_execute")
    def no_database_queries(*args):
        pytest.fail("Reference routes should not read or write the project database")

    try:
        with TestClient(app, headers={"Authorization": "Bearer read-only"}) as http:
            yield http
    finally:
        app.state.engine.dispose()


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    """An independent, non-project library, including enough source columns to exercise parsing."""
    root = tmp_path / "test-library"
    root.mkdir()
    catalog = {}
    def asset(key, suffix, data):
        payload = data.encode("utf-8-sig") if isinstance(data, str) else data
        (root / (key + suffix)).write_bytes(payload)
        catalog[key] = {"group": "form" if suffix == ".csv" else "guide", "title": "合成测试",
                        "filename": "测试" + suffix, "bytes": len(payload), "sha256": sha256(payload).hexdigest()}
    asset("manual", ".pdf", b"%PDF-test")
    asset("frame-a2", ".dxf", b"TEST-DXF")
    image = b"test preview only"
    (root / "frame-a2.png").write_bytes(image)
    catalog["frame-a2"]["preview_sha256"] = sha256(image).hexdigest()
    asset("form-01", ".csv",
          "PDF页码,图号,图题,单张版次,视图层级,适用机型,所属硬件（图面原文）,相关硬件（图面原文）,"
          "关联核对建议（含间接关联）,本页复核点,配套出图或验证证据建议,建议责任专业,审查状态,图内张次,"
          "图册基线,来源文件（参考设计）,来源文件SHA256\r\n"
          f"3,ABC,合成页,R1,L0,模型,硬件一,硬件二,建议,检查,记录,制图,待评审,1/1,R2,excluded.pdf,{'0'*64}\r\n")
    asset("form-02", ".csv",
          "层级,典型对象,拟用阶段,建议交付项,评审核对项,建议责任专业,正文页,本项目对象ID\r\n"
          "L3,测试对象,设计,测试交付,检查,测试,7,never-map\r\n")
    asset("form-08", ".csv", "检查ID,用途,类别,检查内容\r\nC,通用,示例,测试检查\r\n")
    (root / "excluded.pdf").write_bytes(b"not on allowlist")
    data = json.dumps(catalog).encode()
    (root / "catalog.json").write_bytes(data)
    monkeypatch.setattr(drawing_guide, "ROOT", root)
    monkeypatch.setattr(drawing_guide, "CATALOG_SHA256", sha256(data).hexdigest())
    return root


def test_source_only_installation(client, tmp_path, monkeypatch):
    root = tmp_path / "not-installed"
    monkeypatch.setattr(drawing_guide, "ROOT", root)
    result = client.get(API)
    assert result.status_code == 200
    doc = result.json()
    assert not doc["reference_installed"] and doc["warnings"]
    assert doc["files"] == doc["checks"] == doc["deliverables"] == doc["b2"] == []
    assert doc["b2_source"] is None and not doc["auto_mapping"]
    assert client.get(API + "/files/manual/download").status_code == 404
    assert client.get(API + "/files/manual/preview").status_code == 404
    assert not root.exists()


def test_synthetic_library_is_parsed_and_pinned(client, synthetic):
    response = client.get(API)
    assert response.status_code == 200
    doc = response.json()
    assert doc["reference_installed"] and not doc["warnings"] and not doc["auto_mapping"]
    assert doc["b2_source"]["filename"] == "excluded.pdf"
    assert doc["b2"][0]["page"] == 3 and doc["b2"][0]["revision"] == "R1"
    assert doc["b2"][0]["baseline"] == "R2"
    assert doc["deliverables"][0]["object"] == "测试对象" and "never-map" not in response.text
    assert doc["checks"][0]["item"] == "测试检查"
    for item in doc["files"]:
        raw = client.get(item["download_url"])
        assert raw.status_code == 200 and sha256(raw.content).hexdigest() == item["sha256"]
        assert raw.headers["content-disposition"].startswith("attachment;")
        inline = client.get(item["preview_url"])
        assert inline.status_code == 200 and inline.headers["content-disposition"] == "inline"
        assert inline.headers["content-type"].startswith(item["preview_media_type"])
    assert client.get(API + "/files/excluded/download").status_code == 404


def test_reference_only_preserves_source_fields(requires_reference, client):
    result = client.get(API)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    doc = result.json()
    assert doc["reference_only"] and not doc["auto_mapping"]
    assert doc["version"] == "V0.1" and doc["status"] == "draft"
    assert doc["warnings"] == []
    assert len(doc["deliverables"]) == 20
    assert {d["level"] for d in doc["deliverables"]} == {"MAT", "全层级", *(f"L{i}" for i in range(6))}
    assert any(d["page"] == 7 and "电容矩阵" in d["item"] for d in doc["deliverables"])
    assert [row["id"] for row in doc["checks"]] == [f"CK-{i:02}" for i in range(1, 16)]
    assert [row["page"] for row in doc["b2"]] == list(range(1, 36))
    assert {row["baseline"] for row in doc["b2"]} == {"QSC.26 B.2"}
    assert doc["b2"][1]["revision"] == "B.1"  # sheet revision differs from the collection
    sample = doc["b2"][14]
    assert sample["number"] == "QSC.26.H07.01" and sample["level"] == "L1"
    assert "H07" in sample["owner_hardware"] and "H05" in sample["related_hardware"]
    assert "间接关联" in sample["association"] and "电容矩阵" in sample["evidence"]
    assert "object_id" not in sample
    assert doc["b2_source"]["filename"].endswith("_B2.pdf")
    assert not any(item["sha256"] == doc["b2_source"]["sha256"] for item in doc["files"])


def test_reference_downloads_and_previews(requires_reference, client):
    files = {entry["id"]: entry for entry in client.get(API).json()["files"]}
    assert len(files) == 18
    assert {key for key, f in files.items() if f["group"] == "form"} == {f"form-{i:02}" for i in range(1, 11)}
    for key, item in files.items():
        assert item["available"]
        raw = client.get(item["download_url"])
        assert raw.status_code == 200 and len(raw.content) == item["bytes"]
        assert sha256(raw.content).hexdigest() == item["sha256"]
        assert raw.headers["content-disposition"].startswith("attachment;")
        assert quote(item["filename"]) in raw.headers["content-disposition"]
        assert raw.headers["content-type"].startswith(item["media_type"])
        preview = client.get(item["preview_url"])
        assert preview.status_code == 200
        assert preview.headers["content-disposition"] == "inline"
        assert preview.headers["x-content-type-options"] == "nosniff"
        assert preview.headers["content-type"].startswith(item["preview_media_type"])
        if item["filename"].endswith(".dxf"):
            assert preview.content.startswith(b"\x89PNG\r\n\x1a\n")
            expected = files["q1-png"]["sha256"] if key == "q1-dxf" else item["preview_sha256"]
            assert sha256(preview.content).hexdigest() == expected
        else:
            assert preview.content == raw.content
        if item["group"] == "form":
            assert preview.headers["content-type"].startswith("text/plain")
            assert raw.content.startswith(b"\xef\xbb\xbf")
        if key == "manual":
            assert preview.content.startswith(b"%PDF-")
        if key == "form-03":
            refs = list(csv.DictReader(io.StringIO(raw.content.decode("utf-8-sig"))))
            assert {row["单图源文件SHA256"] for row in refs} == {files["q1-dxf"]["sha256"]}


def test_reference_auth_and_allowlist(client, synthetic):
    for key in ("catalog", "catalog.json", "manual.pdf", "form-11", "B2", "MANUAL", "frame-a2.png",
                "manual%2F..%2Fcatalog", "..%5Ccatalog.json", "q1-png%00"):
        for operation in ("preview", "download"):
            assert client.get(f"{API}/files/{key}/{operation}").status_code == 404
    client.headers.pop("Authorization")
    for url in (API, API + "/files/manual/preview", API + "/files/form-01/download"):
        assert client.get(url).status_code == 401


def test_corrupt_artifacts_do_not_leak_or_hide_other_forms(client, synthetic):
    root = synthetic
    (root / "frame-a2.png").write_bytes(b"changed")
    (root / "form-01.csv").write_bytes(b"changed")
    (root / "manual.pdf").unlink()
    doc = client.get(API).json()
    assert doc["b2"] == [] and doc["b2_source"] is None
    assert len(doc["warnings"]) == 3 and len(doc["checks"]) == 1
    files = {entry["id"]: entry for entry in doc["files"]}
    assert not files["form-01"]["available"] and files["form-01"]["download_url"] is None
    assert files["frame-a2"]["available"] and files["frame-a2"]["preview_url"] is None
    assert client.get(files["frame-a2"]["download_url"]).status_code == 200
    for suffix in ("form-01/download", "form-01/preview", "manual/download", "frame-a2/preview"):
        assert client.get(f"{API}/files/{suffix}").status_code == 503
    (root / "catalog.json").write_bytes(b"{}")
    assert client.get(API).status_code == client.get(API + "/files/manual/preview").status_code == 503
