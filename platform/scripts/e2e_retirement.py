"""One junction replacement in a temporary project, including review of both versions."""
import os

from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_spectroscopy import temporary_site
else:
    from e2e_spectroscopy import temporary_site


def exercise(page, url):
    def post(path, data):
        response = page.request.post(url + "/v1/" + path, data=data)
        assert response.ok, response.text()
        return response.json()

    config = "CFG-SQ01-DESIGN"
    for child in ("OBJ-JJA", "OBJ-JJB"):
        post("bom-items", {"configuration_id": config, "parent_object_id": "OBJ-SQUID",
             "child_object_id": child, "quantity": 1, "unit": "件", "serial_number": child + "-123"})
    created = post("objects", {"project_id": "PRJ-SQ01", "configuration_id": config, "id": "OBJ-JJC",
                   "parent_id": "OBJ-SQUID", "name": "JJ-C", "kind": "元件"})
    post("object-revisions/" + created["revision"]["id"] + "/review", {"decision": "accept"})

    page.goto(url + "/ui/")
    page.click('[data-view="master"]')
    page.click('[data-retire="OBJ-JJA"]')
    page.wait_for_selector("#bom-preview form")
    assert "MCREV-JJA-IC-0001" in page.inner_text("#bom-preview")
    page.select_option('#bom-preview select[name="replacement_id"]', "OBJ-JJC")
    page.fill('#bom-preview input[name="new_name"]', "设计态 B")
    page.fill('#bom-preview [name="reason"]', "芯片版图关联调整")
    assert not page.locator("#bom-preview form").evaluate("(f) => f.checkValidity()")
    page.check('#bom-preview input[type=checkbox]')
    with page.expect_response(url + "/v1/objects/OBJ-JJA/retire") as reply:
        page.click("#bom-preview button[type=submit]")
    assert reply.value.ok, reply.value.text()
    successor = reply.value.json()["after"]["configuration_id"]
    page.wait_for_selector('[data-bom-child="OBJ-JJC"]')
    assert not page.locator('[data-bom-child="OBJ-JJA"]').count()
    assert not page.locator('#bom-detail option[value="OBJ-JJA"]').count()
    page.click('[data-related-configuration="CFG-SQ01-DESIGN"]')
    page.wait_for_selector('[data-bom-child="OBJ-JJA"]')
    assert "OBJ-JJA-123" in page.inner_text("#bom-detail")
    assert not page.locator("#bom-detail form").count()
    page.click(f'[data-related-configuration="{successor}"]')
    page.wait_for_selector('[data-bom-child="OBJ-JJC"]')
    page.click('[data-view="models"]')
    page.wait_for_selector('#contract-list [data-contract="MC-QC-BUDGET"] .badge')
    assert "待复核" in page.inner_text("#contract-list")
    print("BOM UI OK. Reviewed, replaced, opened frozen prior BOM and checked model review flags.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Requires assertions")
    with temporary_site() as base, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip() or None)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 980})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(15000)
            exercise(page, base)
            assert not errors, errors
        finally:
            browser.close()
