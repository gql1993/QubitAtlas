"""Only isolated fixtures; never approve an actual drawing or project record."""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZipFile
import pytest
from scripts.check_field_release import check

from app.v2 import models as m
from test_study_archive import client, post, setup, save, AUTH, BASE, P, ST

URL = BASE+"/study-releases"
PROJECT = P["project_id"]


def seed_release(c):
    now = datetime.now(timezone.utc)
    with c.app.state.sessions() as s:
        for author, role in (("designer","admin"), ("reviewer","reviewer")):
            s.add(m.RoleAssignment(id="role-"+author, principal_id=author, role_id=role,
                scope="project", project_id=PROJECT, granted_by=author))
        for name, raw in (("drawing.dxf",b"fixture"), ("drawing.pdf",b"%PDF-1.7\nfixture\n%%EOF")):
            blob = c.app.state.storage.save_bytes(raw,name,"application/octet-stream")
            s.add(m.Artifact(sha256=blob.sha256, byte_size=len(raw), media_type=blob.media_type))
        s.flush()
        key = sha256(b"fixture").hexdigest()
        s.add(m.Drawing(id="drawing", project_id=PROJECT, number="fixture", title="Synth", kind="dxf",
            object_id="OBJ-Q1", tool_route="fixture", status="published", current_revision_id="rev"))
        s.add(m.InputBaseline(id="base",project_id=PROJECT,configuration_id="CFG-SQ01-DESIGN",state="design",
            status="frozen",frozen_at=now,frozen_by="designer"))
        s.flush()
        s.add(m.DrawingRevision(id="rev",drawing_id="drawing",revision_no=1,source_revision="A",
            artifact_sha=key,filename="drawing.dxf",status="verified",created_by="designer",
            reviewed_by="reviewer",reviewed_at=now))
        s.flush()
        s.add(m.BaselineItem(id="src",baseline_id="base",entity_type="drawing",entity_id="drawing",
            revision_id="rev",artifact_sha=key))
        s.add(m.DrawingRelease(id="release",drawing_id="drawing",source_revision_id="rev",
            input_baseline_id="base",pdf_artifact_sha=blob.sha256,pdf_filename="drawing.pdf",
            status="published",approved_by="reviewer",approved_at=now))
        s.commit()


def test_manifest(client,tmp_path):
    c=client
    doc, fid=save(c, setup(c,tmp_path))
    value=post(c,ST+"/"+fid+"/adopt",{"sha256":doc["sha256"]},201)
    req={"study_id":fid, "sha256":doc["sha256"],"drawing_release_id":"release","note":"fixture"}
    post(c,URL,req,403)
    with c.app.state.sessions() as s:
        s.add(m.Principal(id="reviewer", username="test/reviewer",display_name="reviewer"))
        s.commit()
    seed_release(c)
    post(c,URL,req,422)
    post(c,BASE+"/parameters/"+value["id"]+"/review",{"status":"confirmed","note":"fixture"},headers=AUTH)
    with c.app.state.sessions() as s:
        s.get(m.BaselineItem,"src").revision_id="wrong"
        s.commit()
    post(c,URL,req,422)
    with c.app.state.sessions() as s:
        s.add(m.Project(id="another",code="OTHER",name="Other"))
        s.flush()
        s.get(m.BaselineItem,"src").revision_id="rev"
        s.get(m.InputBaseline,"base").project_id="another"
        s.commit()
    post(c,URL,req,422)
    with c.app.state.sessions() as s:
        s.get(m.InputBaseline,"base").project_id=PROJECT
        s.commit()
    manifest=post(c,URL,req,201)
    post(c,URL,req,422)
    url=URL+"/"+manifest["id"]
    decision={"sha256":manifest["sha256"], "note":"fixture"}
    post(c,url+"/publish",decision,422)
    post(c,url+"/publish",{**decision,"sha256":"1"*64},422,headers=AUTH)
    assert c.get(url+"/package",params=P).status_code==422
    post(c,url+"/publish",decision,headers=AUTH)
    coverage=lambda:c.get("/v1/provenance/coverage",params=P).json()["simulation_runs"]
    assert coverage()["publication_coverage"]==1
    package=c.get(url+"/package",params=P)
    assert package.status_code==200,package.text[:200]
    with pytest.raises(ValueError, match="Unexpected manifest"):
        check(BytesIO(package.content),"f"*64)
    assert check(BytesIO(package.content),manifest["sha256"])["recorded_status"]=="published"
    with ZipFile(BytesIO(package.content)) as archive:
        meta=json.loads(archive.read("manifest.json"))
        assert meta["sha256"]==manifest["sha256"]
        for _,_,_,key,role in meta["items"]:
            if key:
                assert sha256(archive.read(meta["files"][role])).hexdigest()==key
        assert json.loads(archive.read("field.json"))==doc
    with c.app.state.sessions() as s:
        pdf = s.get(m.DrawingRelease,"release").pdf_artifact_sha
    f=c.app.state.storage.path_for(pdf)
    saved=f.read_bytes()
    f.write_bytes(b"changed")
    assert coverage()["publication_coverage"]==0
    assert c.get(url+"/package",params=P).status_code==422
    f.write_bytes(saved)
    post(c,url+"/withdraw",decision,headers=AUTH)
    assert coverage()["publication_coverage"] is None
    assert c.get(url+"/package",params=P).status_code==200
    assert c.get(URL,params=P).json()["items"][0]["status"]=="withdrawn"
    with c.app.state.sessions() as s:
        s.get(m.RoleAssignment,"role-designer").project_id="another"
        s.commit()
    assert c.get(URL,params=P).status_code==403
    with c.app.state.sessions() as s:
        s.get(m.Principal,"reviewer").status="disabled"
        s.commit()
    assert c.get(url+"/package",params=P,headers=AUTH).status_code==403
