"""Two mock instrument batches on disposable SQLite and local Chrome. No live project URL."""
from hashlib import sha256
import math
import os

from playwright.sync_api import sync_playwright

if __package__:
    from .e2e_spectroscopy import temporary_site
else:
    from e2e_spectroscopy import temporary_site

from app.v2.rabi_analysis import CHECK_HEADER, SCAN_HEADER


def exercise(page, url):
    def upload(name, content):
        return {"name": name, "mimeType": "application/octet-stream", "buffer": content}

    def post(path, **fields):
        r = page.request.post(url+"/v1/"+path, **fields)
        assert r.ok, r.text()
        return r.json()

    project = {"project_id":"PRJ-SQ01"}
    sample = post("samples",data={**project, "object_id":"OBJ-CHIP","serial_number":"LAB-42"})
    d = post("drawings",data={**project, "number":"SQ01-RABI-TIMING","title":"Rabi timing",
                              "object_id":"OBJ-WAVE","kind":"measurement_diagram"})
    rev = post("drawings/"+d["id"]+"/revisions",multipart={"source_revision":"browser fixture",
               "file":upload("fixture.dxf",b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n")})
    post("test-recipes",data={**project,"kind":"rabi","name":"Rabi test fixture","object_id":"OBJ-WAVE",
                              "id":"RCP-SQ01-RABI","drawing_revision_id":rev["id"]})
    lines=[SCAN_HEADER]
    for t in range(0,321,4):
        y=round(500-435*math.exp(-t/490)*math.cos(math.pi*t/25))
        lines.append(f"LAB-42,RA,1,5e9,{t},{1000-y},{y},0,1000")
    scan="\r\n".join(lines).encode()
    check="\n".join([CHECK_HEADER, "LAB-42,RB,2,I,0,99,1,0,100","LAB-42,RB,2,X,25,4,96,0,100",
                     "LAB-42,RB,2,XX,25,96,3,1,100"]).encode()

    def form(**items):
        for key, value in items.items():
            page.fill("#rb-arc-"+key, str(value))

    def save(path):
        with page.expect_response(url+"/v1/rabi/archives"+path) as r:
            page.click("#rb-arc-submit")
        assert r.value.ok,r.value.text()
        page.wait_for_selector("#rb-arc-history details")
        return r.value.json()

    def recover():
        page.reload()
        page.click("#rb-sq01")
        page.click("#rb-archive > summary")
        page.click("#rb-arc-history > details:first-child > summary")
        with page.expect_response("**/archives/*/replay") as res:
            page.click("[data-restore='0']")
        assert res.value.ok,res.value.text()
        page.wait_for_function("document.querySelector('#rb-arc-status').textContent.includes('复核一致')")
        return res.value.json()

    conditions = dict(temperature_k=.02, power_dbm=-110, reference_plane="Device", flux_phi0=.1)
    page.goto(url+"/ui/#rabi")
    page.click("#rb-sq01")
    page.set_input_files("#rb-scan",upload("scan.csv",scan))
    page.wait_for_selector("#rb-pulse:enabled")
    page.fill("#rb-pulse","25")
    page.click("#rb-freeze")
    page.click("#rb-archive > summary")
    page.wait_for_selector("#rb-arc-fields:enabled")
    page.select_option("#rb-arc-sample_id",sample["id"])
    page.select_option("#rb-arc-recipe_revision_id",index=1)
    form(measured_at="2025-11-01T10:25:00+08:00",calibration_at="2025-11-01T10:20:00+08:00",
         frozen_at="2025-11-01T10:30:00+08:00",clock_ns=.5,min_contrast=.6,max_return_error=.1,
         max_other_fraction=.1,decision_rule="95% CI, check drift", **conditions)
    for key, raw in (("classifier",b'{"sample_serial":"LAB-42","calibration_run_id":"RC","rule":"I>0"}'),
                     ("calibration",b"readout data"),("waveform",b"waveform")):
        page.set_input_files("#rb-arc-"+key,upload(key+".dat",raw))
    a=save("")
    assert recover()["scan"].encode()==scan
    page.set_input_files("#rb-check",upload("check.csv",check))
    page.wait_for_selector("#rb-arc-form:not([hidden])")
    form(measured_at="2025-11-01T10:45:00+08:00",**conditions)
    b=save("/"+a["id"]+"/check")
    assert b["parent_id"]==a["id"]
    r=recover()
    assert r["result"]["check_sha256"]==sha256(check).hexdigest()
    assert page.is_visible("#rb-validation")
    with page.expect_download() as download:
        page.click("[data-package='0']")
    assert sha256(download.value.path().read_bytes()).hexdigest()==b["zip_sha256"]
    page.goto(url+"/ui/#device/OBJ-Q1/readiness")
    page.click("[data-qr-code='T28']")
    assert page.locator(".qr-recorded").count()==2
    print("Rabi archive browser test passed, A and B restored across reload, ZIP hash and checklist verified")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions first")
    with temporary_site() as url, sync_playwright() as pw:
        browser=pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL","chrome").strip() or None,headless=True)
        try:
            page=browser.new_page(viewport={"width":1440,"height":900})
            errors=[]
            page.on("pageerror", lambda exc:errors.append(str(exc)))
            page.set_default_timeout(20000)
            exercise(page,url)
            assert not errors,errors
        finally:
            browser.close()
