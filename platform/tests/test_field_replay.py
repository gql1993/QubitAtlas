"""The independent verifier must detect a modified field or a mislinked design."""
import json

import pytest
from pydantic import ValidationError

from app.v2 import device_solver, design_study, field_study
from scripts import check_qubit_field


def _write(path, report):
    path.write_text(json.dumps({**report, "sha256": device_solver.digest(report)}), encoding="utf-8")


def test_replay_both_meshes_and_design_reference(tmp_path):
    controls = field_study.defaults()
    controls["grid"] = 256
    controls["circuit"].update(termination="floating_both", junction_ff=3.5)
    layers = {"q1": [1, 0], "r1": [2, 0], "xy": [3, 0], "ground": None}
    controls["geometry"] = {"source": "gds", "file_id": "synthetic", "sha256": "0"*64, "layers": layers}
    shape = {"side_um": 400., "origin_um": [-100., -100.], "layers": layers, "polygons_um": {
        "q1": [[[-60, 10], [50, 10], [50, 130], [-60, 130]]],
        "r1": [[[100, 50], [200, 50], [230, 190], [130, 190]]],
        "xy": [[[115, 0], [230, 0], [230, -50], [115, -50]]],
    }}
    report = field_study.assemble(shape, {"project_id": "PRJ-SQ01", **controls})
    digest = report.pop("sha256")
    energy = report["energy"]
    assert energy["can_transfer"] and report["mesh"]["coarse_matrix_ff"]
    source, linked = tmp_path/"study.json", tmp_path/"design.json"
    _write(source, report)
    design = {"field_reference_sha256": digest, "inputs": energy["inputs"].copy(),
              "mode": "manual", "baseline": energy["spectrum"]}
    _write(linked, design)
    assert "design link verified" in check_qubit_field.verify(source, linked)
    design["inputs"]["ic1_na"] += 1.
    _write(linked, design)
    with pytest.raises(ValueError, match="operating point"):
        check_qubit_field.verify(source, linked)
    report["matrix_ff"][1][2] -= 1.
    _write(source, report)
    with pytest.raises(AssertionError):
        check_qubit_field.verify(source)
    source.write_text('{"sha256":"tampered"}', encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        check_qubit_field.verify(source)


def test_manual_only_reference():
    cfg = design_study.defaults({"objects": []})
    settings = dict(project_id="PRJ-SQ01", mode="manual", field_reference_sha256="a"*64,
                    scans=cfg["scans"], inputs=cfg["inputs"])
    design_study.Study(**settings)
    with pytest.raises(ValidationError):
        design_study.Study(**{**settings, "mode": "example", "inputs": None})
    with pytest.raises(ValidationError):
        design_study.Study(**{**settings, "field_reference_sha256": "unknown"})
