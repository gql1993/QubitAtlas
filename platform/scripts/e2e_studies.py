"""Field to design and candidate adoption with an isolated database and A01 fixture."""
from __future__ import annotations

import json
import os
from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_field import setup
    from .e2e_spectroscopy import temporary_site
else:
    from e2e_field import setup
    from e2e_spectroscopy import temporary_site


def exercise(page, base):
    api = base + "/v1/device"
    studies = base + "/ui/#device/OBJ-Q1/studies"

    def save(button):
        with page.expect_response(api+"/studies") as response:
            page.click(button)
        reply = response.value
        assert reply.ok, reply.text()
        page.wait_for_function("(id) => !document.querySelector(id).disabled", arg=button)
        return reply.json()

    page.goto(studies)
    page.wait_for_selector("#qs-detail")
    assert "尚无研究归档" in page.inner_text("#qs-detail")
    page.click('#qs-detail a[href$="/field"]')
    page.wait_for_selector("#qf-output")
    original = save("#qf-archive")
    page.click("#qf-narrow")
    page.wait_for_selector("#qf-output")
    trial = save("#qf-archive")
    assert trial["id"] != original["id"]
    with page.expect_response(api+"/study-jobs") as task:
        page.click("#qf-queue")
    assert task.value.ok, task.value.text()
    page.click("#qf-design")
    design = save("#qd-archive")
    assert design["created"]
    page.goto(studies)
    with page.expect_response("**/execute-study", timeout=90000) as result:
        page.click('#qs-queue [data-action="run"]')
    assert result.value.ok, result.value.text()
    page.wait_for_selector('#qs-queue [data-action="show"]')
    assert page.locator('#qs-list [data-qs-item]').count()==3
    page.wait_for_selector("#qs-parent")
    page.click("#qs-parent")
    page.click("#qs-circuit summary")
    page.fill('#qs-circuit [name=flux_phi0]',"0.24")
    page.click("#qs-calculate")
    page.wait_for_selector("#qs-resolve")
    assert "频移" in page.inner_text("#qs-preview")
    page.fill('#qs-circuit [name=flux_phi0]',"0.21")
    assert not page.inner_text("#qs-preview")
    page.click("#qs-diff")
    page.wait_for_selector("#qs-change table")
    assert "岛臂宽度" in page.inner_text("#qs-change")
    page.click("#qs-adopt")
    page.wait_for_selector("#qs-use")
    assert "只用于条件试算" in page.inner_text("#qs-detail")
    with page.expect_download() as capture:
        page.click("#qs-report")
    doc = json.loads(capture.value.path().read_bytes())
    assert doc["sha256"] == trial["sha256"]
    page.reload()
    page.wait_for_selector("#qs-parent")
    page.click("#qs-parent")
    for width in (360, 1024, 1440):
        page.set_viewport_size({"width":width, "height":960})
        assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth+2"), width
    page.click("#qs-use")
    page.wait_for_selector("#dv-open-studies")
    assert "场提取" in page.inner_text("body")
    assert page.input_value('[data-dv-key="capacitance_ff"]').startswith("PV-")
    page.click("#dv-open-readiness")
    page.wait_for_selector("#dv-readiness")
    print("Study UI OK. Two immutable field runs, field-linked design, comparison, export and candidate reuse.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Requires assertions")
    with temporary_site(setup) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip() or None)
        try:
            page = browser.new_page(viewport={"width":1440, "height":980})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(35000)
            exercise(page, url)
            assert not errors, errors
        finally:
            browser.close()
