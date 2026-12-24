"""Native edits against actual A01 geometry. No live project or drawing store."""
from hashlib import sha256
import io
import json
from subprocess import TimeoutExpired
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from klayout import db
import pytest

from app.v2 import draft_native as native
from scripts import sq01_geometry as geo


def _gds(tmp, gap, **overrides):
    model = geo.geometry(dict(r1_q1_gap_um=gap, **overrides))
    path = tmp / "input.gds"
    geo.export_gds(model, path)
    return path.read_bytes()


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("a01-native")
    return _gds(tmp, 130), _gds(tmp, 160)


def _load(raw):
    layout = db.Layout()
    layout.read_bytes(raw)
    return layout


def _layer(layout, number):
    return db.Region(layout.top_cell().begin_shapes_rec(layout.find_layer(number, 0))).merged()


def test_native_oasis_and_delta_match_the_two_real_gds(pair):
    raw, summary = native.review_layout(*pair, 130, 160)
    assert summary["desktop_cli"] == bool(native._desktop())
    assert summary["before_gds_sha256"] == sha256(pair[0]).hexdigest()
    assert summary["after_gds_sha256"] == sha256(pair[1]).hexdigest()
    assert summary["sha256"] == sha256(raw).hexdigest()
    assert summary["added_um2"] == 39480
    assert summary["removed_um2"] == 42000
    assert summary["xor_um2"] == summary["stream_xor_um2"] == 81480
    with ZipFile(io.BytesIO(raw)) as package:
        assert package.namelist() == summary["files"]
        manifest = json.loads(package.read("manifest.json"))
        assert set(manifest["checksums"]) == set(package.namelist()) - {"manifest.json"}
        for filename, digest in manifest.pop("checksums").items():
            assert sha256(package.read(filename)).hexdigest() == digest
        assert manifest == {k: v for k, v in summary.items() if k not in {"files", "sha256"}}
        assert package.read("candidate.oas").startswith(b"%SEMI-OASIS")
        candidate = _load(package.read("candidate.oas"))
        overlay = _load(package.read("comparison.oas"))
        colors = ET.fromstring(package.read("comparison.lyp"))
    assert candidate.dbu == overlay.dbu == .001
    assert candidate.top_cell().name == geo.TOP
    assert candidate.cells() == 11
    assert {s.text for s in colors.iter("source")} == {"904/0@1", "905/0@1", "910/0@1", "911/0@1"}
    old, new = map(_load, pair)
    for n in range(900, 910):
        assert (_layer(new, n) ^ _layer(candidate, n)).is_empty()
    added = _layer(new, 904) - _layer(old, 904)
    removed = _layer(old, 904) - _layer(new, 904)
    assert (_layer(overlay, 910) ^ added).is_empty()
    assert (_layer(overlay, 911) ^ removed).is_empty()
    assert "NOT_MASK" in overlay.top_cell().name
    assert _layer(candidate, 904).separation_check(_layer(candidate, 905), 160000).is_empty()
    assert not _layer(candidate, 904).separation_check(_layer(candidate, 905), 160001).is_empty()


@pytest.mark.parametrize("old,new", [(50, 250), (249, 250), (160, 175), (160, 130), (130, 129)])
def test_library_alone_with_extremes_and_second_edits(tmp_path, monkeypatch, old, new):
    monkeypatch.setattr(native, "_desktop", lambda: None)
    streams = [_gds(tmp_path, gap) for gap in (old, new)]
    raw, summary = native.review_layout(*streams, old, new)
    assert not summary["desktop_cli"]
    assert summary["before_gap_um"] == old and summary["after_gap_um"] == new
    assert summary["xor_um2"] > 0
    assert (raw, summary) == native.review_layout(*streams, old, new)


def test_reject_bad_input_before_external_execution(tmp_path, pair, monkeypatch):
    monkeypatch.setattr(native, "_convert", lambda *_: pytest.fail("Invalid input reached CLI"))
    for initial, target in [(49, 160), (130.0, 160), (130, True), (130, 130), (130, 251), (130, 161)]:
        with pytest.raises(ValueError):
            native.review_layout(*pair, initial, target)
    for altered in [b"bad", b"\x00\x06\x00\x02" + b" " * (257*1024),
                    _gds(tmp_path, 160, xy_q1_gap_um=150)]:
        with pytest.raises(ValueError):
            native.review_layout(pair[0], altered, 130, 160)
    for layer in [998, 999]:
        damaged = _load(pair[1])
        damaged.top_cell().shapes(damaged.find_layer(layer, 0)).clear()
        with pytest.raises(ValueError):
            native.review_layout(pair[0], native._write(damaged), 130, 160)
    extra = _load(pair[1])
    extra.top_cell().shapes(extra.layer(920, 0)).insert(db.Box(0, 0, 1000, 1000))
    with pytest.raises(ValueError):
        native.review_layout(pair[0], native._write(extra), 130, 160)


def test_independent_native_edit_required(pair, monkeypatch):
    monkeypatch.setattr(native, "_edit", lambda source, *_: source)
    with pytest.raises(ValueError, match="904"):
        native.review_layout(*pair, 130, 160)


def test_cannot_fallback_if_desktop_command_fails(pair, monkeypatch, tmp_path):
    monkeypatch.setattr(native, "_desktop", lambda: tmp_path)

    def timed_out(args, **options):
        assert not options.get("shell") and options["timeout"] <= 10
        assert args == [str(tmp_path / "strm2oas.exe"), "--version"]
        raise TimeoutExpired(args, 8)

    monkeypatch.setattr(native.subprocess, "run", timed_out)
    with pytest.raises(ValueError, match="超时"):
        native.review_layout(*pair, 130, 160)


def test_cli_output_is_independently_checked(pair, monkeypatch, tmp_path):
    monkeypatch.setattr(native, "_desktop", lambda: tmp_path)

    def false_output(folder, temp, tool, *args, expected=0):
        if args == ("--version",):
            return b"0.30.7"
        if tool == "strm2oas":
            (temp / args[-1]).write_bytes(native._write(_load(pair[1]), oasis=True))
        elif tool == "strmxor":
            assert expected == 1
            bogus = db.Layout()
            bogus.create_cell("wrong").shapes(bogus.layer(904, 0)).insert(db.Box(1, 2, 3, 4))
            (temp / args[-1]).write_bytes(native._write(bogus, oasis=True))

    monkeypatch.setattr(native, "_batch", false_output)
    with pytest.raises(ValueError, match="命令行差异"):
        native.review_layout(*pair, 130, 160)
