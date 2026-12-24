"""Readout and grid review on a throw-away A01 reference with optional local screenshots."""
import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_field import temporary_site, setup
else:
    from e2e_field import temporary_site, setup

from app.v2.device_solver import digest


def exercise(page, url, folder):
    def solve(key, action):
        endpoint = {"line":"/readout","field":"/field-review","box":"/box-field"}[key]
        with page.expect_response(lambda r: r.url == url+"/v1/device"+endpoint and r.request.method=="POST") as awaited:
            action()
        reply = awaited.value
        assert reply.ok, reply.text()
        with page.expect_download() as d:
            page.click("#qr-"+key+"-json")
        raw = d.value.path().read_bytes()
        assert raw == reply.body()
        payload = json.loads(raw)
        checksum = payload.pop("sha256")
        assert digest(payload) == checksum
        return {**payload, "sha256":checksum}

    def screen(name):
        if folder:
            folder.mkdir(exist_ok=True, parents=True)
            page.locator(".qr-wrap").screenshot(path=str(folder/(name+".png")))

    def narrow():
        page.set_viewport_size({"width":390, "height":850})
        width = page.locator(".qr-wrap").evaluate("e=>e.scrollWidth-e.clientWidth")
        assert width <= 2, width
        page.set_viewport_size({"width":1560, "height":1060})

    page.goto(url+"/ui/#device/OBJ-Q1")
    original = solve("line", lambda:page.click("#dv-open-review"))
    assert original["status"] == "identified" and page.locator("#qr-line-content polyline").count() == 3
    screen("readout")
    narrow()
    page.fill("#qr-length_mm","6.045")
    assert page.is_disabled("#qr-line-json")
    mixed = solve("line", lambda:page.click("#qr-compute"))
    assert mixed["status"] == "mixed" and page.locator("#qr-line-content polyline").count() == 1
    page.goto(url+"/ui/#device/OBJ-Q1/field")
    page.wait_for_selector("#qf-output")
    page.fill("#qf-q1_arm_pct","25")
    page.select_option("#qf-grid","256")
    with page.expect_response(url+"/v1/device/field") as study:
        page.click("#qf-submit")
    source = study.value.json()
    assert source["request"]["grid"]==256 and source["energy"]["can_transfer"]
    page.click("#qf-review")
    review = solve("field", lambda:page.click("#qr-check"))
    assert review["request"] == source["request"]
    assert review["status"] == "exploratory" and review["baseline"]["matrix_ff"] == source["matrix_ff"]
    screen("grid-review")
    narrow()
    page.click("#qr-show-box")
    box = solve("box", lambda:page.click("#qr-box-run"))
    assert box["request"]["field"]==source["request"]
    assert len(box["rows"])==3
    assert abs(box["rows"][0]["matrix_ff"][0][0]-source["matrix_ff"][0][0])<1e-6
    screen("metal-box")
    narrow()
    page.fill("#qr-metal","0.12")
    assert page.is_disabled("#qr-box-json") and not page.inner_text("#qr-box-content")
    page.click("#qr-show-field")
    linked = solve("line", lambda:page.click("#qr-adopt"))
    assert linked["request"]["review_sha256"] == review["sha256"]
    assert linked["request"]["capacitance_ff"] == review["baseline"]["capacitance_ff"]
    page.fill("#qr-ic1_na","21")
    unlinked = solve("line", lambda:page.click("#qr-compute"))
    assert unlinked["request"]["review_sha256"] is None
    print("OK: field request, grid and edge review, finite-thickness box, conditional readout link, reset after edit, mixed modes, narrow view")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions first")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with temporary_site(setup) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL","chrome").strip() or None)
        try:
            page = browser.new_page(viewport={"width":1560,"height":1060})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(50000)
            exercise(page,url,args.screenshots)
            assert not errors,errors
        finally:
            browser.close()
