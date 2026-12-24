"""Export real API reports from synthetic sources, then replay independently of the API."""
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from app.v2.device_concept import DIRECTORY, FILES
from app.v2.device_solver import digest
from scripts import replay_drawing_edit as offline
from test_drawing_edits import A01, DRAFTS, EDITOR, PROJECT, client, plan_request, post
from test_timing_edits import _execute, _file, _identify, _intent, _upload


@pytest.fixture
def pulse(client, tmp_path):
    rid, raw = _upload(client)
    plan = _intent(client, _identify(client, rid))
    draft = _execute(client, plan, drive_mhz=24.5, detuning_mhz=1.)
    report, before, after = [tmp_path / name for name in ("edit.json", "original.dxf", "updated.dxf")]
    report.write_bytes(_file(client, draft, "json"))
    before.write_bytes(raw)
    after.write_bytes(_file(client, draft, "dxf"))
    return report, before, after


def test_cli_replays_pulse_outside_project(pulse, tmp_path):
    report, before, after = pulse
    expected = json.loads(report.read_bytes())["feedback"]
    cmd = [sys.executable, "-X", "utf8", str(Path(offline.__file__).resolve()),
           "--report", str(report), "--before", str(before), "--after", str(after),
           "--report-sha256", sha256(report.read_bytes()).hexdigest()]
    result = subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=90, encoding="utf8")
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["ok"] and output["external_digest_checked"] and output["dxf_checked"]
    assert output["kind"] == "pulse" and output["delta"]["pulse_ns"] == -8
    assert output["delta"]["p1"] == pytest.approx(expected["delta"]["p1"])
    assert output["feedback_sha256"] == expected["sha256"]


def test_rejects_wrong_or_rehashed_inputs(pulse, capsys):
    report, before, after = pulse
    assert offline.main(["--report", str(report), "--before", str(after), "--after", str(before)]) == 1
    assert "SHA-256" in capsys.readouterr().err
    with pytest.raises(ValueError, match="SHA-256"):
        offline.replay(*pulse, report_sha256="0"*64)
    record = json.loads(report.read_bytes())
    feedback = record["feedback"]
    feedback["before"]["p1"] += .1
    report.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        offline.replay(*pulse)
    feedback["sha256"] = digest({k:v for k,v in feedback.items() if k != "sha256"})
    report.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="before.p1"):
        offline.replay(*pulse)
    record["readback"]["after"]["pulse_ns"] += 1
    report.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="readback.after.pulse_ns"):
        offline.replay(*pulse)


def test_gds_replay_and_optional_dxf_pair(client, tmp_path):
    source = post(client, "recognize", A01)
    plan = post(client, "plan", plan_request(source))
    preview = post(client, "execute", {**PROJECT, "plan_id": plan["plan_id"], "grid": 512})
    path = f"{DRAFTS}/{preview['preview_id']}/files/"
    root = tmp_path / "reference" / DIRECTORY
    report = tmp_path / "edit.json"
    report.write_bytes(client.get(path + "json", headers=EDITOR).content)
    before, dxf1 = (root / FILES[k][0] for k in ("gds", "dxf"))
    after, dxf2 = tmp_path / "updated.gds", tmp_path / "updated.dxf"
    with ZipFile(io.BytesIO(client.get(path + "zip", headers=EDITOR).content)) as z:
        trial = json.loads(z.read("report.json"))["trial"]
        after.write_bytes(z.read(trial + ".gds"))
        dxf2.write_bytes(z.read(trial + ".dxf"))
    args = (report, before, after)
    with pytest.raises(ValueError, match="同时"):
        offline.replay(*args, dxf1)
    with pytest.raises(ValueError, match="SHA-256"):
        offline.replay(*args, dxf2, dxf1)
    with pytest.raises(ValueError, match="SHA-256"):
        offline.replay(report, before, before)
    check = offline.replay(*args, dxf1, dxf2)
    assert check["dxf_checked"] and not check["external_digest_checked"]
    assert check["delta"]["gap_um"] == 30 and check["status"] == "mesh_sensitive"
    assert check["delta"]["f01_mhz"] == pytest.approx(preview["edit"]["feedback"]["delta"]["f01_mhz"])
    assert not offline.replay(*args)["dxf_checked"]
