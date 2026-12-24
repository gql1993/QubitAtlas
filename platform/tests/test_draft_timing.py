"""Timing evidence from authored fixtures. No project files required."""
from hashlib import sha256
import io
import math
from xml.etree import ElementTree

import ezdxf
from ezdxf.lldxf.tagwriter import TagCollector
import pytest

from app.v2.draft_timing import edit, recognize


def _dump(doc):
    out = io.StringIO()
    doc.write(out)
    return doc.encode(out.getvalue())


def _doc(raw):
    return ezdxf.read(io.StringIO(raw.decode("utf-8")))


def _example(kind="rabi"):
    # Different handles, origin, scale, INSUNITS and heights from the project.
    doc = ezdxf.new("R2010", setup=["linetypes"])
    doc.units = ezdxf.units.MM
    for layer in ("BASE", "CLK", "TEXT", "WAVE"):
        doc.layers.add(layer)
    m = doc.modelspace()
    title = {"rabi": "Rabi", "t1": "T1", "t2star": "T2*"}[kind]
    text = {"layer": "TEXT"}
    base = {"layer": "BASE"}
    m.add_text(title + " timing diagram", height=5, dxfattribs=text).set_placement((10, 180))
    times = [0, 50] if kind == "rabi" else [0, 50, 100, 150]
    times.append(times[-1]+2000)

    def x(t):
        return 10+2*t

    end = 90 if kind == "rabi" else 200
    for t in times:
        tx = x(t if t < 2000 else end+10)
        m.add_text(str(t), height=3, dxfattribs=text).set_placement((tx, -9))
        m.add_line((tx, -4), (tx, 4), dxfattribs=base)
    for label, y in zip(("CLK", "XY", "Z", "READ IN", "READ OUT", "TIME (ns)"), (150, 120, 90, 60, 30, 0)):
        m.add_text(label, height=4, dxfattribs=text).set_placement((-45, y))
        for a, b in [(-10, -4), (-2, end), (end+2, end+40), (end+42, end+48)]:
            m.add_line((x(a), y), (x(b), y), dxfattribs=base)
    for t0 in (0, end+2):
        m.add_lwpolyline([(x(t0), 155), (x(t0+5), 155), (x(t0+5), 150), (x(t0+10), 150)],
                         dxfattribs={"layer": "CLK"})

    def signal(points, row):
        m.add_lwpolyline([(x(t), row+a) for t, a in points], dxfattribs={"layer": "WAVE", "linetype": "DASHED"})
        m.add_lwpolyline([(x(t), row+a*math.sin(t*math.pi)) for t, a in points], dxfattribs={"layer": "WAVE"})

    envelope = []
    for start in ([0, 122] if kind == "t2star" else [0]):
        width = 40 if kind == "rabi" else 20
        for i in range(481):
            peak = 8*(math.exp(-((i/80-3)**2)/2) - math.exp(-4.5))/(1-math.exp(-4.5))
            envelope.append((start + i*width/480, peak))
    signal(envelope + [(end-1, 0)], 120)
    read = {"rabi": 42, "t1": 122, "t2star": 144}[kind]
    for onset, row in [(read, 60), (read+30, 30)]:
        signal([(0, 0), (onset, 0), (onset+.1, 4), (end-1, 4)], row)
    return _dump(doc)


@pytest.fixture(scope="module")
def original():
    return _example()


def test_infer_axis_from_first_segment_only_and_preserve_geometry(original):
    info = recognize(original)
    assert info["kind"] == "rabi" and info["editable"]
    assert info["source_sha256"] == sha256(original).hexdigest() and not info["working_copy"]
    assert info["drawing_unit"] == "mm" and info["time_scale"]["unit"] == "ns"
    assert info["time_scale"]["drawing_units_per_ns"] == 2
    assert info["time_scale"]["post_break_tick"] == {"ns": 2050, "x": 210}
    assert info["pulses"] == [{"start_ns": 0., "width_ns": 40., "end_ns": 40.}]
    assert info["editable_range_ns"] == [1., 42.]
    assert info["normalized_area"] == pytest.approx(.4100901753809476, abs=1e-12)
    assert (info["read_start_ns"], info["read_out_start_ns"]) == (42, 72)
    result = edit(original, 32)
    assert result["before"] == info and result["after"] == recognize(result["dxf"])
    assert result["after"]["pulse_ns"] == 32 and result["after"]["working_copy"]
    assert result["after"]["source_sha256"] == sha256(result["dxf"]).hexdigest()
    assert result["mime"] == "image/svg+xml" and ElementTree.fromstring(result["preview"]).tag.endswith("svg")
    before, after = _doc(original), _doc(result["dxf"])
    for entity in before.modelspace():
        h = entity.dxf.handle
        assert (TagCollector.dxftags(entity) != TagCollector.dxftags(after.entitydb[h])) == (h in info["xy_handles"])
    assert len(after.modelspace()) == len(before.modelspace()) + 1
    # The envelope maximum stays put in height, but now occurs at t=16 ns.
    envelope, carrier = (after.entitydb[h] for h in info["xy_handles"])
    assert tuple(envelope[240][:2]) == pytest.approx((42,128))
    # The carrier has 16 periods at 32 ns. A naive stretch would retain 20.
    assert sum(p[1] <= 120.000001 < q[1] for p, q in zip(carrier, list(carrier)[1:])) == 16
    for new_width in (1., 42., 11.129, 40.):
        result = edit(result["dxf"], new_width)
        assert result["after"]["pulse_ns"] == new_width
        stamps = _doc(result["dxf"]).modelspace().query('TEXT[layer=="QA_DRAFT"]')
        assert len(stamps) == 1 and "NOT FOR RELEASE" in stamps[0].dxf.text


@pytest.mark.parametrize("width", [None, "30", True, 0, -1, .99, 40, 42.001, 1.0001, math.nan, math.inf])
def test_reject_ambiguous_or_overlapping_widths(original, width):
    with pytest.raises(ValueError):
        edit(original, width)


@pytest.mark.parametrize("kind,starts,read", [("t1", [0], 122), ("t2star", [0, 122], 144)])
def test_relaxation_and_ramsey_are_read_only(kind, starts, read):
    raw = _example(kind)
    info = recognize(raw)
    assert info["kind"] == kind and not info["editable"]
    assert [p["start_ns"] for p in info["pulses"]] == starts
    assert all(p["width_ns"] == 20 for p in info["pulses"])
    assert info["read_start_ns"] == read
    with pytest.raises(ValueError, match="仅支持 Rabi"):
        edit(raw, 15)


@pytest.mark.parametrize("error", ["missing_tick", "wrong_unit", "ambiguous", "wrong_tick", "out_of_plane",
                                   "extra_unlabelled_tick", "swapped_tick_lengths", "backward_clock",
                                   "clock_before_origin", "readout_before_onset", "irregular_samples",
                                   "unexpected_entity", "wrong_envelope", "wrong_carrier", "hidden", "relabel",
                                   "missing_clock", "wrong_baseline", "mislabel"])
def test_refuse_to_guess_damaged_timings(original, error):
    doc = _doc(original)
    m = doc.modelspace()
    xy = m.query('LWPOLYLINE[layer=="WAVE"]')
    if error == "missing_tick":
        m.delete_entity(m.query('TEXT[text=="50"]').first)
    elif error == "wrong_unit":
        m.query('TEXT[text=="TIME (ns)"]').first.dxf.text = "TIME (µs)"
    elif error == "ambiguous":
        m.add_entity(xy[0].copy())
    elif error == "wrong_tick":
        m.query('TEXT[text=="50"]').first.dxf.text = "75"
    elif error == "extra_unlabelled_tick":
        m.add_line((40, -4), (40, 4), dxfattribs={"layer": "BASE"})
    elif error == "swapped_tick_lengths":
        m.query("LINE").first.dxf.end = (10, 3)
        m.query("LINE").first.dxf.start = (10, -3)
    elif error == "backward_clock":
        m.query('LWPOLYLINE[layer=="CLK"]').first[1] = (5, 155)
    elif error == "clock_before_origin":
        m.query('LWPOLYLINE[layer=="CLK"]').first[0] = (5, 155)
    elif error == "readout_before_onset":
        xy[3][1] = (94, 61)
    elif error == "irregular_samples":
        # Keep both paired samples on their analytic curves to isolate sampling density.
        t = 2.02
        amplitude = 8*(math.exp(-18*(t/40-.5)**2)-math.exp(-4.5))/(1-math.exp(-4.5))
        xy[0][24] = (10+2*t, 120+amplitude)
        xy[1][24] = (10+2*t, 120+amplitude*math.sin(t*math.pi))
    elif error == "out_of_plane":
        xy[0].dxf.elevation = 2
    elif error == "unexpected_entity":
        m.add_circle((0, 0), 1)
    elif error == "wrong_envelope":
        xy[0][24] = (14., 120.5)
    elif error == "wrong_carrier":
        xy[1][24] = (14., 120.5)
    elif error == "hidden":
        doc.layers.get("CLK").off()
    elif error == "relabel":
        m.query('TEXT[text=="Rabi timing diagram"]').first.dxf.text = "T2* timing diagram"
    elif error == "missing_clock":
        m.delete_entity(m.query('LWPOLYLINE[layer=="CLK"]').first)
    elif error == "wrong_baseline":
        m.delete_entity(next(e for e in m.query("LINE") if e.dxf.start.y == 120))
    elif error == "mislabel":
        m.query('TEXT[text=="Rabi timing diagram"]').first.dxf.text = "T1 timing diagram"
    with pytest.raises(ValueError):
        recognize(_dump(doc))


@pytest.mark.parametrize("layer", ["WAVE", "QA_DRAFT"])
def test_locked_layers_remain_read_only(original, layer):
    doc = _doc(original)
    if layer not in doc.layers:
        doc.layers.add(layer)
    doc.layers.get(layer).lock()
    raw = _dump(doc)
    info = recognize(raw)
    assert not info["editable"] and info["editable_range_ns"] == []
    assert info["pulse_ns"] == 40 and any("锁定" in note for note in info["notes"])
    with pytest.raises(ValueError, match="锁定"):
        edit(raw, 32)


def test_pulse_edit_limit_accounts_for_source_resolution(original):
    doc = _doc(original)
    for trace in doc.modelspace().query('LWPOLYLINE[layer=="WAVE"]')[:2]:
        points = trace.get_points("xy")
        reduced = []
        for i in range(321):
            t = i / 8
            amplitude = 8*(math.exp(-18*(t/40-.5)**2)-math.exp(-4.5))/(1-math.exp(-4.5))
            if trace.dxf.linetype != "DASHED":
                amplitude *= math.sin(math.pi*t)
            reduced.append((10 + 2*t, 120 + amplitude))
        trace.set_points(reduced + [points[-1]])
    raw = _dump(doc)
    assert recognize(raw)["editable_range_ns"] == [1., 40.]
    with pytest.raises(ValueError, match="1 至 40"):
        edit(raw, 41)
    assert edit(raw, 32)["after"]["read_start_ns"] == 42


@pytest.mark.parametrize("raw", [b"", b"plain text", b"a"*2_097_153, b"\x00\x00"],
                         ids=["empty", "non_dxf", "oversized", "binary"])
def test_reject_invalid_files(raw):
    with pytest.raises(ValueError):
        recognize(raw)
