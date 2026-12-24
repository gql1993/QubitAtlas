"""Exercise the exported Python files in a process outside the application."""

from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.v2.api import create_v2_app
from app.v2.rabi_analysis import CHECK_HEADER, MAX_BYTES, SCAN_HEADER
from app.v2.rabi_replay import verify_frozen


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "0")
    app = create_v2_app(f"sqlite:///{(tmp_path / 'test.db').as_posix()}", data_dir=tmp_path)
    with TestClient(app, base_url="http://testserver/v1/rabi/") as connection:
        yield connection
    app.state.engine.dispose()


def _files():
    # Deliberately synthetic. No nominal SQ-01 data is used in these tests.
    lines = [SCAN_HEADER]
    for t in range(0, 321, 4):
        y = round(500 - 435 * math.exp(-t / 490) * math.cos(math.pi * t / 25))
        lines.append(f"SYNTHETIC,A,1,5e9,{t},{1000-y},{y},0,1000")
    b = CHECK_HEADER + "\n" + "\n".join([
        "SYNTHETIC,B,2,I,0,99,1,0,100",
        "SYNTHETIC,B,2,X,25,4,96,0,100",
        "SYNTHETIC,B,2,XX,25,96,3,1,100",
    ])
    return {"scan": ("a.csv", "\r\n".join(lines).encode()), "check": ("b.csv", b.encode())}


def _replay(tmp_path: Path, *args, succeeds=True):
    command = [sys.executable, "-X", "utf8", "rabi_replay.py", *args]
    run = subprocess.run(command, cwd=tmp_path, encoding="utf-8", capture_output=True, timeout=90)
    if succeeds:
        assert run.returncode == 0, run.stderr
        assert "SHA-256 and numerical results match" in run.stdout
    else:
        assert run.returncode != 0
        assert "SHA-256 mismatch" in run.stderr


def test_published_analog_reference_and_spectrum(client, tmp_path):
    result = client.get("reference").json()
    summary = result["summary"]
    assert summary["points"] == 2211
    assert summary["global_rate_MHz"] == pytest.approx(17.600479, abs=1e-4)
    assert summary["ideal_half_period_ns"] == pytest.approx(28.40832, abs=1e-4)
    assert summary["rate_se_MHz"] > 0
    assert len(result["traces"]) == 11
    for trace in result["traces"]:
        assert len(trace["points"]) == 201
        for point in trace["points"]:
            assert point["observed"] - point["fitted"] == pytest.approx(point["residual"])
    params = dict(ic1_na=20, ic2_na=18, capacitance_ff=80, flux_phi0=0.1)
    f01 = client.get("transmon", params=params).json()["f01_ghz"]
    assert f01 == pytest.approx(5.643702, abs=1e-5)
    params.update(drive_mhz=17.6, detuning_mhz=0)
    response = client.get("reference.zip", params=params)
    assert response.headers["content-type"] == "application/zip"
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert json.loads(archive.read("expected/results.json")) == result
        assert len(archive.read("expected/points.csv").splitlines()) == 2212
        assert len(archive.read("expected/prediction.csv").splitlines()) == 202
        assert json.loads(archive.read("expected/spectrum.json"))["f01_ghz"] == f01
        assert "raw/scan.csv" not in archive.namelist()
        archive.extractall(tmp_path)
    _replay(tmp_path)


def test_freeze_and_independent_validation_and_tamper(client, tmp_path):
    files = _files()
    a = {"scan": files["scan"]}
    initial = client.post("analyze", files=a)
    assert initial.status_code == 200, initial.text
    assert initial.headers["cache-control"] == "no-store"
    digest = hashlib.sha256(a["scan"][1]).hexdigest()
    assert initial.json()["scan_sha256"] == digest
    assert initial.json()["validation"] is None
    assert client.post("analyze", files=files).status_code == 422
    frozen = dict(pulse_ns=25, scan_sha256=digest)
    frozen_zip = tmp_path / "frozen-A.zip"
    frozen_zip.write_bytes(client.post("review.zip", files=a, data=frozen).content)
    recorded = hashlib.sha256(frozen_zip.read_bytes()).hexdigest()
    with ZipFile(frozen_zip) as z:
        assert "raw/check.csv" not in z.namelist()
        assert json.loads(z.read("parameters.json"))["pulse_ns"] == 25
    for endpoint in ("analyze", "review.zip"):
        for bad in ({"pulse_ns": 26}, {"scan_sha256": "f" * 64}, {"pulse_ns": "nan"}):
            assert client.post(endpoint, files=files, data={**frozen, **bad}).status_code == 422
    result = client.post("analyze", files=files, data=frozen).json()
    assert result["fit"] == initial.json()["fit"]
    assert result["validation"]["contrast"]["value"] == pytest.approx(0.95)
    assert result["validation"]["sequences"]["XX"]["other_fraction"] == 0.01
    response = client.post("review.zip?drive_mhz=20&detuning_mhz=0", files=files, data=frozen)
    assert response.status_code == 200, response.text
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("raw/scan.csv") == files["scan"][1]
        assert archive.read("raw/check.csv") == files["check"][1]
        assert json.loads(archive.read("expected/results.json")) == result
        assert not any("rabi_reference/" in f for f in archive.namelist())
        archive.extractall(tmp_path)
    _replay(tmp_path, "--frozen", frozen_zip.name, "--frozen-sha256", recorded)
    config = json.loads((tmp_path / "parameters.json").read_bytes())
    with pytest.raises(ValueError, match="pulse_ns"):
        verify_frozen(dict(config, pulse_ns=26), frozen_zip, recorded)
    with pytest.raises(ValueError, match="SHA-256"):
        verify_frozen(config, frozen_zip, "f" * 64)
    (tmp_path / "raw/check.csv").write_bytes(files["check"][1] + b"\n")
    _replay(tmp_path, succeeds=False)


def test_templates_invalid_uploads_and_limits(client):
    for name, header in [("scan", SCAN_HEADER), ("check", CHECK_HEADER)]:
        assert client.get(f"templates/{name}.csv").text.strip() == header
    assert client.get("templates/protocol.md").status_code == 404
    assert "Q1" in client.get("protocol.md").text
    assert client.get("model?drive_mhz=20&detuning_mhz=0&max_ns=25").json()["points"][-1]["p1"] == pytest.approx(1)
    assert client.get("model?drive_mhz=nan&detuning_mhz=0&max_ns=25").status_code == 422
    assert client.get("reference.zip?drive_mhz=20").status_code == 422
    assert client.post("analyze", files={"scan": ("a", b"bad")}).status_code == 422
    assert client.post("analyze", files={"scan": ("a", b"a" * (MAX_BYTES + 1))}).status_code == 413


def test_case_routes_obey_existing_auth(client, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({"test": {"principal_id": "demo", "roles": ["reviewer"]}}))
    for name in ("reference", "reference.zip", "templates/check.csv", "model", "transmon", "protocol.md"):
        assert client.get(name).status_code == 401
    for name in ("analyze", "review.zip"):
        assert client.post(name, files=_files()).status_code == 401
    assert client.get("templates/scan.csv", headers={"Authorization": "Bearer test"}).status_code == 200
