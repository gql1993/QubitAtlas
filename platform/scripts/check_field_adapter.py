"""Exercise a second numerical adapter through existing tool and report-job contracts.

Uses an isolated SQLite project, one child process and an ordinary field JSON.
No connection to production. Run from platform/ using python -m scripts.check_field_adapter.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
import numpy as np
from sqlalchemy import inspect

from app.v2 import models as m
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases
from scripts import field_dual_worker as worker


def call(client, endpoint, data=None):
    response=client.get(endpoint) if data is None else client.post(endpoint,json=data)
    response.raise_for_status()
    return response.json()


def invoke(python, source=None):
    args=[str(python),"-I","-X","utf8",str(worker.WORKER)]
    if source:
        args.append(str(source.resolve()))
    env={k:v for k,v in os.environ.items() if k.upper() in
         {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","HOME","USERPROFILE","SYSTEMDRIVE"}}
    env.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1")
    done=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,env=env,timeout=90,check=False)
    if done.returncode:
        if b"ModuleNotFoundError" in done.stderr:
            raise FileNotFoundError("Missing solver dependencies")
        raise ValueError("Worker rejected the trial or returned an error")
    return json.loads(done.stdout)


def register(client, installation):
    identity=worker.hash_of(installation)[:16]
    manifest={
        "id":"TOOL-SQ01-GAPS-"+identity,"name":"SQ01 gap potential check",
        "version":worker.SCHEMA+"-"+identity,"owner":"sample only",
        "capabilities":["report","field","independent-gap-potential"],
        "environment":worker.encode(installation).decode(),
        "license":"Local Python, NumPy and SciPy. Subject to installed package licences.",
        "input_schema":worker.FIELD,"output_schema":worker.SCHEMA,
        "error_codes":["TOOL_UNAVAILABLE","FIELD_MISMATCH","TIMEOUT","RETURN_INVALID"],
    }
    response=client.get("/v1/tools/"+manifest["id"])
    if response.status_code==404:
        call(client,"/v1/tools",manifest)
    actual=call(client,"/v1/tools/"+manifest["id"])
    if actual!={**manifest,"status":"active"}:
        raise ValueError("Registration mismatch")
    return actual


def check_return(packet, document, installation):
    body=dict(packet)
    checksum=body.pop("sha256")
    if (worker.hash_of(body)!=checksum or body["software"]!=installation
            or body["schema"]!=worker.SCHEMA or body["primary_solver"]!=worker.FIELD
            or body["field_sha256"]!=document["sha256"] or body["terminal_order"]!=["Q1","R1","XY"]
            or body["grid"]!=document["mesh"]["grid"]
            or body["mask_sha256"]!=document["mesh"]["mask_sha256"]):
        raise ValueError("Wrong software, input, schema or digest")
    matrix=np.asarray(body["matrix_ff"])
    if matrix.shape!=(3,3) or not np.isfinite(matrix).all():
        raise ValueError("Invalid returned matrix")
    np.testing.assert_allclose(matrix,document["matrix_ff"],rtol=1.e-8,atol=1.e-6)
    energy=document["energy"]
    np.testing.assert_allclose(body["capacitance_ff"],energy["capacitance_ff"],rtol=1.e-8)
    for key in ("f01_ghz","f12_ghz","anharmonicity_mhz"):
        np.testing.assert_allclose(body[key],energy["spectrum"][key],rtol=1.e-8,atol=1.e-5 if key.endswith("_mhz") else 1.e-8)


def _record(client,raw,file):
    obj=client.app.state.storage.save_bytes(raw,file,"application/json")
    with client.app.state.sessions() as db:
        if not db.get(m.Artifact,obj.sha256):
            db.add(m.Artifact(sha256=obj.sha256,byte_size=len(raw),media_type=obj.media_type))
            db.commit()
    return obj.sha256


def run_job(client,path,tool,python,case):
    source=path.read_bytes()
    fingerprint=_record(client,source,"field.json")
    job_request={"project_id":"PRJ-SQ01","type":"report","tool_id":tool["id"],
                 "input_sha256":fingerprint,"idempotency_key":"gap:"+case+":"+fingerprint,
                 "parameters":{"case":case,"input_artifact":fingerprint,"output_schema":worker.SCHEMA}}
    job=call(client,"/v1/jobs",job_request)
    url="/v1/jobs/"+job["id"]
    if call(client,"/v1/jobs",job_request)["id"]!=job["id"]:
        raise ValueError("Duplicate queue item")
    call(client,url+"/claim",{})
    saved=client.app.state.storage.path_for(fingerprint)
    result=None
    try:
        frozen=worker.core.read(saved)
        packet=invoke(python,saved)
        try:
            check_return(packet,frozen,json.loads(tool["environment"]))
        except (TypeError,ValueError,KeyError,AssertionError):
            action,params="fail",{"error_code":"RETURN_INVALID","error_message":"Numerical return mismatch"}
        else:
            result=packet
            logsha=_record(client,worker.encode(packet),"dual-result.json")
            action,params="complete",{"log_artifact_sha":logsha,"note":"Numerical return verified"}
    except OSError:
        action,params="block",{"error_code":"TOOL_UNAVAILABLE","error_message":"Python worker unavailable"}
    except subprocess.TimeoutExpired:
        action,params="fail",{"error_code":"TIMEOUT","error_message":"Exceeded 90 s"}
    except (KeyError,TypeError,ValueError,AssertionError,ArithmeticError):
        action,params="fail",{"error_code":"FIELD_MISMATCH","error_message":"Invalid field or inconsistent result"}
    record=call(client,url+"/"+action,params)
    events=call(client,url+"/events")["items"]
    if record["status"]=="completed":
        raw=client.app.state.storage.path_for(record["log_artifact_sha"]).read_bytes()
        if sha256(raw).hexdigest()!=record["log_artifact_sha"] or json.loads(raw)!=result:
            raise ValueError("Artifact tracking mismatch")
    return {"job":record,"actions":[event["action"] for event in events],"return":result}


def exercise(source, python, root):
    app=create_v2_app(f"sqlite:///{(root/'registry.db').as_posix()}",data_dir=root)
    try:
        with app.state.sessions() as db:
            seed_golden_cases(db)
        tables=sorted(inspect(app.state.engine).get_table_names())
        with TestClient(app) as client:
            primary=next(tool for tool in call(client,"/v1/tools/study-presets",{})["items"]
                         if "field" in tool["capabilities"])
            installation=invoke(python)
            tool=register(client,installation)
            if register(client,installation)!=tool:
                raise ValueError("Non-idempotent manifest")
            success=run_job(client,source,tool,python,"verification")
            absent=run_job(client,source,tool,root/"absent-python","missing")
            if success["job"]["status"]!="completed" or absent["job"]["status"]!="blocked" or absent["return"]:
                raise ValueError("Unexpected contract result")
            repeat=invoke(python,source)
            if repeat!=success["return"]:
                raise ValueError("The repeated numerical response changed")
            if tables!=sorted(inspect(app.state.engine).get_table_names()):
                raise ValueError("Tool registration changed the schema")
            evidence={"schema":"sq01-tool-trial-v1","scope":"Disposable SQLite project. No service deployment.",
                      "primary":primary,"alternative":tool,"success":success,"unavailable":absent,
                      "schema_unchanged":True,"stable_return_sha256":repeat["sha256"]}
            return {**evidence,"sha256":worker.hash_of(evidence)}
    finally:
        app.state.engine.dispose()


def trial(source,python=Path(sys.executable)):
    with TemporaryDirectory() as folder,patch.dict(os.environ,{"PLATFORM_V2_AUTH_REQUIRED":"0"}):
        return exercise(source,python,Path(folder))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("field",type=Path)
    parser.add_argument("--python",type=Path,default=Path(sys.executable),help="Trusted local Python with NumPy/SciPy")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    report=trial(args.field,args.python)
    with args.out.open("x",encoding="utf-8") as f:
        json.dump(report,f,indent=2,ensure_ascii=False,allow_nan=False)
    print("registered",report["alternative"]["id"],"stable",report["stable_return_sha256"],
          report["unavailable"]["job"]["error_code"])
