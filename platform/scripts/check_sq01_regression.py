"""Re-run SQ-01 T13 numeric and change-impact checks on a disposable project.

From platform/: python -X utf8 -m scripts.check_sq01_regression NEW_FOLDER
The fixture is the reference. This command never reads the live project database,
sends data externally or signs decisions. It fails on an existing output folder.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.v2 import impact, models as m, seed
from app.v2.api import create_v2_app


def compare(session, case, assessment):
    def target(row):
        return row["target_type"], row["target_id"]

    rows = sorted(impact.load_impact_items(session, assessment.id), key=lambda r:(r.target_type, r.target_id))
    got = {(r.target_type, r.target_id): r for r in rows}
    expected = {target(e):e for e in case["expected"]}
    checks = []
    for key, e in expected.items():
        item = got.get(key)
        path = e.get("path_prefix") or []
        # The published G1..G4 contract defines valid as unchanged; the
        # engine can leave these items out. Do not synthesize a row for them.
        actual = item.classification if item else None
        ok = (actual == e["classification"] and item.causal_path[:len(path)] == path
              or actual is None and e["classification"] == "valid")
        checks.append({**e, "actual":actual, "passed":ok})
    forbidden = []
    for ref in case["forbidden"]:
        item = got.get(target(ref))
        forbidden.append({**ref,"actual":item.classification if item else None,
                          "passed":not item or item.classification != ref["classification"]})
    direct = []
    for key in case["direct_dependencies"]:
        edge = session.get(m.DependencyEdge, key)
        item = got.get((edge.target_type,edge.target_id)) if edge else None
        direct.append({"edge_id":key, "target_id":edge.target_id if edge else None,
                       "actual":item.classification if item else None,
                       "passed":bool(edge and edge.status == "active" and item
                                     and item.classification in ("recompute","review"))})
    actual = []
    for key, row in got.items():
        actual.append({"target_type":row.target_type, "target_id":row.target_id,
                       "target_revision":row.target_revision,"classification":row.classification,
                       "reason":row.reason,"causal_path":row.causal_path,
                       "specified":key in expected, "passed":bool(row.reason and row.causal_path and
                           row.causal_path[0].startswith(case["change"]["entity_id"] + "."))})
    return {"id":case["id"],"name":case["name"],"change":case["change"],"status":assessment.status,
            "expected_checks":checks,"forbidden_checks":forbidden,"dependency_checks":direct,"items":actual,
            "counts":dict(Counter(r["classification"] for r in actual)),
            "extra_targets":[r["target_id"] for r in actual if not r["specified"]],
            "passed":bool(rows and len(got)==len(rows) and assessment.status=="calculated"
                          and all(r["passed"] for r in checks+forbidden+direct+actual))}


def benchmark(client, spec):
    reply = client.post(f"/v1/benchmark-cases/{spec['id']}/run",json={})
    reply.raise_for_status()
    data = reply.json()
    metrics = []
    for name, ref in spec["reference_outputs"].items():
        r = data["deviations"][name]
        err = abs(r["actual"] - ref)/(abs(ref) if ref else 1.)
        limit = spec["tolerance"][name]
        metrics.append({"name":name, **r, "passed":r["reference"] == ref and limit == r["tolerance"]
                        and math.isfinite(err) and math.isclose(err, r["relative_deviation"]) and err <= limit})
    return {"id":spec["id"],"name":spec["name"],"model_kind":spec["model_kind"],
            "inputs":spec["inputs"],"deviations":metrics,
            "passed":bool(data["passed"] and metrics and all(m["passed"] for m in metrics))}


def run():
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"PLATFORM_V2_AUTH_REQUIRED":"0"}):
        root = Path(td)
        app = create_v2_app(f"sqlite:///{(root/'t13.db').as_posix()}",data_dir=root)
        try:
            with app.state.sessions() as session:
                fixture = seed.seed_golden_cases(session)
                changes = [compare(session, case, impact.calculate_impact(
                    session, case["change"]["id"], case["change"]["field_diff"])) for case in fixture["cases"]]
            with TestClient(app) as client:
                numeric = [benchmark(client, spec) for spec in fixture["benchmark_cases"]]
        finally:
            app.state.engine.dispose()
    complete = ({b["id"] for b in numeric} == {"BMK-TRANSMON-A","BMK-TRANSMON-B","BMK-RABI-001"}
                and {c["id"] for c in changes} == {"G1","G2","G3","G4"})
    return {"schema":"sq01-t13-v1","scope":"synthetic-fixture","review":"pending",
            "fixture_sha256":sha256(seed.DEFAULT_FIXTURE.read_bytes()).hexdigest(),
            "python":sys.version.split()[0],"packages":{p:version(p) for p in ("scqubits","qutip","numpy","scipy")},
            "benchmarks":numeric, "changes":changes,
            "passed":complete and all(c["passed"] for c in numeric+changes)}


def write(path, report):
    path.mkdir(parents=True,exist_ok=False)
    (path/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    with (path/"review.csv").open("w",newline="",encoding="utf-8-sig") as out:
        w = csv.writer(out)
        w.writerow(["案例","目标","类别","预期","计算结果","差异或路径","检查结果","人工复核意见"])
        for case in report["benchmarks"]:
            for d in case["deviations"]:
                w.writerow([case["id"],d["name"],"标量",d["reference"],d["actual"],d["relative_deviation"],
                            "符合" if d["passed"] else "不符",""])
        for case in report["changes"]:
            items={(r["target_type"],r["target_id"]):r for r in case["items"]}
            for check in case["expected_checks"]:
                key=check["target_type"],check["target_id"]
                r=items.pop(key,None)
                w.writerow([case["id"],key[1],key[0],check["classification"],check["actual"] or "未列入影响",
                            " → ".join(r["causal_path"]) if r else "","符合" if check["passed"] else "不符",""])
            for key,r in items.items():
                w.writerow([case["id"],key[1],key[0],"未指定",r["classification"],
                            " → ".join(r["causal_path"]),"待核对",""])
    with (path/"SHA256SUMS.txt").open("w",encoding="utf-8") as out:
        for name in ("report.json","review.csv"):
            out.write(f"{sha256((path/name).read_bytes()).hexdigest()}  {name}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    output = parser.parse_args().folder
    result = run()
    write(output,result)
    for case in result["benchmarks"]:
        print(case["id"],case["passed"],max(d["relative_deviation"] for d in case["deviations"]))
    for case in result["changes"]:
        print(case["id"],case["passed"],case["counts"],"not specified:",case["extra_targets"])
    print("Manual review pending",output)
    raise SystemExit(0 if result["passed"] else 1)
