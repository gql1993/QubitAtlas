"""Replace one SQUID junction in a disposable project; never alter a live configuration."""
from concurrent.futures import ThreadPoolExecutor
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2 import models as m
from app.v2.api import create_v2_app
from app.v2.seed import seed_golden_cases


CFG = "CFG-SQ01-DESIGN"
OBJ = "/v1/objects/OBJ-JJA"
RETIRE = OBJ + "/retire"
BASE = {"project_id": "PRJ-SQ01", "configuration_id": CFG, "parent_id": "OBJ-SQUID",
        "kind": "元件", "name": "JJ-C", "id": "OBJ-JJC"}
BOM = {"configuration_id": CFG, "parent_object_id": "OBJ-SQUID", "child_object_id": "OBJ-JJA",
       "quantity": 1, "unit": "件", "serial_number": "JJ-A-123"}


def post(client, url, data, expected=201):
    response = client.post(url, json=data)
    assert response.status_code == expected, response.text
    return response.json()


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.delenv("PLATFORM_V2_AUTH_REQUIRED", raising=False)
    app = create_v2_app("sqlite:///" + (tmp_path / "bom.db").as_posix(), data_dir=tmp_path)
    with app.state.sessions() as session:
        seed_golden_cases(session)
    with TestClient(app) as c:
        for child in ("OBJ-JJA", "OBJ-JJB"):
            post(c, "/v1/bom-items", {**BOM, "child_object_id": child, "serial_number": child + "-123"})
        item = post(c, "/v1/objects", BASE)
        rid = item["revision"]["id"]
        post(c, f"/v1/object-revisions/{rid}/review", {"decision": "accept"})
        yield c, {"configuration_id": CFG, "expected_revision_id": "OREV-OBJ-JJA",
                  "replacement_id": "OBJ-JJC", "replacement_revision_id": rid,
                  "new_name": "SQ-01 设计态 B", "reason": "更换结元件，重新评估调谐曲线"}
    app.state.engine.dispose()


def bom(c, config=CFG):
    return c.get("/v1/bom-items", params={"configuration_id": config}).json()["items"]


def history(c, config=CFG):
    return c.get(f"/v1/configurations/{config}/replacement").json()["items"]


def test_frozen_genealogy_and_deprecated_member_blocked(sample):
    c, body = sample
    old = bom(c)
    impact = c.get(OBJ + "/retirement-impact").json()["affected"]
    models = impact["models"]
    assert models[0]["contract_id"] == "MC-JJA-IC"
    assert any(x["contract_id"] == "MC-QC-BUDGET" and x["depth"] == 5 for x in models)
    assert not history(c)
    result = post(c, RETIRE, body)
    new_config = result["after"]["configuration_id"]
    assert result["affected"] == impact
    assert history(c) == history(c, new_config) == [result]
    assert result["before"]["object_revisions"]["OBJ-JJA"] == body["expected_revision_id"]
    assert "OBJ-JJA" not in result["after"]["object_revisions"]
    assert result["after"]["object_revisions"]["OBJ-JJC"] == body["replacement_revision_id"]
    assert len(result["changes"]) == 1 and result["changes"][0]["old_serial_number"] == "OBJ-JJA-123"
    assert bom(c) == old
    assert {r["child_object_id"]: r["serial_number"] for r in bom(c, new_config)} == {
        "OBJ-JJB": "OBJ-JJB-123", "OBJ-JJC": None}
    assert c.get(OBJ + "/retirement-impact").json()["lifecycle_status"] == "deprecated"
    post(c, RETIRE, {**body, "new_name": "C"}, 409)
    post(c, "/v1/bom-items", {**BOM, "child_object_id": "OBJ-JJC"}, 409)
    post(c, "/v1/bom-items", {**BOM, "configuration_id": new_config}, 409)
    post(c, "/v1/bom-items", {**BOM, "configuration_id": "CFG-SQ01-TEST"}, 409)
    post(c, OBJ + "/revisions", {"summary": "不能通过新修订恢复已废止对象"}, 409)
    post(c, "/v1/objects", {**BASE, "id": "OBJ-JJD"}, 409)
    contracts = c.get("/v1/model-contracts").json()["items"]
    assert {"MC-JJA-IC", "MC-QC-BUDGET"} <= {v["id"] for v in contracts if v["requires_review"]}
    with c.app.state.sessions() as s:
        assert s.get(m.Configuration, CFG).status == "frozen"
        assert s.get(m.Configuration, new_config).status == "active"
        for snapshot in (result["before"], result["after"]):
            bid = snapshot["baseline_id"]
            assert s.get(m.InputBaseline, bid).status == "frozen"
            assert dict(s.execute(select(m.BaselineItem.entity_id, m.BaselineItem.revision_id)
                .where(m.BaselineItem.baseline_id == bid)).all()) == snapshot["object_revisions"]
        assert s.get(m.ObjectRevision, "OREV-OBJ-JJA").status == "current"
        assert s.scalar(select(m.AuditEvent).where(m.AuditEvent.action == "deprecate_object"))


def test_conflicts_do_not_freeze_or_partially_replace(sample):
    c, body = sample
    snapshot = bom(c)
    for override, code in [
        ({"reason": "  "}, 422), ({"replacement_id": "OBJ-JJA"}, 422),
        ({"new_name": "SQ-01 设计态"}, 409), ({"replacement_id": "OBJ-JJB"}, 409),
        ({"expected_revision_id": "outdated"}, 409), ({"replacement_revision_id": "outdated"}, 409),
        ({"replacement_id": "OBJ-CHIP"}, 422),
    ]:
        post(c, RETIRE, {**body, **override}, code)
    assert bom(c) == snapshot and not history(c)
    with c.app.state.sessions() as s:
        assert s.get(m.Configuration, CFG).status == "active"
        assert s.get(m.Object, "OBJ-JJA").lifecycle_status == "active"
    post(c, "/v1/bom-items", {**BOM, "configuration_id": "CFG-SQ01-TEST"})
    post(c, RETIRE, body, 409)
    assert not history(c) and bom(c) == snapshot


def test_reviewer_role_and_revision_guard(sample, monkeypatch):
    c, body = sample
    monkeypatch.setenv("PLATFORM_V2_AUTH_REQUIRED", "1")
    monkeypatch.setenv("PLATFORM_V2_TOKENS", json.dumps({
        "a": {"principal_id": "designer", "roles": ["chip_designer"]},
        "b": {"principal_id": "missing-account", "roles": ["reviewer"]},
    }))
    post(c, RETIRE, body, 401)
    for token in "ab":
        assert c.post(RETIRE, json=body, headers={"Authorization": "Bearer " + token}).status_code == 403
    monkeypatch.delenv("PLATFORM_V2_AUTH_REQUIRED")
    post(c, OBJ + "/revisions", {"summary": "存在待评审修订"})
    post(c, RETIRE, body, 409)
    assert not history(c)


def test_only_one_successor_if_reviewers_race(sample):
    c, body = sample
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda label: c.post(RETIRE, json={**body, "new_name": label}).status_code, ["B", "C"]))
    assert sorted(statuses) == [201, 409]
    assert len(history(c)) == 1
