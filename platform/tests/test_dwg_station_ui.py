"""Headless contract tests for the two-file workstation bundle, without tkinter or AutoCAD calls."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace as NS

import pytest

from scripts import dwg_station_ui as ui


@pytest.fixture
def files(tmp_path, monkeypatch):
    src, task, dst = [tmp_path / name for name in ("芯片 A.dwg", "job-19.json", "候选 A.dwg")]
    src.write_bytes(b"AC1032\0simulated-source")
    job = dict(schema="QA-DWG-STATION/1", source_sha256=sha256(src.read_bytes()).hexdigest(),
               type="TEXT", handle="19", layer="原图", action="text", parameters={"text": "J3"})
    task.write_text(json.dumps(job), encoding="utf-8")
    monkeypatch.setattr(ui.station, "run", lambda *a: pytest.fail("No real AutoCAD session allowed"))
    return NS(src=src, task=task, dst=dst, job=job, receipt=Path(str(dst) + ".review.json"))


def test_standalone_import_uses_only_the_two_scripts(tmp_path):
    base = Path(__file__).resolve().parents[1]
    folder = tmp_path / "工程交接" / "scripts"
    folder.mkdir(parents=True)
    for filename in ("dwg_station.py", "dwg_station_ui.py"):
        shutil.copyfile(base / "scripts" / filename, folder / filename)
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); import dwg_station_ui as ui; "
                    "assert ui.station.SCHEMA=='QA-DWG-STATION/1'; "
                    "assert 'tkinter' not in sys.modules and 'pythoncom' not in sys.modules", str(folder)],
                   check=True, timeout=20)
    launcher = (base / "AutoCAD-Station.cmd").read_text(encoding="utf-8")
    assert r'"%~dp0scripts\dwg_station_ui.py"' in launcher and "pause" in launcher


def test_inspection_uses_no_job(files, monkeypatch):
    f = files
    out = f.src.with_name("objects.json")
    plan = ui.prepare(f.src, out)
    assert plan.raw is None and plan.digest == f.job["source_sha256"]
    assert str(f.src) in plan.summary and str(out) in plan.summary
    calls = []
    monkeypatch.setattr(ui.station, "run", lambda src, dst: calls.append((src, dst)) or
                        dict(source_sha256=plan.digest, entity_count=25, editable_count=12))
    result = ui.execute(plan)
    assert calls == [(f.src, out)] and "25" in result and "12" in result


@pytest.mark.parametrize("action,kind,params,expected", [
    ("text", "TEXT", {"text": "J3"}, "「J3」"),
    ("move", "LINE", {"dx": -1, "dy": 2.5}, "ΔX = -1，ΔY = 2.5"),
    ("radius", "ARC", {"radius": 11}, "半径改为 11"),
])
def test_exact_reviewed_task_executes_in_private_copy(files, monkeypatch, action, kind, params, expected):
    f = files
    f.job.update(action=action, type=kind, parameters=params)
    f.task.write_text(json.dumps(f.job), encoding="utf-8-sig")
    plan = ui.prepare(f.src, f.dst, f.task)
    assert all(value in plan.summary for value in
               ("句柄 19", kind, "原图摘要匹配", expected, str(f.dst), str(f.receipt), plan.digest))
    seen = []

    def fake(source, output, job):
        assert source == f.src and output == f.dst and job != f.task
        assert job.read_bytes() == f.task.read_bytes() and ui.station.read_task(job.read_bytes()) == f.job
        seen.append(job)
        return dict(source_sha256=plan.digest, candidate_sha256="c"*64, after=dict(handle="19"),
                    verified=True, task=f.job, compared_other_entities=24)

    monkeypatch.setattr(ui.station, "run", fake)
    msg = ui.execute(plan)
    assert len(seen) == 1 and not seen[0].exists()
    assert all(p in msg for p in (str(f.task), str(f.dst), str(f.receipt), "19", "24", "c"*64))


@pytest.mark.parametrize("path", ["dst", "receipt"])
def test_existing_file_never_overwritten(files, path):
    f = files
    target = getattr(f, path)
    target.write_bytes(b"preserve")
    with pytest.raises(ValueError, match="覆盖"):
        ui.prepare(f.src, f.dst, f.task)
    assert target.read_bytes() == b"preserve"


def test_mismatch_identifies_both_digests(files):
    f = files
    f.src.write_bytes(f.src.read_bytes() + b"another")
    with pytest.raises(ValueError, match="不匹配") as error:
        ui.prepare(f.src, f.dst, f.task)
    assert sha256(f.src.read_bytes()).hexdigest() in str(error.value)
    assert f.job["source_sha256"] in str(error.value)


@pytest.mark.parametrize("changed", ["src", "dst", "receipt", "task"])
def test_change_after_preview_rejected_before_com(files, changed):
    f = files
    plan = ui.prepare(f.src, f.dst, f.task)
    if changed == "task":
        f.job["parameters"]["text"] = "J9"
        f.task.write_text(json.dumps(f.job), encoding="utf-8")
    else:
        getattr(f, changed).write_bytes(b"AC1032\0changed")
    with pytest.raises(ValueError):
        ui.execute(plan)


@pytest.mark.parametrize("data", ["{}", "[]", '{"action":"delete"}', "x"*16385])
def test_malformed_and_oversized_job_rejected_before_com(files, data):
    files.task.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError):
        ui.prepare(files.src, files.dst, files.task)


def test_bad_receipt_not_shown_as_success(files, monkeypatch):
    plan = ui.prepare(files.src, files.dst, files.task)
    monkeypatch.setattr(ui.station, "run", lambda *args: dict(source_sha256=plan.digest, verified=False))
    with pytest.raises(ValueError, match="回读"):
        ui.execute(plan)
    assert not list(files.src.parent.glob("qa-job-*"))


@pytest.mark.parametrize("missing,expected", [
    ("tkinter", "Tcl/Tk"), ("tkinter.filedialog", "Tcl/Tk"),
    ("pythoncom", "pip install pywin32"), ("win32com.client", "pip install pywin32"),
])
def test_pre_window_dependency_failure(monkeypatch, capsys, missing, expected):
    monkeypatch.setattr(ui.sys, "platform", "win32")

    def fake(name):
        if name == missing:
            raise ImportError
        return NS(Tk=lambda: pytest.fail("Must not create a window"))

    monkeypatch.setattr(ui, "import_module", fake)
    assert ui.main() == 1 and expected in capsys.readouterr().err


def test_no_window_session(monkeypatch, capsys):
    def unavailable():
        raise OSError("no desktop")

    monkeypatch.setattr(ui, "_environment", lambda: (NS(Tk=unavailable), None, None))
    assert ui.main() == 1 and "图形会话" in capsys.readouterr().err


def test_com_error_does_not_echo_untrusted_messages():
    assert "ObjectDBX" in ui.explain(Exception("raw COM error"))
    assert "raw COM" not in ui.explain(Exception("raw COM error"))
    assert "已有" in ui.explain(FileExistsError()) or "已存在" in ui.explain(FileExistsError())
