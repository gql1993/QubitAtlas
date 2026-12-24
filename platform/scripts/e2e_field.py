"""Exercise the SQ-01 field workflow against an isolated A01 fixture and SQLite DB.

From platform/ run python -X utf8 scripts/e2e_field.py. No production URL is accepted.
"""

from __future__ import annotations

import csv
from hashlib import sha256
import io
import json
import math
import os

from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_spectroscopy import temporary_site
else:
    from e2e_spectroscopy import temporary_site

from app.v2 import device_concept
from app.v2.device_solver import digest
from scripts import sq01_geometry


def setup(root):
    folder = root / "reference" / device_concept.DIRECTORY
    folder.mkdir(parents=True)
    model = sq01_geometry.geometry()
    model.update(sources={"pdf": {"sha256": "0"*64, "pages": {}}}, target_ranges={})
    (folder / device_concept.FILES["manifest"][0]).write_text(json.dumps(model), encoding="utf8")
    sq01_geometry.export_gds(model, folder / device_concept.FILES["gds"][0])
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    (folder / "checksums.json").write_text(json.dumps(hashes), encoding="utf8")


def exercise(page, url):
    endpoint = url + "/v1/device"

    def download(button):
        with page.expect_download() as asset:
            page.click(button)
        return asset.value.path().read_bytes()

    def rows(button):
        return list(csv.DictReader(io.StringIO(download(button).decode("utf-8-sig"))))

    def solve(action, pct):
        with page.expect_response(endpoint + "/field") as response:
            action()
        reply = response.value
        assert reply.ok, reply.text()
        assert reply.request.method == "POST"
        assert reply.request.post_data_json["geometry"]["q1_arm_pct"] == pct
        raw = download("#qf-json")
        assert raw == reply.body()
        report = json.loads(raw)
        expected = report.pop("sha256")
        assert digest(report) == expected
        report["sha256"] = expected
        assert report["request"] == reply.request.post_data_json
        assert report["geometry"]["q1_arm_pct"] == pct
        assert report["energy"]["status"] == "predicted"
        assert report["energy"]["convergence"]["passed"]
        assert page.is_visible("#qf-output")
        assert page.locator("#qf-matrix td").count() == 9
        mesh = report["mesh"]
        matrices = {mesh["grid"]: report["matrix_ff"], mesh["coarse_grid"]: mesh["coarse_matrix_ff"]}
        names = report["solver"]["terminal_order"]
        exported = rows("#qf-csv")
        assert names == ["Q1", "R1", "XY"] and len(exported) == 6
        assert {(int(r["grid"]), r["row_terminal"]) for r in exported} == {
            (grid, name) for grid in matrices for name in names
        }
        for row in exported:
            matrix = matrices[int(row["grid"])]
            assert row["report_sha256"] == expected
            assert [float(row[n + "_ff"]) for n in names] == matrix[names.index(row["row_terminal"])]
        return report

    baseline = solve(lambda: page.goto(url + "/ui/#device/OBJ-Q1/field"), 100)
    assert baseline["energy"]["capacitance_ff"] > 1000.
    assert not baseline["energy"]["can_transfer"] and page.is_disabled("#qf-design")

    images = set()
    for port in ("Q1", "R1", "XY"):
        page.click(f'[data-port="{port}"]')
        assert page.get_attribute(f'[data-port="{port}"]', "aria-pressed") == "true"
        for kind in ("potential", "field"):
            page.click(f'[data-map="{kind}"]')
            assert page.get_attribute(f'[data-map="{kind}"]', "aria-pressed") == "true"
            images.add(page.eval_on_selector("#qf-canvas", "el => el.toDataURL()"))
    assert len(images) == 6
    page.click('[data-qf-switch="R1"]')
    assert page.get_attribute('[data-port="R1"]', "aria-pressed") == "true"
    position = page.inner_text("#qf-coordinate")
    page.press("#qf-canvas", "ArrowRight")
    assert position != page.inner_text("#qf-coordinate")
    field = baseline["field"]
    sample = next(s for s in field["excitations"] if s["terminal"] == "R1")
    points = rows("#qf-samples")
    assert len(points) == field["size"]**2
    x0, y0 = baseline["geometry"]["origin_um"]
    pitch = baseline["geometry"]["side_um"] / field["size"]
    for i, point in enumerate(points):
        y, x = divmod(i, field["size"])
        assert point["excited_1v"] == "R1"
        assert float(point["x_um"]) == x0 + (x+.5)*pitch
        assert float(point["y_um"]) == y0 + (y+.5)*pitch
        assert point["metal"] == ("none", "Q1", "R1", "XY", "ground")[field["mask"][y][x]]
        assert float(point["potential_z0_v"]) == sample["potential_v"][y][x]
        assert float(point["field_kv_m"]) == sample["field_kv_m"][y][x]
        assert float(point["field_z_um"]) == field["z_um"]

    page.fill("#qf-q1_arm_pct", "50")
    assert page.is_hidden("#qf-output")
    assert all(page.is_disabled("#qf-" + key) for key in ("json", "csv", "samples", "design"))
    variant = solve(lambda: page.click("#qf-narrow"), 25)
    assert page.is_visible("#qf-changes")
    assert variant["request"]["circuit"] == baseline["request"]["circuit"]
    assert variant["geometry"]["reference_gds_sha256"] == baseline["geometry"]["gds_sha256"]
    assert variant["geometry"]["gds_sha256"] != baseline["geometry"]["gds_sha256"]
    energy = variant["energy"]
    assert energy["capacitance_ff"] == variant["matrix_ff"][0][0]
    assert energy["can_transfer"] and page.is_enabled("#qf-design")
    with page.expect_response(endpoint + "/design") as response:
        page.click("#qf-design")
    reply = response.value
    assert reply.ok, reply.text()
    assert reply.request.method == "POST"
    payload = reply.request.post_data_json
    assert payload["mode"] == "manual" and payload["inputs"] == energy["inputs"]
    for name, value in energy["inputs"].items():
        assert payload["scans"][name]["start"] <= value <= payload["scans"][name]["stop"]
    design = reply.json()
    assert design["field_reference_sha256"] == variant["sha256"]
    assert design["design"]["bounds"]["capacitance_ff"] == [energy["capacitance_ff"]]*2
    assert page.is_checked("#qi-capacitance_ff-lock")
    assert design["inputs"] == energy["inputs"]
    for name in ("f01_ghz", "f12_ghz", "anharmonicity_mhz"):
        assert math.isclose(design["baseline"][name], energy["spectrum"][name], abs_tol=1e-8)
    page.wait_for_selector("#qd-plot svg")
    assert variant["sha256"][:16] in page.inner_text("body")
    overview = page.request.get(endpoint, params={"project_id": "PRJ-SQ01"}).json()
    assert not overview["runs"] and not any(p["values"] for p in overview["parameters"])
    print("Field browser test OK", len(images), "maps,", len(points), "samples,",
          "A01 and 25% matrix exports, design transfer and out-of-domain block")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions before running this test")
    with temporary_site(setup) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip() or None,
                                     headless=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(30000)
            exercise(page, url)
            assert not errors, errors
        finally:
            browser.close()
