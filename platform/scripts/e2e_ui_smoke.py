"""Browser smoke test for the V0.2 workbench.

Starts a temporary uvicorn instance, seeds the golden-case fixture, then uses
Playwright with the installed Chrome to:

1. open /ui/ and verify object/drawing/job views;
2. click an object and read its trace;
3. create a drawing through the UI;
4. upload an initial source file and submit the four-check review.

Run from ``platform/``:

    python scripts/e2e_ui_smoke.py
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from hashlib import sha256
from urllib.request import urlopen
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gdstk

from app.v2.auth import hash_password
from app.v2.db import create_engine_for_url, create_schema, make_session_factory
from app.v2.device_solver import EXAMPLE, replay as replay_device
from app.v2.rabi_analysis import CHECK_HEADER, SCAN_HEADER
from app.v2.seed import seed_golden_cases


PORT = 8773
BASE = f"http://127.0.0.1:{PORT}"
DXF = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"


def wait_for_server(timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urlopen(f"{BASE}/v1/health", timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("uvicorn did not become ready")


def exercise_rabi(page, root: Path) -> None:
    """Test both sources after login. Synthetic counts stay in the temporary session."""
    page.click('[data-view="rabi"]')
    page.wait_for_function("document.querySelector('#rb-summary').textContent.includes('17.60048')")
    page.wait_for_selector("#rb-chart svg")
    assert page.locator("#rb-slice option").count() == 11
    page.select_option("#rb-slice", "5615")
    assert page.locator("#rb-chart circle").count() == 402
    with page.expect_download() as public:
        page.click("#rb-export")
    with ZipFile(public.value.path()) as z:
        assert json.loads(z.read("expected/results.json"))["summary"]["points"] == 2211
        assert "raw/scan.csv" not in z.namelist()

    page.click("#rb-sq01")
    assert page.is_disabled("#rb-check")
    assert not page.input_value("#rb-model-form [name=drive_mhz]")
    lines = [SCAN_HEADER]
    for t in range(0, 301, 5):
        n1 = round(500 - 400 * math.exp(-t / 510) * math.cos(math.pi * t / 25))
        lines.append(f"SYNTHETIC,A,1,5e9,{t},{1000 - n1},{n1},0,1000")
    scan = root / "synthetic-scan.csv"
    scan.write_text("\n".join(lines), encoding="utf-8")
    page.set_input_files("#rb-scan", scan)
    page.wait_for_selector("#rb-pulse:enabled")
    assert abs(float(page.input_value("#rb-pulse")) - 25) < 0.03
    page.fill("#rb-pulse", "25")
    page.click("#rb-freeze")
    assert page.is_disabled("#rb-pulse")
    check = root / "synthetic-check.csv"
    check.write_text(
        CHECK_HEADER + "\nSYNTHETIC,B,2,I,0,99,1,0,100\n"
        "SYNTHETIC,B,2,X,25,4,96,0,100\nSYNTHETIC,B,2,XX,25,97,3,0,100",
        encoding="utf-8",
    )
    page.set_input_files("#rb-check", check)
    page.wait_for_selector("#rb-validation table")
    assert "0.9500" in page.inner_text("#rb-validation")
    with page.expect_download() as local:
        page.click("#rb-export")
    with ZipFile(local.value.path()) as z:
        assert z.read("raw/scan.csv") == scan.read_bytes()
        assert z.read("raw/check.csv") == check.read_bytes()
        assert "expected/prediction.json" not in z.namelist()
    page.click("#rb-clear")
    assert page.is_disabled("#rb-export")


def exercise_device(page) -> None:
    """Use the GDS fixture uploaded above and test-only assumptions in the temporary DB."""
    page.click('[data-view="device"]')
    page.wait_for_selector("#dv-plot svg")
    assert page.is_disabled("#dv-save") and page.input_value("#dv-cell") == "TOP"
    page.click("#dv-demo")
    page.wait_for_function("document.getElementById('dv-result').textContent.includes('5.643702')")
    assert not page.locator("#dv-history [data-dv-download]").count()
    page.click("#dv-bind")
    page.wait_for_selector("#dv-unbind")
    for key, val in EXAMPLE.items():
        page.click(f'#dv-content [data-dv-add="{key}"]')
        page.fill("#dv-entry [name=value]", str(val))
        source = "layout" if key == "capacitance_ff" else "assumption"
        page.select_option("#dv-entry [name=source_kind]", source)
        page.fill("#dv-entry [name=source_ref]", "SYNTHETIC E2E " + key)
        page.click("#dv-submit")
        page.wait_for_selector(f"#dv-param-{key}:enabled")
        assert page.input_value(f"#dv-param-{key}")
    page.click('[data-dv-values="ic1_na"]')
    page.fill("form[data-dv-review] [name=note]", "Checked fixture")
    page.click('form[data-dv-review] button[value="confirmed"]')
    page.wait_for_selector("#dv-save:enabled")
    page.click("#dv-preview")
    page.wait_for_function("document.getElementById('dv-result').textContent.includes('参数试算')")
    page.click("#dv-save")
    page.wait_for_selector("#dv-history [data-dv-download]")
    with page.expect_download() as archive:
        page.click("#dv-history [data-dv-download]")
    record = json.loads(archive.value.path().read_bytes())
    assert record["snapshot"]["layouts"][0]["cell"] == "TOP"
    assert record["snapshot"]["parameters"][0]["status"] == "confirmed"
    assert not record["stale"]
    assert abs(replay_device(record)["readout"]["chi_mhz"] + 0.9207456657) < 1e-6
    page.click("#dv-history [data-dv-snapshot]")
    page.wait_for_selector("#dv-dialog #dv-snapshot")
    assert "SYNTHETIC E2E" in page.inner_text("#dv-snapshot")
    assert "TOP" in page.inner_text("#dv-snapshot")
    page.click("#dv-close")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#dv-unbind")
    page.wait_for_function("document.querySelector('#dv-history')?.textContent.includes('已过期')")
    assert page.is_disabled("#dv-save")


def exercise_object_space(page, root: Path) -> None:
    """Only called by this script against its disposable test database."""
    page.fill("#ob-find", "OBJ-Q1")
    page.click('#object-list [data-object="OBJ-Q1"]')
    page.wait_for_selector("#trace h1:has-text('Q1')")
    assert page.locator("#trace nav button").count() == 9
    page.fill("#ob-find", "")
    page.click('#trace nav [data-ob-tab="materials"]')
    page.click("#om-add")
    page.fill('#om-form [name="material"]', "试验片 <E2E>")
    page.fill('#om-form [name="spec_no"]', "MAT-E2E")
    page.fill('#om-form [name="layer_order"]', "1")
    page.fill('#om-form [name="batch_no"]', "LOT-E2E")
    page.click("#om-submit")
    page.wait_for_selector('.om-item:has-text("LOT-E2E")')
    page.reload()
    page.wait_for_selector('.om-item:has-text("LOT-E2E")')
    assert "试验片 <E2E>" in page.locator(".om-item").inner_text()
    page.click('#trace nav [data-ob-tab="evidence"]')
    page.wait_for_selector("#oc-root")
    # Private reference documents intentionally stay out of the source bundle.
    if page.locator('[data-oc-edit="CK-01"]').count():
        page.click('[data-oc-edit="CK-01"]')
        page.select_option("#oc-result", "missing")
        page.fill("#oc-note", "E2E 确认清单待补")
        page.click("#oc-save")
        page.wait_for_selector('#oc-root small:has-text("E2E 确认清单待补")')
        page.reload()
        page.wait_for_selector('#oc-root small:has-text("E2E 确认清单待补")')
        page.click('.ob-reference')
        page.click('#og-dialog [data-guide="atlas"]')
        page.fill("#og-search", "QSC.26.H07.05")
        assert page.locator(".og-entry").count() == 1
        page.click("#og-close")
    with page.expect_download() as download:
        page.click("#ob-export")
    target = root / "dossier.json"
    download.value.save_as(target)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["object"]["id"] == "OBJ-Q1"
    assert payload["material_records"]["items"][0]["batch_no"] == "LOT-E2E"
    assert "specifications" not in payload["material_records"]
    page.click('#object-list [data-object="OBJ-JJA"]')
    page.wait_for_selector("#trace h1:has-text('JJ-A')")
    page.click('#trace nav [data-ob-tab="materials"]')
    assert "LOT-E2E" not in page.locator("#om-root").inner_text()
    page.click('#object-list [data-object="OBJ-CHIP"]')
    page.wait_for_selector('#trace h1:has-text("芯片")')


def exercise_drafting(page) -> None:
    """Draft, edit, undo and reuse a candidate, with the same file on both sides of save."""
    page.click("#new-drawing")
    page.wait_for_selector("#dd-visual")
    page.select_option("#dd-object", "OBJ-WAVE")
    page.fill("#dd-prompt", "画 Rabi 时序图，脉宽 40 ns，延迟 100 ns，读出 0.5 μs")
    assert page.is_disabled("#dd-save")
    page.click("#dd-generate")
    pulse = page.locator('[data-param="pulse_ns"]')
    pulse.wait_for()
    assert float(pulse.input_value()) == 40
    page.fill("#dd-prompt", "脉宽改成 64 ns")
    page.click("#dd-generate")
    page.wait_for_selector("#dd-save:enabled")
    assert float(pulse.input_value()) == 64
    page.click("#dd-undo")
    assert float(pulse.input_value()) == 40
    pulse.fill("56")
    assert page.is_disabled("#dd-dxf")
    page.click("#dd-generate")
    page.wait_for_selector("#dd-save:enabled")
    with page.expect_download() as source:
        page.click("#dd-dxf")
    digest = sha256(source.value.path().read_bytes()).hexdigest()
    assert digest in page.get_attribute("#dd-caption", "title")
    page.click("#dd-save")
    page.wait_for_selector("#dd-details:not(:empty)")
    assert "56 ns" in page.inner_text("#dd-details")
    assert digest[:12] in page.inner_text("#drawing-detail")
    page.wait_for_selector('#drawing-detail form[data-action="review"]')
    with page.expect_download() as stored:
        page.click(f'#drawing-detail [data-sheet-sha="{digest}"]')
    assert source.value.path().read_bytes() == stored.value.path().read_bytes()
    page.click("[data-draft-reuse]")
    page.wait_for_selector("#dd-save:enabled")
    assert page.input_value("#dd-object") == "OBJ-WAVE"
    assert float(pulse.input_value()) == 56
    page.click("#dd-close")
    page.click("#drawing-detail [data-edit-source]")
    page.wait_for_selector("#de-parse:enabled")
    page.click('[data-da="consult"]')
    page.wait_for_selector("#da-prompt")
    assert page.is_disabled("#da-send")
    page.click("#da-close")
    page.click('[data-da="topology"]')
    page.wait_for_selector("#da-network")
    with page.expect_download() as graph:
        page.click("#da-export")
    record = json.loads(graph.value.path().read_bytes())
    assert record["vector_sha256"] == record["source"]["sha256"] == digest
    page.click("#da-close")
    page.click("#de-markup")
    page.wait_for_selector('#dm-status:has-text("拖出矩形")')
    rect = page.locator("#dm-canvas").bounding_box()
    page.mouse.move(rect["x"] + 20, rect["y"] + 50)
    page.mouse.down()
    page.mouse.move(rect["x"] + 140, rect["y"] + 90, steps=3)
    page.mouse.up()
    page.fill("#dm-note", "核对 XY <脉宽> 与读出起点")
    page.click("#dm-save")
    page.wait_for_selector('[data-dm-index="0"]')
    page.click("#dm-close")
    page.click("#de-markup")
    page.wait_for_selector('[data-dm-index="0"]')
    assert "<脉宽>" in page.inner_text("#dm-notes")
    with page.expect_download() as annotation:
        page.click("#dm-json")
    review = json.loads(annotation.value.path().read_bytes())
    assert review["sha256"] == digest and len(review["items"]) == 1
    with page.expect_download() as png:
        page.click("#dm-export")
    assert png.value.path().read_bytes().startswith(b"\x89PNG")
    page.click("#dm-close")
    page.fill("#de-prompt", "脉宽改成 72 ns")
    page.click("#de-parse")
    page.wait_for_selector("#de-run:visible:enabled")
    assert "56 ns" in page.inner_text("#de-plan")
    page.click("#de-run")
    page.wait_for_selector('#de-studio[aria-busy="false"]')
    assert page.is_enabled("#de-save"), page.inner_text("#de-status")
    assert "72 ns" in page.inner_text("#de-result")
    page.fill("#de-prompt", "脉宽改成 74 ns")
    assert page.is_disabled("#de-save") and page.is_hidden("#de-run")
    page.click("#de-parse")
    page.click("#de-run")
    page.wait_for_selector("#de-save:enabled")
    page.click("#de-save")
    page.wait_for_selector("#de-history .de-report")
    assert all(s in page.inner_text("#de-history") for s in ("56 ns", "74 ns", "派生自"))


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        db_path = root / "e2e.db"
        url = f"sqlite:///{db_path.as_posix()}"
        engine = create_engine_for_url(url)
        create_schema(engine)
        sessions = make_session_factory(engine)
        with sessions() as session:
            seed_golden_cases(session)
        engine.dispose()

        env = os.environ.copy()
        env.pop("DEEPSEEK_API_KEY", None)
        env["QUBITATLAS_ENABLE_DEEPSEEK"] = "0"
        env["PLATFORM_V2_DATABASE_URL"] = url
        env["PLATFORM_V2_DATA_DIR"] = str(root / "data")
        env["PLATFORM_V2_AUTH_REQUIRED"] = "1"
        env["PLATFORM_V2_TOKEN_SECRET"] = "e2e-token-secret"
        env["PLATFORM_V2_TOKENS"] = "{}"
        env.pop("PLATFORM_V2_LDAP_URL", None)
        env["PLATFORM_V2_USERS"] = json.dumps(
            {
                "e2e": {
                    "principal_id": "USR-E2E",
                    "roles": [
                        "architect",
                        "chip_designer",
                        "sim_engineer",
                        "test_engineer",
                        "reviewer",
                        "admin",
                    ],
                    "password_hash": hash_password("e2e-pass"),
                }
            }
        )
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.v2.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
            ],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for_server()
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                channel = os.getenv("PLAYWRIGHT_CHANNEL", "chrome").strip()
                launch_kwargs = {"headless": True}
                if channel:
                    launch_kwargs["channel"] = channel
                browser = playwright.chromium.launch(**launch_kwargs)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                console_errors: list[str] = []
                page.on("response", lambda r: console_errors.append(f"{r.status} {r.url}")
                        if r.status >= 400 else None)
                page.on(
                    "console",
                    lambda message: console_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.goto(f"{BASE}/ui/", wait_until="networkidle")
                page.wait_for_selector(
                    "#overview-topology [data-object='OBJ-CHIP']"
                )
                page.click("#login-toggle")
                page.fill("#login-username", "e2e")
                page.fill("#login-password", "wrong-pass")
                page.click('#login-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('invalid username or password')"
                )
                # The deliberate failed login logs one expected 401 resource
                # error; do not fail the console check on it.
                console_errors.clear()
                page.fill("#login-password", "e2e-pass")
                page.click('#login-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('已登录')"
                )
                page.wait_for_timeout(300)
                page.click("#overview-topology [data-object='OBJ-CHIP']")
                page.wait_for_selector("#trace .row")
                trace_text = page.locator("#trace").inner_text()
                assert "来源链" in trace_text and "当前修订" in trace_text
                exercise_object_space(page, root)

                page.click("#new-object")
                page.wait_for_selector("#create-object-form")
                page.fill(
                    '#create-object-form input[name="name"]', "E2E 验证对象"
                )
                page.fill(
                    '#create-object-form input[name="kind"]', "组件"
                )
                page.select_option(
                    '#create-object-form select[name="parent_id"]', "OBJ-CHIP"
                )
                page.click('#create-object-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('trace').textContent.includes('E2E 验证对象')"
                )
                page.wait_for_selector(
                    '#trace form[data-action="review-object-revision"]'
                )
                page.click(
                    '#trace form[data-action="review-object-revision"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('trace').textContent.includes('current')"
                )
                page.fill(
                    '#trace form[data-action="add-object-revision"] textarea[name="attributes"]',
                    '{"Ic_A": 1e-5}',
                )
                page.click(
                    '#trace form[data-action="add-object-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#trace form[data-action="review-object-revision"]'
                )
                page.click(
                    '#trace form[data-action="review-object-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#trace form[data-action="review-object-revision"]',
                    state="detached",
                )

                page.click('[data-view="interfaces"]')
                page.wait_for_selector("#new-port")
                page.wait_for_timeout(500)

                def create_port(name, object_id, direction):
                    page.click("#new-port")
                    page.wait_for_selector("#create-port-form")
                    page.fill('#create-port-form input[name="name"]', name)
                    page.select_option(
                        '#create-port-form select[name="object_id"]', object_id
                    )
                    page.select_option(
                        '#create-port-form select[name="direction"]', direction
                    )
                    page.fill(
                        '#create-port-form input[name="reference_plane"]',
                        f"{name} plane",
                    )
                    page.click('#create-port-form button[type="submit"]')
                    page.wait_for_function(
                        "name => document.getElementById('port-detail').textContent.includes(name)",
                        arg=name,
                    )
                    page.wait_for_selector(
                        '#port-detail form[data-action="review-port"]'
                    )
                    page.wait_for_timeout(300)
                    page.click(
                        '#port-detail form[data-action="review-port"] button[type="submit"]'
                    )
                    page.wait_for_function(
                        "document.getElementById('port-detail').textContent.includes('current')"
                    )

                create_port("E2E-WAVE-OUT", "OBJ-WAVE", "output")
                create_port("E2E-CIN-IN", "OBJ-CRYO-IN", "input")

                page.locator(
                    "[data-port]", has_text="E2E-WAVE-OUT"
                ).click()
                page.wait_for_timeout(500)
                from_selector = (
                    '#port-detail form[data-action="create-connection"]'
                    ' select[name="from_port_revision_id"]'
                )
                to_selector = (
                    '#port-detail form[data-action="create-connection"]'
                    ' select[name="to_port_revision_id"]'
                )
                from_revision = page.locator(
                    f'{from_selector} option', has_text="E2E-WAVE-OUT"
                ).get_attribute("value")
                to_revision = page.locator(
                    f'{to_selector} option', has_text="E2E-CIN-IN"
                ).get_attribute("value")
                page.select_option(from_selector, from_revision)
                page.select_option(to_selector, to_revision)
                page.click(
                    '#port-detail form[data-action="create-connection"] button[type="submit"]'
                )
                page.locator(
                    "#port-detail li", has_text="E2E-CIN-IN"
                ).wait_for()
                page.click(
                    '#port-detail button[data-action="verify-connection"]'
                )
                page.wait_for_function(
                    "document.getElementById('port-detail').textContent.includes('verified')"
                )

                page.click('[data-view="models"]')
                page.wait_for_selector("#new-contract")
                page.wait_for_timeout(500)
                page.click("#new-contract")
                page.wait_for_selector("#create-contract-form")
                page.fill(
                    '#create-contract-form input[name="name"]', "E2E Q1 模型"
                )
                page.select_option(
                    '#create-contract-form select[name="owner_object_id"]',
                    "OBJ-Q1",
                )
                page.click('#create-contract-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('contract-detail').textContent.includes('E2E Q1 模型')"
                )
                page.wait_for_selector(
                    '#contract-detail form[data-action="review-contract"]'
                )
                page.wait_for_timeout(300)
                page.click(
                    '#contract-detail form[data-action="review-contract"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('contract-detail').textContent.includes('current')"
                )
                page.wait_for_timeout(300)
                edge_form = (
                    '#contract-detail form[data-action="create-delivery-edge"]'
                )
                from_contract = page.locator(
                    f'{edge_form} select[name="from_contract_revision_id"] option',
                    has_text="JJ-A 等效参数",
                ).get_attribute("value")
                to_contract = page.locator(
                    f'{edge_form} select[name="to_contract_revision_id"] option',
                    has_text="E2E Q1 模型",
                ).get_attribute("value")
                page.select_option(
                    f'{edge_form} select[name="from_contract_revision_id"]',
                    from_contract,
                )
                page.select_option(
                    f'{edge_form} select[name="to_contract_revision_id"]',
                    to_contract,
                )
                page.click(f'{edge_form} button[type="submit"]')
                verify_edge = page.locator(
                    '#contract-detail button[data-action="verify-delivery-edge"]'
                )
                verify_edge.wait_for()
                verify_edge.click()
                page.wait_for_function(
                    "document.getElementById('contract-detail').textContent.includes('verified')"
                )
                page.wait_for_function(
                    "document.getElementById('contract-detail').textContent.includes('交付链')"
                )
                assert "整机预算" in page.locator("#contract-detail").inner_text()

                page.click('[data-view="audit"]')
                page.click("#coverage-check")
                page.wait_for_function(
                    "document.getElementById('coverage-result').textContent.includes('暂无发布 · N/A')"
                )
                assert "100.0%" not in page.inner_text("#coverage-result")
                page.click('[data-view="drawings"]')
                page.wait_for_selector("[data-drawing]")
                exercise_drafting(page)
                page.click("#new-drawing")
                page.click("#dd-manual")
                page.fill('#create-drawing-form [name="title"]', "E2E 时序图")
                page.select_option('#create-drawing-form [name="kind"]', "test_timing")
                page.select_option('#create-drawing-form [name="object_id"]', "OBJ-WAVE")
                page.click('#create-drawing-form button[type="submit"]')
                page.wait_for_selector('#drawing-detail form[data-action="upload-initial"]')

                source = root / "e2e_timing.dxf"
                source.write_bytes(DXF)
                page.set_input_files('#drawing-detail input[name="file"]', str(source))
                page.fill('#drawing-detail input[name="source_revision"]', "E2E-A")
                page.click('#drawing-detail form[data-action="upload-initial"] button[type="submit"]')
                page.wait_for_selector('#drawing-detail form[data-action="review"]')

                page.click('#drawing-detail form[data-action="review"] button[type="submit"]')
                page.wait_for_selector('#drawing-detail form[data-action="create-change"]')

                page.fill(
                    '#drawing-detail form[data-action="create-change"] textarea[name="reason"]',
                    "E2E 调整读出窗口",
                )
                page.click(
                    '#drawing-detail form[data-action="create-change"] button[type="submit"]'
                )
                page.wait_for_selector('#drawing-detail form[data-action="upload-delivery"]')

                revised = root / "e2e_timing_b.dxf"
                revised.write_bytes(DXF + b"B\n")
                page.set_input_files(
                    '#drawing-detail form[data-action="upload-delivery"] input[name="file"]',
                    str(revised),
                )
                page.fill(
                    '#drawing-detail form[data-action="upload-delivery"] input[name="source_revision"]',
                    "E2E-B",
                )
                page.click(
                    '#drawing-detail form[data-action="upload-delivery"] button[type="submit"]'
                )
                page.wait_for_selector('#drawing-detail form[data-action="review"]')
                page.click('#drawing-detail form[data-action="review"] button[type="submit"]')
                page.wait_for_selector('#drawing-detail button[data-action="prepare-release"]')

                page.click('#drawing-detail button[data-action="prepare-release"]')
                page.wait_for_selector('#drawing-detail form[data-action="upload-pdf"]')
                pdf = root / "e2e_timing.pdf"
                pdf.write_bytes(b"%PDF-1.4 e2e review copy")
                page.set_input_files(
                    '#drawing-detail form[data-action="upload-pdf"] input[name="file"]',
                    str(pdf),
                )
                page.click(
                    '#drawing-detail form[data-action="upload-pdf"] button[type="submit"]'
                )
                page.wait_for_selector('#drawing-detail button[data-action="publish-release"]')
                page.click('#drawing-detail button[data-action="publish-release"]')
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('已发布')"
                )

                # A page reload must recover the published release from the API.
                page.reload(wait_until="networkidle")
                page.click('[data-view="drawings"]')
                page.wait_for_selector("[data-drawing]")
                page.locator(
                    '#drawing-list [data-drawing]', has_text="E2E 时序图"
                ).click()
                page.wait_for_function(
                    "document.getElementById('drawing-detail').textContent.includes('已发布')"
                )

                page.screenshot(path=str(root / "e2e.png"), full_page=True)
                assert "当前修订" in page.locator("#drawing-detail").inner_text()

                page.click('[data-view="recipes"]')
                page.wait_for_selector("#new-recipe")
                page.click("#new-recipe")
                page.wait_for_selector("#create-recipe-form")
                page.fill(
                    '#create-recipe-form input[name="name"]', "E2E Rabi 配方"
                )
                page.fill('#create-recipe-form input[name="kind"]', "rabi")
                page.select_option(
                    '#create-recipe-form select[name="object_id"]', "OBJ-WAVE"
                )
                page.fill(
                    '#create-recipe-form textarea[name="content"]',
                    '{"steps": [{"name": "drive", "duration_ns": 200}]}',
                )
                page.fill(
                    '#create-recipe-form input[name="drawing_revision_id"]',
                    "REV-TEST-D-001-A",
                )
                page.click('#create-recipe-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('recipe-detail').textContent.includes('E2E Rabi 配方')"
                )
                page.wait_for_selector(
                    '#recipe-detail form[data-action="review-recipe-revision"]'
                )
                page.click(
                    '#recipe-detail form[data-action="review-recipe-revision"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('recipe-detail').textContent.includes('current')"
                )
                page.fill(
                    '#recipe-detail form[data-action="add-recipe-revision"] textarea[name="content"]',
                    '{"steps": [{"name": "drive", "duration_ns": 300}]}',
                )
                page.click(
                    '#recipe-detail form[data-action="add-recipe-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#recipe-detail form[data-action="review-recipe-revision"]'
                )
                page.click(
                    '#recipe-detail form[data-action="review-recipe-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#recipe-detail form[data-action="review-recipe-revision"]',
                    state="detached",
                )

                page.click('[data-view="deliveries"]')
                page.wait_for_selector("#new-delivery")
                page.click("#new-delivery")
                page.wait_for_selector("#create-delivery-form")
                page.fill(
                    '#create-delivery-form input[name="name"]',
                    "E2E 结工艺交付",
                )
                page.select_option(
                    '#create-delivery-form select[name="object_id"]', "OBJ-JJA"
                )
                page.click('#create-delivery-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('delivery-detail').textContent.includes('E2E 结工艺交付')"
                )
                page.wait_for_selector(
                    '#delivery-detail form[data-action="upload-delivery-revision"]'
                )
                page.set_input_files(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="files"]',
                    str(source),
                )
                page.fill(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="external_revision"]',
                    "E2E-DREV-A",
                )
                page.fill(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="units"]',
                    "mm",
                )
                page.click(
                    '#delivery-detail form[data-action="upload-delivery-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#delivery-detail form[data-action="validate-delivery"]'
                )
                page.click(
                    '#delivery-detail button[data-action="auto-check-delivery"]'
                )
                page.wait_for_function(
                    "document.getElementById('inspection-result').textContent.includes('checks')"
                )
                page.click(
                    '#delivery-detail button[data-action="inspect-delivery"]'
                )
                page.wait_for_function(
                    "document.getElementById('inspection-result').textContent.includes('e2e_timing.dxf')"
                )
                page.click(
                    '#delivery-detail form[data-action="validate-delivery"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('delivery-detail').textContent.includes('verified')"
                )
                page.click(
                    '#delivery-detail button[data-action="checks-delivery"]'
                )
                page.wait_for_function(
                    "document.getElementById('inspection-result').textContent.includes('accept')"
                )

                layout = gdstk.Library(unit=1e-6, precision=1e-9)
                top = layout.new_cell("TOP")
                top.add(gdstk.rectangle((0, 0), (1, 1), layer=1, datatype=0))
                gds = root / "e2e_layout.gds"
                layout.write_gds(str(gds))

                page.click("#new-delivery")
                page.wait_for_selector("#create-delivery-form")
                page.fill(
                    '#create-delivery-form input[name="name"]',
                    "E2E GDS 交付",
                )
                page.select_option(
                    '#create-delivery-form select[name="object_id"]', "OBJ-CHIP"
                )
                page.click('#create-delivery-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('delivery-detail').textContent.includes('E2E GDS 交付')"
                )
                page.wait_for_selector(
                    '#delivery-detail form[data-action="upload-delivery-revision"]'
                )
                page.set_input_files(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="files"]',
                    str(gds),
                )
                page.fill(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="external_revision"]',
                    "E2E-GDS-A",
                )
                page.fill(
                    '#delivery-detail form[data-action="upload-delivery-revision"] input[name="units"]',
                    "um",
                )
                page.click(
                    '#delivery-detail form[data-action="upload-delivery-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#delivery-detail form[data-action="drc-delivery"]'
                )
                page.fill(
                    '#delivery-detail form[data-action="drc-delivery"] textarea[name="rules"]',
                    '[{"type": "min_area", "value": 0.5, "layers": [[1, 0]]}]',
                )
                page.click(
                    '#delivery-detail form[data-action="drc-delivery"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('DRC 通过')"
                )
                assert "DRC 结果" in page.locator("#inspection-result").inner_text()

                page.click('[data-view="simulations"]')
                page.wait_for_selector("#new-simulation")
                page.click("#new-simulation")
                page.wait_for_selector("#create-simulation-form")
                page.select_option(
                    '#create-simulation-form select[name="object_id"]', "OBJ-Q1"
                )
                page.click(
                    '#create-simulation-form button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('仿真运行完成')"
                )
                simulation_text = page.locator("#simulation-detail").inner_text()
                assert "scqubits" in simulation_text, simulation_text
                assert "f01_GHz" in simulation_text, simulation_text

                page.click("#new-simulation")
                page.wait_for_selector("#create-simulation-form")
                page.select_option(
                    '#create-simulation-form select[name="object_id"]', "OBJ-Q1"
                )
                page.select_option(
                    '#create-simulation-form select[name="mode"]', "job"
                )
                page.click(
                    '#create-simulation-form button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('仿真作业已排队')"
                )
                page.click('[data-view="jobs"]')
                page.wait_for_selector("[data-job]")
                page.locator("[data-job]").first.click()
                page.wait_for_selector(
                    '#job-detail button[data-action="cancel-job"]'
                )
                page.click('#job-detail button[data-action="cancel-job"]')
                page.wait_for_function(
                    "document.getElementById('job-detail').textContent.includes('cancelled')"
                )
                page.wait_for_function(
                    "document.getElementById('job-detail').textContent.includes('cancel_job')"
                )
                page.click("#recover-jobs")
                page.wait_for_function(
                    "document.getElementById('toast').textContent.includes('已恢复')"
                )

                page.click('[data-view="benchmarks"]')
                page.wait_for_selector("#new-benchmark")
                page.click("#new-benchmark")
                page.wait_for_selector("#create-benchmark-form")
                page.fill(
                    '#create-benchmark-form input[name="name"]',
                    "E2E 单比特基准",
                )
                page.select_option(
                    '#create-benchmark-form select[name="object_id"]', "OBJ-Q1"
                )
                page.fill(
                    '#create-benchmark-form textarea[name="reference_outputs"]',
                    '{"f01_GHz": 5.0}',
                )
                page.fill(
                    '#create-benchmark-form textarea[name="tolerance"]',
                    '{"f01_GHz": 0.5}',
                )
                page.click('#create-benchmark-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('benchmark-detail').textContent.includes('E2E 单比特基准')"
                )
                page.wait_for_selector(
                    '#benchmark-detail button[data-action="approve-benchmark"]'
                )
                page.click(
                    '#benchmark-detail button[data-action="approve-benchmark"]'
                )
                page.wait_for_selector(
                    '#benchmark-detail form[data-action="run-benchmark"]'
                )
                page.click(
                    '#benchmark-detail form[data-action="run-benchmark"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('benchmark-detail').textContent.includes('相对偏差')"
                )

                page.click('[data-view="measurements"]')
                page.wait_for_selector("[data-measurement]")
                page.locator("[data-measurement]").first.click()
                page.wait_for_selector('#measurement-detail form[data-action="add-condition"]')
                page.fill(
                    '#measurement-detail form[data-action="add-condition"] input[name="name"]',
                    "flux_phi0",
                )
                page.fill(
                    '#measurement-detail form[data-action="add-condition"] input[name="value"]',
                    "0.5",
                )
                page.fill(
                    '#measurement-detail form[data-action="add-condition"] input[name="unit"]',
                    "Phi0",
                )
                page.click(
                    '#measurement-detail form[data-action="add-condition"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('measurement-detail').textContent.includes('flux_phi0 = 0.5')"
                )
                page.click(
                    '#measurement-detail button[data-action="compare-measurement"]'
                )
                page.wait_for_function(
                    "document.getElementById('measurement-detail').textContent.includes('允许对照')"
                )
                page.fill(
                    '#measurement-detail form[data-action="add-fit"] input[name="model_kind"]',
                    "resonator_fit",
                )
                page.fill(
                    '#measurement-detail form[data-action="add-fit"] textarea[name="parameters"]',
                    '{"f01_GHz": 4.8}',
                )
                page.fill(
                    '#measurement-detail form[data-action="add-fit"] textarea[name="units"]',
                    '{"f01_GHz": "GHz"}',
                )
                page.click(
                    '#measurement-detail form[data-action="add-fit"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#measurement-detail form[data-action="review-fit"]'
                )
                page.click(
                    '#measurement-detail form[data-action="review-fit"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#measurement-detail form[data-action="review-fit"]',
                    state="detached",
                )

                page.click('[data-view="parameters"]')
                page.wait_for_selector("#new-parameter")
                page.click("#new-parameter")
                page.wait_for_selector("#create-parameter-form")
                page.fill(
                    '#create-parameter-form input[name="symbol"]', "EJ_eff"
                )
                page.fill(
                    '#create-parameter-form input[name="canonical_name"]',
                    "等效约瑟夫森能",
                )
                page.fill(
                    '#create-parameter-form input[name="dimension"]', "energy"
                )
                page.fill(
                    '#create-parameter-form input[name="canonical_unit"]', "GHz"
                )
                page.fill(
                    '#create-parameter-form input[name="source_ref"]',
                    "E2E 参数来源",
                )
                page.click('#create-parameter-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('parameter-detail').textContent.includes('EJ_eff')"
                )
                page.wait_for_selector(
                    '#parameter-detail form[data-action="adjudicate-parameter"]'
                )
                page.click(
                    '#parameter-detail form[data-action="adjudicate-parameter"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('parameter-detail').textContent.includes('已确认')"
                )
                page.fill(
                    '#parameter-detail form[data-action="create-calibration"] input[name="previous_value"]',
                    "4.7",
                )
                page.fill(
                    '#parameter-detail form[data-action="create-calibration"] input[name="new_value"]',
                    "4.8",
                )
                page.click(
                    '#parameter-detail form[data-action="create-calibration"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('parameter-detail').textContent.includes('4.8')"
                )
                page.click(
                    '#parameter-detail button[data-action="approve-calibration"]'
                )
                page.wait_for_function(
                    "document.getElementById('parameter-detail').textContent.includes('approved')"
                )

                page.click('[data-view="master"]')
                page.wait_for_selector("[data-configuration]")
                page.wait_for_timeout(500)
                page.click("#new-requirement")
                page.fill(
                    '#create-requirement-form [name="title"]',
                    "E2E 频率需求",
                )
                page.click('#create-requirement-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('requirement-detail').textContent.includes('E2E 频率需求')"
                )
                page.wait_for_selector(
                    '#requirement-detail form[data-action="add-requirement-revision"]'
                )
                page.wait_for_timeout(500)
                page.fill(
                    '#requirement-detail form[data-action="add-requirement-revision"] input[name="target_min"]',
                    "4.5",
                )
                page.fill(
                    '#requirement-detail form[data-action="add-requirement-revision"] input[name="target_max"]',
                    "6.0",
                )
                page.fill(
                    '#requirement-detail form[data-action="add-requirement-revision"] input[name="unit"]',
                    "GHz",
                )
                page.click(
                    '#requirement-detail form[data-action="add-requirement-revision"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#requirement-detail form[data-action="review-requirement"]'
                )
                page.wait_for_timeout(500)
                page.click(
                    '#requirement-detail form[data-action="review-requirement"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#requirement-detail form[data-action="allocate-requirement"]'
                )
                page.wait_for_timeout(500)
                page.click(
                    '#requirement-detail form[data-action="allocate-requirement"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('requirement-detail').textContent.includes('OBJ-QC · target')"
                )

                page.locator("[data-configuration]").first.click()
                page.wait_for_selector('#bom-detail form[data-action="add-bom"]')
                page.wait_for_timeout(500)
                page.select_option(
                    '#bom-detail form[data-action="add-bom"] select[name="parent_object_id"]',
                    "OBJ-CHIP",
                )
                page.select_option(
                    '#bom-detail form[data-action="add-bom"] select[name="child_object_id"]',
                    "OBJ-Q1",
                )
                page.click(
                    '#bom-detail form[data-action="add-bom"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('bom-detail').textContent.includes('OBJ-CHIP → OBJ-Q1')"
                )

                page.click("#new-definition")
                page.fill(
                    '#create-definition-form input[name="name"]',
                    "E2E Transmon 模板",
                )
                page.fill(
                    '#create-definition-form input[name="kind"]', "器件"
                )
                page.fill(
                    '#create-definition-form textarea[name="attributes"]',
                    '{"EJ_GHz": 15}',
                )
                page.click('#create-definition-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('definition-detail').textContent.includes('E2E Transmon 模板')"
                )
                assert "EJ_GHz" in page.locator("#definition-detail").inner_text()
                definition_id = page.locator(
                    "[data-definition].selected"
                ).get_attribute("data-definition")

                page.click('[data-view="objects"]')
                page.wait_for_selector("#object-list [data-object]")
                page.click("#new-object")
                page.wait_for_selector("#create-object-form")
                page.wait_for_function(
                    "document.getElementById('create-object-form')"
                    ".elements.definition_id.options.length > 1"
                )
                page.select_option(
                    '#create-object-form select[name="definition_id"]',
                    definition_id,
                )
                assert (
                    page.locator(
                        '#create-object-form input[name="kind"]'
                    ).input_value()
                    == "器件"
                )
                page.fill(
                    '#create-object-form input[name="name"]', "E2E 模板实例"
                )
                page.select_option(
                    '#create-object-form select[name="parent_id"]', "OBJ-CHIP"
                )
                page.click('#create-object-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('trace').textContent.includes('E2E 模板实例')"
                )
                assert definition_id in page.locator("#trace").inner_text()

                page.click('[data-view="impact"]')
                page.wait_for_selector("[data-change]")
                page.wait_for_timeout(500)
                page.click("#new-change")
                page.select_option(
                    '#create-change-form [name="change_type"]', "other"
                )
                page.select_option(
                    '#create-change-form [name="entity_type"]', "object"
                )
                page.fill(
                    '#create-change-form [name="entity_id"]', "OBJ-QC"
                )
                page.fill('#create-change-form [name="reason"]', "E2E 变更单")
                page.click('#create-change-form button[type="submit"]')
                page.wait_for_function(
                    "document.getElementById('change-detail').textContent.includes('OBJ-QC')"
                )
                page.wait_for_selector(
                    '#change-detail form[data-action="compute-impact"]'
                )
                page.fill(
                    '#change-detail form[data-action="compute-impact"] textarea[name="field_diff"]',
                    '{"note": {"old": "a", "new": "b"}}',
                )
                page.click(
                    '#change-detail form[data-action="compute-impact"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('change-detail').textContent.includes('无受影响条目')"
                )

                page.locator('[data-change="CHG-REQ-001"]').click()
                page.wait_for_function(
                    "document.getElementById('change-detail').textContent.includes('CHG-REQ-001')"
                )
                page.wait_for_timeout(500)
                page.fill(
                    '#change-detail form[data-action="compute-impact"] textarea[name="field_diff"]',
                    '{"target_min": {"old": 4.0, "new": 4.5, "unit": "GHz"}}',
                )
                page.click(
                    '#change-detail form[data-action="compute-impact"] button[type="submit"]'
                )
                page.wait_for_selector(
                    '#change-detail form[data-action="confirm-impact"]'
                )
                detail_text = page.locator("#change-detail").inner_text()
                assert "MC-CHIP-IND" in detail_text, detail_text
                assert "需复核" in detail_text, detail_text
                page.click(
                    '#change-detail form[data-action="confirm-impact"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('change-detail').textContent.includes('影响清单 · confirmed')"
                )
                page.select_option(
                    '#change-detail form[data-action="override-impact"] select[name="classification"]',
                    "valid",
                )
                page.fill(
                    '#change-detail form[data-action="override-impact"] input[name="note"]',
                    "E2E 人工改判",
                )
                page.click(
                    '#change-detail form[data-action="override-impact"] button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('change-detail').textContent.includes('E2E 人工改判')"
                )

                page.click('[data-view="audit"]')
                page.wait_for_function(
                    "document.getElementById('audit-list').textContent.includes('confirm_impact')"
                )
                page.fill(
                    '#audit-filter-form input[name="action"]', "confirm_impact"
                )
                page.click(
                    '#audit-filter-form button[type="submit"]'
                )
                page.wait_for_function(
                    "document.getElementById('audit-list').textContent.includes('confirm_impact')"
                )
                page.click("#coverage-check")
                page.wait_for_function(
                    "document.getElementById('coverage-result').textContent.includes('100.0%')"
                )
                exercise_rabi(page, root)
                exercise_device(page)
                assert not console_errors, console_errors
                browser.close()
            print("E2E UI smoke passed")
            print(f"screenshot: {root / 'e2e.png'} (temporary)")
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    main()
