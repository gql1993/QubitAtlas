"""Test digest gating and preview fallbacks without distributing the source DWGs."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import prepare_dwg_previews as preview


@pytest.fixture
def artifact(tmp_path, monkeypatch):
    data = b"synthetic test double only"
    digest = hashlib.sha256(data).hexdigest()
    for number in preview.DWG_NUMBERS:
        monkeypatch.setitem(preview.DIGESTS, number, digest)
    source = tmp_path / "artifacts" / digest[:2] / digest
    source.parent.mkdir(parents=True)
    source.write_bytes(data)
    return source


def _reader(source, version="AC1032", extra="LINE"):
    def read(path):
        assert Path(path) != source and Path(path).read_bytes() == source.read_bytes()
        entities = [
            SimpleNamespace(dxftype="MTEXT", handle=0x3A3, dxf={"text": "合成\n测试"}),
            SimpleNamespace(dxftype=extra),
        ]
        return SimpleNamespace(
            version=version, modelspace=lambda: SimpleNamespace(iter_entities=lambda: iter(entities))
        )

    return SimpleNamespace(read=read)


def test_only_known_measurement_dwgs_are_read(artifact, tmp_path):
    assert len(set(preview.DWG_NUMBERS)) == 9
    with pytest.raises(ValueError, match="白名单"):
        preview._prepare_one(tmp_path, "SQ01-MEAS-PDF", None)
    artifact.write_bytes(b"changed")
    with pytest.raises(ValueError, match="摘要"):
        preview._prepare_one(tmp_path, preview.BLOCKS[0], None)
    assert not (tmp_path / "previews").exists()


@pytest.mark.parametrize(
    "number, version, extra, warning",
    [
        ("SQ01-RB-BLOCK", "AC1032", "OLE2FRAME", "嵌入"),
        ("SQ01-MEAS-SCHEMATIC", "AC1014", "LINE", "错位"),
        ("SQ01-JJ-ROOM-BLOCK", "AC1032", "UNKNOWN", "实体组合"),
    ],
)
def test_text_retained_when_rendering_is_unsafe(artifact, tmp_path, number, version, extra, warning):
    metadata = preview._prepare_one(tmp_path, number, _reader(artifact, version, extra))
    assert metadata["source_version"] == version
    assert metadata["texts"] == [{"handle": "3A3", "text": "合成\n测试"}]
    assert warning in metadata["warnings"][-1]
    assert metadata["png_sha256"] is None
    assert not list((tmp_path / "previews").glob("*.png"))


def test_font_error_keeps_text_only(artifact, tmp_path, monkeypatch):
    def no_font(*args):
        raise ValueError("缺少预览字体")

    monkeypatch.setattr(preview, "_render_block", no_font)
    metadata = preview._prepare_one(tmp_path, preview.BLOCKS[0], _reader(artifact))
    assert metadata["texts"] and "字体" in metadata["warnings"][-1]
    assert metadata["png_sha256"] is None


def test_hash_linked_pair_and_idempotent_publication(artifact, tmp_path, monkeypatch):
    def render(reader, source, counts):
        assert counts == {"MTEXT": 1, "LINE": 1}
        return b"test png"

    monkeypatch.setattr(preview, "_render_block", render)
    for _ in range(2):
        preview._prepare_one(tmp_path, preview.BLOCKS[0], _reader(artifact))
    directory = tmp_path / "previews"
    index = json.loads((directory / f"{artifact.name}.dwg.json").read_bytes())
    png = (directory / f"{artifact.name}.dwg.png").read_bytes()
    assert index["sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest() == artifact.name
    assert index["png_sha256"] == hashlib.sha256(png).hexdigest()
    assert len(list(directory.iterdir())) == 2
