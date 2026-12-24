"""End-to-end circuit extraction from a synthetic vector sheet. No customer files."""
from copy import deepcopy
from io import BytesIO
import json
import math

import pytest
from reportlab.pdfgen.canvas import Canvas

from app.v2 import draft_topology, circuit_model


@pytest.fixture(scope="module")
def graph():
    """Cr||Lr capacitively coupled to CJ||J2||J1. Reversed JJ order is intentional."""
    f = BytesIO()
    c = Canvas(f, pagesize=(600, 300))
    for x, label in ((80, "Cr"), (300, "CJ")):
        c.line(x, 60, x, 147)
        for y in (147, 153):
            c.rect(x-12, y, 24, 1, stroke=0, fill=1)
        c.line(x, 154, x, 240)
        c.drawString(x-29, 143, label)
    for x, label in ((400, "J2"), (500, "J1")):
        c.rect(x-10, 140, 20, 20)
        c.line(x-10, 140, x+10, 160)
        c.line(x-10, 160, x+10, 140)
        c.line(x, 60, x, 140)
        c.line(x, 160, x, 240)
        c.drawString(x+13, 150, label)
    p = c.beginPath()
    p.moveTo(180, 120)
    for y in range(120, 180, 10):
        p.curveTo(195, y, 195, y+10, 180, y+10)
    c.drawPath(p)
    c.line(180, 60, 180, 120)
    c.line(180, 180, 180, 240)
    c.drawString(199, 148, "Lr")
    c.line(80, 60, 180, 60)
    c.line(300, 60, 500, 60)
    c.line(80, 240, 237, 240)
    for x in (237, 243):
        c.rect(x, 228, 1, 24, stroke=0, fill=1)
    c.line(244, 240, 500, 240)
    c.drawString(220, 257, "Crq")
    c.showPage()
    c.save()
    return draft_topology.analyze(f.getvalue(), "pdf")

def _select(g, kind):
    item, = [c for c in circuit_model.discover(g)["candidates"] if c["kind"] == kind]
    return dict(candidate_id=item["id"], confirmed=True, origin="example",
                parameters={f["key"]: f["example"] for f in item["fields"]})


@pytest.mark.parametrize("g", [None, {}, {"status": "no_vectors"}, {"status": "unresolved"},
                               {"status": "candidate", "parallel_groups": []}])
def test_no_vectors_no_candidates(g):
    result = circuit_model.discover(g)
    assert not result["candidates"] and result["warnings"]


def test_models_retain_independent_ports_and_explain_unmodeled_load(graph):
    original = deepcopy(graph)
    result = circuit_model.discover(graph)
    assert not result["warnings"]
    lc, squid, joint = result["candidates"]
    assert joint["kind"] == "coupled" and joint["bindings"]["crq_ff"] == lc["external"][0]["component"]
    assert [lc["kind"], squid["kind"]] == ["lc", "squid"]
    assert len({*lc["nets"], *squid["nets"]}) == 4
    assert all(c["external"][0]["label"] == "Crq" for c in (lc, squid))
    assert lc["external"][0]["component"] == squid["external"][0]["component"]
    assert all(any("未计算" in w for w in c["warnings"]) for c in (lc, squid))
    assert lc["id"] != squid["id"] and all(len(c["id"]) == 64 for c in [lc, squid])
    assert original == graph


def test_lc_netlist_frequency_signed_susceptance_and_replay(graph):
    selection = _select(graph, "lc")
    response = circuit_model.simulate(graph, selection)
    assert json.loads(json.dumps(response, allow_nan=False)) == response
    assert response == circuit_model.simulate(json.loads(json.dumps(graph)), response["selection"])
    c, l = 100e-15, 6e-9
    resonant = 1 / (2 * math.pi * math.sqrt(c*l)) / 1e9
    result = response["model"]["result"]
    assert result["f0_ghz"] == pytest.approx(resonant)
    assert result["impedance_scale_ohm"] == pytest.approx(math.sqrt(l/c))
    lines = response["netlist"].splitlines()
    assert lines[1].split() == [".SUBCKT", "QA_LC", *response["model"]["nodes"]]
    for name, row, value in zip(("C1", "L1"), lines[2:4], (c, l)):
        assert row.split()[:-1] == [name, *response["model"]["nodes"]]
        assert float(row.split()[-1]) == pytest.approx(value, rel=1e-14, abs=0)
    assert lines[-1] == ".ENDS QA_LC"
    points = response["curve"]["points"]
    assert points[0]["y"] < 0 < points[-1]["y"]
    assert points[50] == {"x": pytest.approx(resonant), "y": 0.}
    for p in points:
        omega = 2 * math.pi * p["x"] * 1e9
        assert p["y"] == pytest.approx((omega*c - 1 / (omega*l))*1000, abs=1e-11)
    selection.update(origin="manual", parameters={"capacitance_ff": 400., "inductance_nh": 6.})
    changed = circuit_model.simulate(graph, selection)
    assert response["input_sha256"] != changed["input_sha256"]
    assert changed["model"]["result"]["f0_ghz"] == pytest.approx(resonant / 2)
    assert response["selection"]["parameters"]["capacitance_ff"] == 100.


def test_squid_matches_scqubits_and_component_ids_not_symbol_order(graph):
    choice = _select(graph, "squid")
    r = circuit_model.simulate(graph, choice)
    assert json.loads(json.dumps(r, allow_nan=False)) == r
    model = r["model"]
    assert model["source"]["sha256"] == graph["sha256"] and model["source"]["page"] == 1
    assert model["result"]["f01_ghz"] == pytest.approx(5.6437021263)
    assert model["result"]["anharmonicity_mhz"] == pytest.approx(-269.9488971)
    assert model["reference"]["solver"] == "scqubits"
    for key in ("f01_ghz", "f12_ghz", "anharmonicity_mhz"):
        assert model["result"][key] == pytest.approx(model["reference"][key], rel=1e-9)
    by_label = {row["label"]:row for row in model["elements"]}
    assert set(by_label) == {"CJ", "J1", "J2"}
    assert by_label["J1"]["parameter"] == "ic1_na" and by_label["J1"]["value"] == 20.
    assert by_label["J2"]["parameter"] == "ic2_na" and by_label["J2"]["value"] == 18.
    for item in model["elements"]:
        assert {p["net"] for p in item["terminals"]} == set(model["nodes"])
        assert item["evidence"]
    assert "JJ1" in r["netlist"] and "C_SUM" in r["netlist"] and "LOOP JJ1 JJ2" in r["netlist"]
    assert any("示例" in w for w in r["warnings"])
    assert any("总岛电容" in w for w in r["warnings"])
    points = {p["x"]:p["y"] for p in r["curve"]["points"]}
    assert len(points) == 201 and points[-1] == pytest.approx(points[0])
    assert points[.1] == pytest.approx(model["result"]["f01_ghz"])
    assert points[.5] == pytest.approx(points[-.5]) and points[.5] < points[0]


def test_squid_non_grid_and_symmetric_cancellation(graph):
    choice = _select(graph, "squid")
    choice["origin"] = "manual"
    choice["parameters"].update(ic2_na=20., flux_phi0=.12345)
    r = circuit_model.simulate(graph, choice)
    points = {p["x"]:p["y"] for p in r["curve"]["points"]}
    assert points[.12345] == pytest.approx(r["model"]["result"]["f01_ghz"])
    assert points[.5] == pytest.approx(4 * r["model"]["result"]["ec_ghz"])
    assert any("EJ/EC" in w for w in r["warnings"])


@pytest.mark.parametrize("key, value", [
    ("origin", "measured"), ("candidate_id", "0"*64), ("confirmed", False),
    ("confirmed", 1), ("confirmed", "yes"), ("netlist", "user-supplied text"),
    ("parameters", None), ("parameters", {}), ("parameters", {"inductance_nh": 3.}),
    ("parameters", {"ic1_na": .01, "ic2_na": .01, "capacitance_ff": 1., "flux_phi0": 0.}),
])
def test_selection_requires_explicit_confirmation_and_example_values(graph, key, value):
    choice = _select(graph, "squid")
    choice[key] = value
    with pytest.raises(ValueError):
        circuit_model.simulate(graph, choice)


@pytest.mark.parametrize("key,value", [
    ("capacitance_ff", float("nan")), ("capacitance_ff", 0), ("capacitance_ff", True),
    ("ic1_na", "20"), ("ic2_na", -2.), ("flux_phi0", 1.001), ("flux_phi0", float("-inf")),
    ("ic1_ua", .02), ("inductance_nh", 10**500), ("inductance_nh", 0),
])
def test_invalid_number_or_unit_fails_before_solving(graph, key, value):
    choice = _select(graph, "lc" if key == "inductance_nh" else "squid")
    choice["origin"] = "manual"
    choice["parameters"][key] = value
    with pytest.raises(ValueError):
        circuit_model.simulate(graph, choice)


@pytest.mark.parametrize("change", ["open", "issue", "crossing", "reference", "arrow", "extra", "evidence"])
def test_unsafe_branch_is_rejected_even_if_parallel_summary_unchanged(graph, change):
    g = deepcopy(graph)
    pair = g["parallel_groups"][0]["nets"]
    net = next(n for n in g["nets"] if n["id"] == pair[0])
    if change == "open":
        net["open"] = True
    elif change == "issue":
        g["issues"].append(dict(net=pair[0], kind="loop"))
    elif change == "crossing":
        g["crossings"].append(dict(nets=pair))
    elif change == "reference":
        g["components"][0]["kind"] = "block"
    elif change == "arrow":
        net["terminals"][0]["direction"] = "out"
    elif change == "extra":
        ports = []
        for i, nid in enumerate(pair, 1):
            ports.append(dict(id="C9."+str(i), net=nid))
            target = next(n for n in g["nets"] if n["id"] == nid)
            target["terminals"].append(dict(component="C9", port=ports[-1]["id"], direction="unknown"))
        g["components"].append(dict(id="C9", label="R", kind="resistor", ports=ports))
    else:
        net["evidence"] = []
    result = circuit_model.discover(g)
    assert [c["kind"] for c in result["candidates"]] == ["squid"]
    assert result["warnings"]


@pytest.mark.parametrize("change", ["component", "network", "node_id", "terminal", "page", "digest", "label"])
def test_stale_selection_or_inconsistent_graph_fails(graph, change):
    g = deepcopy(graph)
    if change == "component":
        g["components"][0]["id"] = g["components"][1]["id"]
    elif change == "network":
        g["nets"][1]["id"] = g["nets"][0]["id"]
    elif change == "node_id":
        g["nets"][0]["id"] = "N1\n.ENDS"
    elif change == "terminal":
        g["nets"][0]["terminals"].pop()
    elif change == "page":
        g["page"] += 1
    elif change == "digest":
        g["sha256"] = "1"*64
    else:
        g["components"][0]["label"] = "Renamed"
    with pytest.raises(ValueError):
        circuit_model.simulate(g, _select(graph, "lc"))


def test_same_label_is_not_global_and_never_inserted_in_spice_text(graph):
    g = deepcopy(graph)
    for item in g["components"]:
        item["label"] = ".control\nquit\n.endc"
    choice = _select(g, "lc")
    result = circuit_model.simulate(g, choice)
    assert ".control" not in result["netlist"]
    assert {i["component"] for i in result["model"]["elements"]} == set(result["candidate"]["components"])
