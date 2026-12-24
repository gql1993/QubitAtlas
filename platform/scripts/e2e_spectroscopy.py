"""Chrome test of Q1 intake, review and comparison, entirely on disposable fixtures.

From platform/ run python -X utf8 scripts/e2e_spectroscopy.py. No production URL is accepted.
"""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.v2.api import create_v2_app
from app.v2.device_solver import EXAMPLE, UNITS
from app.v2.seed import seed_golden_cases


@contextmanager
def temporary_site(setup=None):
    os.environ["PLATFORM_V2_AUTH_REQUIRED"] = "0"
    with tempfile.TemporaryDirectory() as td, socket.socket() as sock:
        root = Path(td)
        if setup:
            setup(root)
        app = create_v2_app(f"sqlite:///{(root/'temporary.db').as_posix()}", data_dir=root)
        with app.state.sessions() as session:
            seed_golden_cases(session)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 20
            while not server.started:
                if not worker.is_alive() or time.monotonic() > until:
                    raise RuntimeError("Temporary site failed to start")
                time.sleep(.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            app.state.engine.dispose()


def exercise(page, url):
    def post(path, body):
        response = page.request.post(url + "/v1/device/" + path, data={"project_id": "PRJ-SQ01", **body})
        assert response.ok, response.text()
        return response.json()

    ids = {key: post("parameters", {
        "key": key, "unit": UNITS[key], "value": value,
        "source_kind": "assumption", "source_ref": "SYNTHETIC TEST " + key,
    })["id"] for key, value in EXAMPLE.items()}
    run = post("simulate", {"mode": "save", "value_ids": ids})
    page.goto(url + "/ui/#device/OBJ-Q1/compare")
    page.click("#dv-intake")
    page.wait_for_selector("#sp-form")
    assert page.input_value("#sp-form [name=run_id]") == run["id"]
    assert not page.input_value("#sp-form [name=sample_id]")
    assert page.is_disabled("#sp-form [type=submit]")
    with page.expect_download() as download:
        page.click("#sp-template")
    template = download.value.path().read_text(encoding="utf-8")
    assert template.endswith("frequency_ghz,amplitude\n")
    meta = dict(sample_serial="E2E-TEST-0001", measured_at="2026-12-12T10:00:00+08:00", temperature_k=0.018,
                power_dbm=-112, reference_plane="E2E input", flux_phi0=EXAMPLE["flux_phi0"])
    for key, value in meta.items():
        template = template.replace(f"# {key}=\n", f"# {key}={value}\n")
    raw = (template + "5.640,0.9\n5.650,0.4\n5.660,0.9\n").encode()
    page.click("#sp-create")
    page.fill("#sp-new-sample [name=serial_number]", meta["sample_serial"])
    page.click("#sp-new-sample [type=submit]")
    page.wait_for_function("!!document.querySelector('#sp-form [name=sample_id]').value")

    def submit(data, code):
        page.set_input_files("#sp-form [name=file]", {
            "name": "test-q1.csv", "mimeType": "text/csv", "buffer": data,
        })
        with page.expect_response(url + "/v1/device/spectroscopy") as response:
            page.click("#sp-form [type=submit]")
        assert response.value.status == code, response.value.text()
        return response.value.json()

    submit(b"# synthetic=true\n" + raw, 422)
    page.wait_for_selector("#sp-message.sp-error")
    saved = submit(raw, 201)
    assert saved["raw_sha256"] == sha256(raw).hexdigest() and saved["points"] == 3
    assert saved["run_id"] == run["id"]
    form = '#measurement-detail [data-action="add-f01"]'
    page.fill(form + " [name=model_kind]", "E2E frequency minimum")
    page.fill(form + " [name=f01]", "5.65")
    page.select_option(form + " [name=unit]", "GHz")
    page.click(form + " [type=submit]")
    review = '#measurement-detail [data-action="review-fit"]'
    page.wait_for_selector(review)
    fit_id = page.get_attribute(review, "data-fit")

    def compare(link):
        page.click(link)
        page.wait_for_selector("#dv-compare-submit:enabled")
        assert page.input_value("#dv-compare-run") == run["id"]
        assert page.input_value("#dv-compare-measurement") == saved["measurement_id"]
        assert page.input_value("#dv-compare-fit") == fit_id
        page.click("#dv-compare-submit")
        with page.expect_download() as archive:
            page.click("#dv-compare-download")
        return json.loads(archive.value.path().read_bytes())

    blocked = compare('#measurement-detail a[href="#device/OBJ-Q1/trace"]')
    assert blocked["status"] == "blocked" and blocked["delta_mhz"] is None
    page.click('#dv-compare-hint [data-dv-open="measurement"]')
    page.fill(review + " [name=note]", "E2E fixture checked")
    page.select_option(review + " [name=decision]", "accept")
    page.click(review + " [type=submit]")
    page.wait_for_selector(review, state="detached")
    page.wait_for_selector(form)
    # A newer prediction must not displace the run referenced by this specific fit.
    newer = post("simulate", {"mode": "save", "value_ids": ids})
    assert newer["id"] != run["id"]
    result = compare('#measurement-detail a[href^="#device/OBJ-Q1/compare?"]')
    assert result["status"] == "exploratory" and result["replay_verified"], result
    assert result["sample_link"] == "prediction_only" and result["raw_sha256"] == saved["raw_sha256"]
    assert result["input_sha256"] == run["input_sha256"] and result["measured_ghz"] == 5.65
    assert math.isclose(result["delta_mhz"], (5.65 - run["result"]["f01_ghz"]) * 1000, abs_tol=1e-9)
    print("Temporary fixture only. Pending fit blocked. Reviewed fit comparison", result["delta_mhz"], "MHz")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions before running this test")
    with temporary_site() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip() or None,
                                     headless=True)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(15000)
            exercise(page, url)
            assert not errors, errors
        finally:
            browser.close()
