"""Read-only integration checks. Each test owns its database and artifact store."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.storage import ArtifactStore
from app.v2 import auth, db, device_parameters, impact, models as m, object_dossier, seed


P = "PRJ-SQ01"
Q1 = "OBJ-Q1"
URL = "/v1/objects/{}/dossier"


@pytest.fixture()
def site(tmp_path, monkeypatch):
    monkeypatch.delenv("PLATFORM_V2_AUTH_REQUIRED", raising=False)
    app = FastAPI()
    app.include_router(object_dossier.router)
    engine = db.create_engine_for_url("sqlite:///" + (tmp_path / "isolated.db").as_posix())
    try:
        db.create_schema(engine)
        app.state.sessions = db.make_session_factory(engine)
        app.state.storage = ArtifactStore(tmp_path)
        with app.state.sessions() as session:
            seed.seed_golden_cases(session)
        with TestClient(app) as client:
            yield client, app.state.sessions, app.state.storage, engine
    finally:
        engine.dispose()


def read(client, oid=Q1):
    res = client.get(URL.format(oid), params={"project_id": P})
    assert res.status_code == 200
    assert res.headers["Cache-Control"] == "no-store"
    return res.json()


def artifact(session, store, data, name):
    raw = store.save_bytes(data, name)
    session.add(m.Artifact(sha256=raw.sha256, byte_size=len(data), media_type=raw.media_type))
    return raw.sha256


def test_read_only_every_object_and_guard(site, monkeypatch):
    client, sessions, _, engine = site
    with sessions() as session:
        ids = list(session.scalars(select(m.Object.id)))
    @event.listens_for(engine, "before_cursor_execute")
    def only_metadata(conn, cursor, statement, *args):
        assert statement.lstrip().startswith("SELECT")
        for item in ("simulation_runs.result", "run_input_snapshots.items", "design_delivery_revisions.layer_table"):
            assert item not in statement
    for key in ids:
        got = read(client, key)
        assert got["object_id"] == key and got["project_id"] == P
        for section in ("drawings", "deliveries", "geometry", "parameters", "simulations",
                        "samples", "measurements", "requirements", "changes", "impacts"):
            assert all({"id", "title", "detail", "status", "evidence_kind"} <= set(row)
                       for row in got[section])
    assert client.get(URL.format("absent")).status_code == 404
    assert client.get(URL.format(Q1), params={"project_id": "elsewhere"}).status_code == 404
    assert client.get(URL.format(Q1)).json() == read(client)
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    assert client.get(URL.format(Q1)).status_code == 401


def test_seeded_data_does_not_establish_conformance(site):
    client, sessions, _, _ = site
    data = read(client)
    assert {x["id"] for x in data["measurements"]} == {"MEA-RABI-001", "MEA-SQ01-001"}
    assert all(x["evidence_kind"] == "placeholder" for section in (
        "measurements", "samples", "simulations", "requirements") for x in data[section])
    assert data["samples"][0]["object_id"] == "OBJ-CHIP"
    assert not data["requirements"][0]["evidence"]
    assert not read(client, "OBJ-R1")["samples"]
    chip = read(client, "OBJ-CHIP")
    assert chip["drawings"][0]["evidence_kind"] == "placeholder"
    assert chip["deliveries"][0]["evidence_kind"] == "placeholder"
    assert not chip["geometry"] and not chip["measurements"]
    with sessions() as session:
        impact.calculate_impact(session, "CHG-IC-001", {"Ic": {"old": 1.25e-5, "new": 1.18e-5}})
        session.commit()
    q1 = read(client)
    assert "CHG-IC-001" in {row["id"] for row in q1["changes"]}
    targets = {i["target_id"] for row in q1["impacts"] for i in row["items"]}
    assert "MC-Q1-F01" in targets and "MC-JJA-IC" not in targets
    assert not read(client, "OBJ-R1")["impacts"]


def test_project_permissions_follow_stored_object_and_signed_actor(site, monkeypatch):
    client, sessions, _, _ = site
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKEN_SECRET", "temporary-test-secret")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", "{}")
    with sessions() as session:
        session.add(m.Project(id="OTHER", code="other", name="隔离项目"))
        session.add(m.Configuration(id="C2", project_id="OTHER", name="其他配置", state="design"))
        session.add(m.Object(id="O2", project_id="OTHER", name="其他对象", configuration_id="C2",
                             level=0, kind="整机"))
        session.add(m.RoleAssignment(id="grant", principal_id="USR-REVIEWER",
                                     role_id="reviewer", project_id=P, granted_by=seed.SYSTEM_USER))
        session.commit()
    client.headers["Authorization"] = "Bearer " + auth.issue_token("USR-REVIEWER", ["reviewer"])
    assert read(client)["project_id"] == P
    other = URL.format("O2")
    assert client.get(other).status_code == 403
    assert client.get(other, params={"project_id": "OTHER"}).status_code == 403
    assert client.get(other, params={"project_id": P}).status_code == 404
    client.headers["Authorization"] = "Bearer " + auth.issue_token("USR-REVIEWER", ["admin"])
    assert client.get(URL.format(Q1)).status_code == 403
    client.headers["Authorization"] = "Bearer " + auth.issue_token("USR-REVIEWER", ["reviewer"])
    with sessions() as session:
        session.get(m.RoleAssignment, "grant").revoked_at = m.utcnow()
        session.commit()
    assert client.get(URL.format(Q1)).status_code == 403
    with sessions() as session:
        session.add(m.RoleAssignment(id="global", principal_id="USR-REVIEWER", scope="global",
                                     role_id="reviewer", granted_by=seed.SYSTEM_USER))
        session.commit()
    assert client.get(other).json()["project_id"] == "OTHER"
    with sessions() as session:
        session.get(m.Principal, "USR-REVIEWER").status = "disabled"
        session.commit()
    assert client.get(other).status_code == 403
    assert client.get(URL.format(Q1)).status_code == 403


def test_development_and_static_identity_respect_account_and_role(site, monkeypatch):
    client, sessions, _, _ = site
    assert read(client)["object_id"] == Q1
    with sessions() as session:
        session.get(m.Principal, seed.SYSTEM_USER).status = "disabled"
        session.commit()
    assert client.get(URL.format(Q1)).status_code == 403
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "reader": {"principal_id": "external-reviewer", "roles": ["reviewer"]},
        "invalid": {"principal_id": "USR-ARCH", "roles": ["unrecognized"]},
    }))
    assert client.get(URL.format(Q1)).status_code == 401
    client.headers["Authorization"] = "Bearer invalid"
    assert client.get(URL.format(Q1)).status_code == 403
    client.headers["Authorization"] = "Bearer reader"
    assert read(client)["object_id"] == Q1
    with sessions() as session:
        assert session.get(m.Principal, "external-reviewer") is None


def test_only_object_parameters_and_current_requirements(site):
    client, sessions, store, _ = site
    with sessions() as session:
        for key, unit, value in (("ic1_na", "nA", "20"), ("capacitance_ff", "pF", "0.082")):
            device_parameters.add_value(session, store, P, key, value, unit, "assumption",
                                        "design target", seed.SYSTEM_USER)
        session.add(m.RequirementAllocation(id="alloc", requirement_revision_id="RREV-SQ01-F01-0001",
                                            object_id="OBJ-JJA", allocation_type="verification"))
        session.add(m.ParameterDictionary(id="elsewhere", project_id="other",
                    symbol="secret", canonical_name="private", dimension="current", canonical_unit="A"))
        session.add(m.ParameterValue(id="bad", parameter_id="elsewhere",
                                     entity_type="object", entity_id=Q1, original_value="private"))
        session.commit()
    q1 = read(client)
    assert len(q1["parameters"]) == 1
    v = q1["parameters"][0]
    assert v["source_state"] == "assumption" and not v["stale"]
    assert (v["device_key"], v["value"], v["unit"], v["evidence_kind"]) == (
        "capacitance_ff", 82, "fF", "assumption")
    jj = read(client, "OBJ-JJA")
    assert jj["parameters"][0]["device_key"] == "ic1_na"
    assert jj["requirements"][0]["allocations"] == ["verification"]
    with sessions() as session:
        session.get(m.RequirementAllocation, "alloc").status = "retired"
        session.commit()
    assert not read(client, "OBJ-JJA")["requirements"]


def test_measurement_provenance_and_foreign_references(site, monkeypatch):
    client, sessions, store, _ = site
    with sessions() as session:
        sample = m.Sample(id="wrong", project_id=P, object_id="OBJ-PACKAGE", serial_number="private")
        session.add(sample)
        session.get(m.MeasurementRun, "MEA-RABI-001").sample_id = sample.id
        run = session.get(m.MeasurementRun, "MEA-SQ01-001")
        run.raw_artifact_sha = artifact(session, store, b"# synthetic=true\nx,y\n1,2\n", "lab.csv")
        session.add(m.FitResult(id="fit", measurement_id=run.id, model_kind="peak", status="verified",
                                created_by=seed.SYSTEM_USER))
        for i, (kind, ref, rev) in enumerate((
                ("fit_result", "fit", "RREV-SQ01-F01-0001"),
                ("measurement_run", "MEA-SQ01-001", "stale"),
                ("measurement_run", "MEA-JJA-001", None),
                ("measurement_run", "MEA-RABI-001", None))):
            session.add(m.ProvenanceEdge(id=f"edge{i}", output_type="requirement", output_revision=rev,
                        output_id="REQ-SQ01-F01", input_type=kind, input_id=ref, relation="evidence_for"))
        session.add(m.ProvenanceEdge(id="basis", output_type="simulation_run", output_id="SIM-Q1-001",
                    input_type="requirement", input_id="REQ-SQ01-F01", relation="evidence_for"))
        session.commit()
    q1 = read(client)
    assert len(q1["measurements"]) == 1 and q1["measurements"][0]["evidence_kind"] == "demo"
    req = q1["requirements"][0]
    assert [item["id"] for item in req["evidence"]] == ["fit"]
    assert req["evidence"][0]["evidence_kind"] == "demo" and "passed" not in req
    assert "private" not in json.dumps(q1)
    with sessions() as session:
        run = session.get(m.MeasurementRun, "MEA-SQ01-001")
        run.raw_artifact_sha = artifact(session, store, b"a" * 65537, "large.csv")
        sha = run.raw_artifact_sha
        session.commit()
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("unexpected large file read"))
    assert read(client)["measurements"][0]["evidence_kind"] == "unknown"
    store.path_for(sha).unlink()
    assert read(client)["measurements"][0]["evidence_kind"] == "missing"


def test_assembly_gds_does_not_become_device_delivery(site, monkeypatch):
    client, sessions, store, _ = site
    with sessions() as session:
        sha = artifact(session, store, b"fake", "assembly.gds")
        session.add(m.DesignDelivery(id="delivery", project_id=P, object_id="OBJ-CHIP",
                    name="assembly CAD", candidate_revision_id="rev"))
        session.add(m.DesignDeliveryRevision(id="rev", delivery_id="delivery", external_revision="B",
                    revision_no=1, topcell="TOP", units="um", created_by=seed.SYSTEM_USER))
        session.add(m.DeliveryFile(id="file", filename="assembly.gds", artifact_sha=sha,
                    role="gds", delivery_revision_id="rev", byte_size=4, media_type="application/octet-stream"))
        session.add(m.DeliveryFile(id="wiring", filename="connections.dwg",
                    artifact_sha=artifact(session, store, b"wire", "connections.dwg"),
                    role="dwg", delivery_revision_id="rev", byte_size=4, media_type="application/octet-stream"))
        session.add(m.DependencyEdge(id="link", project_id=P, source_type="design_delivery",
                    source_id="delivery", source_revision="rev", target_type="object", target_id=Q1,
                    target_revision=session.get(m.Object, Q1).current_revision_id,
                    edge_type="simulation_dependency", field_scope="layout_region", created_by=seed.SYSTEM_USER,
                    condition={"file_id":"file", "sha256":sha, "cell":"Q", "layer":0, "datatype":0, "topcell":"TOP"}))
        session.commit()
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("unexpected CAD read"))
    data = read(client)
    assert not data["deliveries"] and len(data["geometry"]) == 1
    link = data["geometry"][0]
    assert link["cell"] == "Q" and link["layer"] == 0 and not link["stale"]
    chip = read(client, "OBJ-CHIP")
    assert [r["role"] for r in chip["geometry"]] == ["gds"]
    assert any(f["id"] == "wiring" for d in chip["deliveries"] for f in d["files"])
    assert not read(client, "OBJ-R1")["geometry"]
    with sessions() as session:
        session.get(m.DesignDelivery, "delivery").candidate_revision_id = None
        session.commit()
    assert read(client)["geometry"][0]["stale"]


def test_parameter_source_scope_and_stale_records(site):
    client, sessions, store, _ = site
    with sessions() as session:
        rev = session.get(m.DrawingRevision, "REV-SQ01-D-001-A")
        rev.artifact_sha = artifact(session, store, b"metadata only", "upload.dwg")
        rev.filename = "upload.dwg"
        rec = device_parameters.add_value(session, store, P, "capacitance_ff", "81", "fF", "drawing",
                                          "表一", seed.SYSTEM_USER, source_id=rev.id)
        session.commit()
    item = read(client)["parameters"][0]
    assert item["source_id"] == rev.id and item["parameter_id"] == rec["parameter_id"]
    assert item["source_state"] == "review" and not item["stale"]
    with sessions() as session:
        session.get(m.Drawing, rev.drawing_id).status = "withdrawn"
        session.commit()
    item = read(client)["parameters"][0]
    assert item["source_state"] == "stale" and item["stale"]
    with sessions() as session:
        session.get(m.Drawing, rev.drawing_id).project_id = "unrelated"
        session.commit()
    item = read(client)["parameters"][0]
    assert item["source_state"] == "missing" and item["source_id"] is None
    assert not read(client, "OBJ-CHIP")["drawings"]


def test_field_parameter_and_output_metadata(site):
    client, sessions, store, _ = site
    with sessions() as session:
        raw = artifact(session, store, b"test report", "report.json")
        run = m.SimulationRun(id="FLD-123", project_id=P, object_id=Q1, solver="test",
                              solver_version="1", kind="sq01_field_v1", input_sha256="1"*64,
                              status="completed")
        session.add(run)
        session.add(m.RunOutput(id="out", run_id=run.id, name="report", output_type="artifact", artifact_sha=raw))
        session.add(m.RunOutput(id="value", run_id=run.id, name="C", output_type="scalar", value=80, unit="fF"))
        session.add(m.RunInputSnapshot(id="snap", run_id=run.id, sha256=run.input_sha256))
        session.add(m.ParameterDictionary(id="C", project_id=P, symbol="C", canonical_name="cap",
                                         canonical_unit="fF", dimension="capacitance"))
        session.add(m.ParameterValue(id="v", parameter_id="C", entity_type="object", entity_id=Q1,
                    canonical_value=80, canonical_unit="fF",
                    condition={"source_kind": "field", "source_id": run.id, "sha256": raw}))
        session.add(m.DependencyEdge(id="CAP-FLD-123", project_id=P, source_type="simulation_run",
                    source_id=run.id, target_type="parameter_value", target_id="v",
                    edge_type="simulation_dependency", field_scope="*", created_by=seed.SYSTEM_USER))
        session.commit()
    data = read(client)
    record = next(x for x in data["simulations"] if x["id"] == run.id)
    assert record["has_snapshot"] and record["outputs"] == [{"name":"C", "value":80, "unit":"fF"}]
    assert data["parameters"][0]["evidence_kind"] == "calculation"
    assert data["parameters"][0]["source_state"] == "review"
    with sessions() as session:
        session.get(m.DependencyEdge, "CAP-FLD-123").status = "retired"
        session.commit()
    assert read(client)["parameters"][0]["source_state"] == "stale"
