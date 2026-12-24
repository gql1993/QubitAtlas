"""No workbench database. These are synthetic byte fixtures for the archive service."""
from hashlib import sha256
import io
import json
import math
import subprocess
import sys
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2 import models as m
from app.v2.api import create_v2_app
from app.v2.rabi_analysis import CHECK_HEADER, SCAN_HEADER
from app.v2.seed import seed_golden_cases


API = "/v1/rabi/archives"
PROJECT = {"project_id": "PRJ-SQ01"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED","0")
    app = create_v2_app(f"sqlite:///{(tmp_path/'test.db').as_posix()}", data_dir=tmp_path)
    with app.state.sessions() as db:
        seed_golden_cases(db)
    with TestClient(app) as c:
        setup(c)
        yield c
    app.state.engine.dispose()


def setup(c):
    with c.app.state.sessions() as db:
        db.add(m.Sample(id="S-42", object_id="OBJ-CHIP", serial_number="LAB-42", **PROJECT))
        db.commit()
    d = c.post("/v1/drawings", json={**PROJECT, "number":"SQ01-RABI-TIMING", "title":"test",
               "object_id":"OBJ-WAVE", "kind":"measurement_diagram"}).json()
    raw = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
    rev = c.post("/v1/drawings/"+d["id"]+"/revisions",data={"source_revision":"A"},
                 files={"file":("timing.dxf",raw)}).json()
    recipe = c.post("/v1/test-recipes",json={**PROJECT, "id":"RCP-SQ01-RABI", "kind":"rabi",
        "name":"fixture", "object_id":"OBJ-WAVE","drawing_revision_id":rev["id"]})
    assert recipe.status_code == 201,recipe.text


def scan():
    lines = [SCAN_HEADER]
    for t in range(0, 321, 4):
        y = round(500 - 435*math.exp(-t/490)*math.cos(math.pi*t/25))
        lines.append(f"LAB-42,RA,1,5e9,{t},{1000-y},{y},0,1000")
    return "\r\n".join(lines).encode()


def check():
    return (CHECK_HEADER + "\n" + "\n".join([
        "LAB-42,RB,2,I,0,99,1,0,100",
        "LAB-42,RB,2,X,25,4,96,0,100",
        "LAB-42,RB,2,XX,25,96,3,1,100",
    ])).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def post_a(c, files=None, **kwargs):
    recipe = c.get(API).json()["recipes"][0]
    params = {"sample_id":"S-42","recipe_revision_id":recipe["revision_id"],"temperature_k":.02,
              "power_dbm":-110, "reference_plane":"device", "flux_phi0":.1,
              "calibration_at":"2025-11-01T10:20:00+08:00","measured_at":"2025-11-01T10:25:00+08:00",
              "frozen_at":"2025-11-01T10:30:00+08:00", "scan_sha256":digest(scan()),"pulse_ns":25,
              "clock_ns":.5,"min_contrast":.6,"max_return_error":.1,"max_other_fraction":.1,
              "decision_rule":"review 95% intervals and drift",**kwargs}
    uploads = {"scan":("a.csv",scan()),"waveform":("pulse.bin",b"waveform"),
               "classifier":("c.json",b'{"sample_serial":"LAB-42","calibration_run_id":"RC","rule":"I>0"}'),
               "calibration":("cal.csv",b"calibration fixture"),**(files or {})}
    return c.post(API, data={"metadata":json.dumps(params)},files=uploads)


def post_b(c, card, raw=None, files=None, **kwargs):
    raw = raw or check()
    params = {"check_sha256":digest(raw), "frozen_zip_sha256":card["zip_sha256"], "temperature_k":.02,
              "power_dbm":-110,"reference_plane":"device","flux_phi0":.1,"measured_at":"2025-11-01T10:45:00+08:00",
              **kwargs}
    return c.post(API+"/"+card["id"]+"/check",data={"metadata":json.dumps(params)},
                  files={"check":("b.csv",raw),**(files or {})})


def test_archive_restore_replay_and_audit(client, tmp_path):
    c=client
    info=c.get(API).json()
    assert len(info["samples"])==len(info["recipes"])==1 and not info["items"]
    a=post_a(c)
    assert a.status_code==201,a.text
    a=a.json()
    b=post_b(c,a,power_dbm=-113)
    assert b.status_code==201,b.text
    b=b.json()
    assert b["parent_id"]==a["id"] and b["freeze"]==a["freeze"]
    assert any("power_dbm" in t for t in b["warnings"])
    assert post_a(c).status_code==422 and post_b(c,a).status_code==422
    assert len(c.get(API).json()["items"])==2
    archive = None
    for card in (a,b):
        base=API+"/"+card["id"]
        doc=c.get(base+"/replay")
        assert doc.status_code==200,doc.text
        assert doc.json()["scan"].encode()==scan()
        assert doc.json()["check"]==(check().decode() if card["stage"]=="B" else None)
        bundle=c.get(base+"/package")
        assert bundle.status_code==200 and digest(bundle.content)==card["zip_sha256"]
        assert bundle.headers["Cache-Control"]=="no-store"
        with ZipFile(io.BytesIO(bundle.content)) as z:
            assert z.read("evidence/waveform.bin")==b"waveform"
            assert z.read("evidence/calibration.bin")==b"calibration fixture"
            assert json.loads(z.read("evidence/case_card.json"))["freeze"]==a["freeze"]
            assert json.loads(z.read("expected/results.json"))==doc.json()["result"]
            if card["stage"]=="B":
                z.extractall(tmp_path/"ab")
            else:
                archive=tmp_path/"a.zip"
                archive.write_bytes(bundle.content)
    proc = subprocess.run([sys.executable,"-B","-X","utf8","rabi_replay.py","--frozen",str(archive),
                           "--frozen-sha256",a["zip_sha256"]],cwd=tmp_path/"ab",capture_output=True,timeout=60)
    assert proc.returncode==0,proc.stderr
    # Even if B's internal checksum file is regenerated, its original A
    # waveform is still pinned by the independently retained A digest.
    wave = tmp_path / "ab/evidence/waveform.bin"
    sums = tmp_path / "ab/SHA256SUMS.txt"
    wave.write_bytes(b"replacement")
    sums.write_text(sums.read_text(encoding="utf-8").replace(digest(b"waveform"),digest(wave.read_bytes())),
                    encoding="utf-8")
    changed = subprocess.run(proc.args,cwd=tmp_path/"ab",capture_output=True,timeout=60)
    assert changed.returncode and b"Frozen evidence mismatch: waveform" in changed.stderr
    with c.app.state.sessions() as db:
        assert db.scalar(select(func.count()).select_from(m.AuditEvent).where(
            m.AuditEvent.action.in_(["archive_rabi_a","archive_rabi_b"])))==2
        assert db.get(m.MeasurementRun,a["id"]).status=="recorded"
        assert db.get(m.MeasurementRun,b["id"]).drawing_revision_id==a["recipe"]["drawing_revision_id"]
        assert db.scalar(select(func.count()).select_from(m.ProvenanceEdge).where(
            m.ProvenanceEdge.output_id==b["id"]))==3
    c.app.state.storage.path_for(a["counts_sha256"]).write_bytes(b"changed")
    assert c.get(API+"/"+b["id"]+"/replay").status_code==422


def test_roles_immutable_freeze_and_invalid_data(client,monkeypatch):
    c=client
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED","1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS",json.dumps({"viewer":{"principal_id":"USR-REVIEWER","roles":["reviewer"]}}))
    assert c.get(API).status_code==401
    c.headers.update({"Authorization":"Bearer viewer"})
    assert post_a(c).status_code==403
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED","0")
    del c.headers["Authorization"]
    for invalid in ({"sample_id":"SMP-SQ01-A01"},{"clock_ns":3},{"calibration_at":"2025-11-01T10:00"},
                    {"min_contrast":2},{"frozen_at":"2020-01-01T00:00Z"},{"recipe_revision_id":"unknown"},
                    {"scan_sha256":"0"*64}):
        assert post_a(c,**invalid).status_code==422
    assert post_a(c,files={"classifier":("c.json",b'{"sample_serial":"LAB-42","calibration_run_id":"RA","rule":"x"}')}).status_code==422
    assert post_a(c,files={"calibration":("test.csv",scan())}).status_code==422
    assert post_a(c,files={"source":("counts.h5",b"data")}).status_code==422
    assert not c.get(API).json()["items"]
    a=post_a(c).json()
    for changed in (b"RA",b"RC"):
        assert post_b(c,a,check().replace(b"RB",changed)).status_code==422
    assert post_b(c,a,frozen_zip_sha256="0"*64).status_code==422
    assert post_b(c,a,measured_at="2025-11-01T10:30:00+08:00").status_code==422
    assert post_b(c,a,check().replace(b"42",b"43")).status_code==422
    assert post_b(c,a,check().replace(b",25,",b",26,")).status_code==422
    assert len(c.get(API).json()["items"])==1


def test_converted_attachment_consistency(client):
    raw=b"opaque counts dataset"
    meta={"format":"counts-h5","stage":"scan","sample_serial":"LAB-42","run_id":"RA",
          "source_sha256":digest(raw),"output_sha256":digest(scan())}
    files={"source":("x.h5",raw),"conversion":("x.json",json.dumps(meta).encode())}
    assert post_a(client,files={**files,"source":("x.h5",b"tampered")}).status_code==422
    saved=post_a(client,files=files)
    assert saved.status_code==201,saved.text
    assert post_b(client,saved.json()).status_code==422
    meta.update(stage="check",run_id="RB",source_sha256=digest(b"b"),output_sha256=digest(check()))
    files={"source":("b.h5",b"b"),"conversion":("b.json",json.dumps(meta).encode())}
    result=post_b(client,saved.json(),files=files)
    assert result.status_code==201,result.text
    assert client.get(API+"/"+result.json()["id"]+"/replay").status_code==200
