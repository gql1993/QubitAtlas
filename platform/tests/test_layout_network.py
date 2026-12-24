"""Labelled layout coupons demonstrate positive and negative connectivity cases."""
import gdstk
import pytest
from pydantic import ValidationError

from app.v2.device_solver import digest
from scripts.check_layout_network import Network, audit


def coupon(tmp_path, *, bridge=True, short=False, missed=False):
    lib = gdstk.Library()
    top = lib.new_cell("COUPON")
    def box(layer, a, b, u, v):
        top.add(gdstk.rectangle((a,b),(u,v),layer=layer))
    box(1, 5, 45, 30, 55)
    box(1, 70, 45, 95, 55)
    box(1, 45, 5, 55, 95)
    if short:
        box(1, 25, 45, 55, 55)
    box(4, 10, 10, 90, 90)  # negative ground, one opening
    if bridge:
        box(2,15,45,85,55)
        box(3,19,48,22,52)
        box(3,79,48,81,55 if missed else 52)
    path = tmp_path/"test.gds"
    lib.write_gds(str(path))
    rules = {
        "rule_revision":"trial", "topcell":"COUPON","frame_um":[0,0,100,100],
        "min_width_um":2, "min_spacing_um":2, "via_enclosure_um":1,
        "metals":[{"name":"base","layers":[[1,0]]},{"name":"gnd","layers":[[4,0]],"negative":True}],
        "pins":[{"name":name,"net":net,"level":level,"xy_um":point}
                for name,net,level,point in [
                    ("left","READ","base",[8,50]), ("right","READ","base",[92,50]),
                    ("top","XY","base",[50,92]), ("bottom","XY","base",[50,8]),
                    ("ground","GROUND","gnd",[5,50])]],
    }
    if bridge:
        rules["metals"].append({"name":"upper","layers":[[2,0]]})
        rules["vias"]=[{"layer":[3,0],"levels":["base","upper"]}]
    return path.read_bytes(),rules


def test_bridge_same_layer_nets_and_negative_ground(tmp_path):
    raw, settings = coupon(tmp_path)
    report = audit(raw,Network(**settings))
    assert report.pop("sha256") == digest(report)
    assert report["geometry_status"]=="trial_checks_pass"
    assert len(report["components"])==3 and len(report["via_links"])==2
    by_net={m["nets"][0]:m for m in report["components"]}
    assert by_net["READ"]["levels"]==["base","upper"]
    assert by_net["XY"]["levels"]==["base"]
    assert by_net["GROUND"]["holes"]==1
    assert "Q1" in report["missing_sq01_networks"]


@pytest.mark.parametrize("changes,expected", [
    ({"short":True},"short"), ({"bridge":False},"open"), ({"missed":True},"via_not_enclosed")
])
def test_unsafe_topologies(tmp_path,changes,expected):
    raw, settings = coupon(tmp_path,**changes)
    result = audit(raw,Network(**settings))
    assert result["geometry_status"]=="review"
    assert expected in {r["code"] for r in result["findings"]}


def test_limits_and_ambiguous_map(tmp_path):
    raw, settings = coupon(tmp_path)
    settings["pins"][-1]["xy_um"]=[50,50]
    settings["min_width_um"]=11
    result = audit(raw, Network(**settings))
    assert {"pin_not_inside","unlabelled_island","min_width"} <= {r["code"] for r in result["findings"]}
    settings["metals"][-1]["layers"] = [[1,0]]
    with pytest.raises(ValidationError):
        Network(**settings)
    settings["metals"][-1]["layers"] = [[8,0]]
    with pytest.raises(ValueError,match="Unmapped"):
        audit(raw, Network(**settings))
