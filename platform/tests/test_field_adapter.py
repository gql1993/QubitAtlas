"""Test the secondary worker with a real export of disposable synthetic data."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

from app.v2 import models as m
from scripts import check_field_adapter as adapter, field_dual_worker as worker
from scripts.check_field_release import check
from test_study_release import client, seed_release, setup, save, post, ST, P, BASE, URL, AUTH


def test_field_json_and_second_adapter(client,tmp_path):
    c=client
    doc, identifier=save(c,setup(c,tmp_path))
    value=post(c,ST+"/"+identifier+"/adopt",{"sha256":doc["sha256"]},201)
    with c.app.state.sessions() as s:
        s.add(m.Principal(id="reviewer",username="test/reviewer",display_name="reviewer"))
        s.commit()
    seed_release(c)
    post(c,BASE+"/parameters/"+value["id"]+"/review",{"status":"confirmed","note":"synthetic"},headers=AUTH)
    manifest=post(c,URL,{"study_id":identifier,"sha256":doc["sha256"],
                        "drawing_release_id":"release","note":"test"},201)
    item=URL+"/"+manifest["id"]
    post(c,item+"/publish",{"sha256":manifest["sha256"],"note":"fixture"},headers=AUTH)
    bundle=c.get(item+"/package",params=P)
    assert bundle.status_code==200
    assert check(BytesIO(bundle.content),manifest["sha256"])["recorded_status"]=="published"
    with ZipFile(BytesIO(bundle.content)) as z:
        field=tmp_path/"field.json"
        field.write_bytes(z.read("field.json"))
    assert "PASS" in worker.core.verify(field)
    result=adapter.trial(field)
    assert result.pop("sha256")==worker.hash_of(result)
    assert result["schema_unchanged"]
    assert result["primary"]["id"]!=result["alternative"]["id"]
    ok=result["success"]
    assert ok["job"]["status"]=="completed"
    assert ok["return"]["sha256"]==result["stable_return_sha256"]
    assert {"claim_job","complete_job"} <= set(ok["actions"])
    assert ok["return"]["max_matrix_delta_ff"]<1.e-6
    blocked=result["unavailable"]
    assert blocked["job"]["error_code"]=="TOOL_UNAVAILABLE" and blocked["job"]["status"]=="blocked"
    assert blocked["return"] is None and not blocked["job"]["log_artifact_sha"]
    forged=deepcopy(ok["return"])
    forged["f01_ghz"]+=.01
    del forged["sha256"]
    forged["sha256"]=worker.hash_of(forged)
    with pytest.raises(AssertionError):
        adapter.check_return(forged,doc,ok["return"]["software"])
    doc["matrix_ff"][0][1]-=.5
    del doc["sha256"]
    doc["sha256"]=worker.hash_of(doc)
    forged_field=tmp_path/"bad.json"
    forged_field.write_bytes(worker.encode(doc))
    failed=adapter.run_job(c,forged_field,adapter.register(c,ok["return"]["software"]),
                           Path(sys.executable),"negative")
    assert failed["job"]["status"]=="failed" and failed["job"]["error_code"]=="FIELD_MISMATCH"
    assert failed["return"] is None
