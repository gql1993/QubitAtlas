"""Exercise the SQ-01 design page with a throwaway database and local Chrome.

From platform/ run python -X utf8 scripts/e2e_design.py. No external URL is accepted.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os

from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_spectroscopy import temporary_site
else:
    from e2e_spectroscopy import temporary_site

from app.v2.device_solver import EXAMPLE, REQUIRED, UNITS, digest


def exercise(page, url):
    endpoint = url + "/v1/device"
    project = {"project_id": "PRJ-SQ01"}
    ids = {}
    for key in REQUIRED:
        response = page.request.post(endpoint + "/parameters", data={
            **project, "key": key, "unit": UNITS[key], "value": EXAMPLE[key],
            "source_kind": "assumption", "source_ref": "SYNTHETIC BROWSER TEST " + key,
        })
        assert response.ok, response.text()
        ids[key] = response.json()["id"]

    def download(button):
        with page.expect_download() as asset:
            page.click(button)
        return asset.value.path().read_bytes()

    def compute(action):
        with page.expect_response(endpoint + "/design") as response:
            action()
        assert response.value.ok, response.value.text()
        raw = download("#qd-json")
        assert raw == response.value.body()
        report = json.loads(raw)
        expected = report.pop("sha256")
        assert digest(report) == expected
        report["sha256"] = expected
        return report

    example = compute(lambda: page.goto(url + "/ui/#device/OBJ-Q1/design"))
    assert example["mode"] == "example" and not example["parameters"]
    assert set(example["scans"]) == set(REQUIRED)
    rows = list(csv.DictReader(io.StringIO(download("#qd-csv").decode("utf-8-sig"))))
    assert len(rows) == sum(len(points) for points in example["scans"].values())
    assert len({(row["axis"], row["index"]) for row in rows}) == len(rows)
    for row in rows:
        axis = row["axis"]
        point = example["scans"][axis][int(row["index"]) - 1]
        assert row["report_sha256"] == example["sha256"] and row["source"] == "example"
        assert all(float(row[k]) == value for k, value in {**example["inputs"], axis: point["x"]}.items())
        assert all(float(row[k]) == point[k] for k in ("f01_ghz", "f12_ghz", "e02_ghz", "anharmonicity_mhz"))

    for tab, axis in (("current", "ic1_na"), ("current", "ic2_na"),
                      ("flux", "flux_phi0"), ("capacitance", "capacitance_ff")):
        page.click("#qd-tab-" + tab)
        if tab == "current":
            page.click(f'[data-junction="{axis}"]')
            assert page.get_attribute(f'[data-junction="{axis}"]', "aria-pressed") == "true"
        page.wait_for_selector("#qd-plot svg")
        assert int(page.get_attribute("#qd-plot", "aria-valuemax")) == len(example["scans"][axis])
        page.press("#qd-plot", "Home")
        page.press("#qd-plot", "ArrowRight")
        assert page.get_attribute("#qd-plot", "aria-valuenow") == "2"
        assert "GHz" in page.get_attribute("#qd-plot", "aria-valuetext")

    page.click("#qd-tab-inverse")
    assert page.locator("#qi-sensitivity [data-sensitivity]").count() == 4
    assert example["inverse"]["status"] == "feasible"
    assert page.input_value("#qi-source") == "project"
    assert page.is_disabled("#qi-flux_phi0-min")
    adopt = page.locator("[data-adopt]").first
    candidate = example["inverse"]["candidates"][int(adopt.get_attribute("data-adopt"))]
    assert candidate["verified"] and candidate["feasible"]
    adopted = compute(adopt.click)
    assert adopted["mode"] == "manual" and adopted["inputs"] == candidate["inputs"]
    assert math.isclose(adopted["baseline"]["f01_ghz"], candidate["result"]["f01_ghz"])

    page.click("#qd-tab-inverse")
    page.select_option("#qi-source", "custom")
    page.fill("#qi-fmin", "100")
    page.fill("#qi-fmax", "101")
    assert page.is_disabled("#qd-json") and page.is_disabled("#qd-csv")
    failed = compute(lambda: page.click("#qi-submit"))
    assert failed["inverse"]["status"] == "not_found"
    assert failed["inverse"]["candidates"][0]["violations"]
    assert not page.locator("[data-adopt]").count()

    page.click("#qi-reset")
    page.click("#qd-tab-current")
    page.select_option("#qd-mode", "records")
    for key, record_id in ids.items():
        page.select_option("#qd-record-" + key, record_id)
    records = compute(lambda: page.click("#qd-submit"))
    assert records["mode"] == "records"
    assert {p["key"]: p["id"] for p in records["parameters"]} == ids
    assert records["baseline"] == example["baseline"]
    overview = page.request.get(endpoint, params=project).json()
    assert not overview["runs"]
    assert {v["id"] for p in overview["parameters"] for v in p["values"]} == set(ids.values())
    print("Design browser test OK", len(rows), "sweep points, candidate adoption, no-match and records")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions before running this test")
    with temporary_site() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip() or None,
                                     headless=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(20000)
            exercise(page, url)
            assert not errors, errors
        finally:
            browser.close()
