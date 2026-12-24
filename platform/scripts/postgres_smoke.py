"""Functional smoke test against a migrated PostgreSQL database.

Run after ``scripts/postgres_rehearsal.py`` (which creates the schema):

    $env:PLATFORM_POSTGRES_URL = "postgresql+psycopg://postgres@127.0.0.1:55432/postgres"
    python scripts/postgres_smoke.py

The script seeds the golden cases once, then exercises representative read and
write paths so dialect-specific issues (JSONB, foreign keys, joins) fail here
rather than in production.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.v2.api import create_v2_app  # noqa: E402
from app.v2.db import create_engine_for_url, make_session_factory  # noqa: E402
from app.v2.models import Object  # noqa: E402
from app.v2.seed import seed_golden_cases  # noqa: E402

URL_ENV = "PLATFORM_POSTGRES_URL"


def main() -> int:
    url = os.getenv(URL_ENV, "").strip()
    if not url.startswith(("postgresql://", "postgresql+")):
        print(f"{URL_ENV} must point at PostgreSQL", file=sys.stderr)
        return 2

    engine = create_engine_for_url(url)
    sessions = make_session_factory(engine)
    with sessions() as session:
        seeded = session.get(Object, "OBJ-QC") is None
        if seeded:
            seed_golden_cases(session)
    engine.dispose()

    app = create_v2_app(
        database_url=url,
        auto_create=False,
        data_dir=Path(os.getenv("PLATFORM_V2_DATA_DIR", "data")),
    )
    client = TestClient(app)

    health = client.get("/v1/health")
    assert health.status_code == 200, health.text
    objects = client.get(
        "/v1/objects", params={"project_id": "PRJ-SQ01"}
    )
    assert objects.status_code == 200, objects.text
    object_items = objects.json()["items"]
    assert len(object_items) == 15, len(object_items)

    interfaces = client.get(
        "/v1/interfaces", params={"project_id": "PRJ-SQ01"}
    )
    assert interfaces.status_code == 200, interfaces.text
    interface_body = interfaces.json()
    assert len(interface_body["ports"]) == 12
    assert len(interface_body["connections"]) == 6

    chains = client.get(
        "/v1/delivery-chains", params={"project_id": "PRJ-SQ01"}
    )
    assert chains.status_code == 200, chains.text
    assert chains.json()["chains"]

    impact = client.post(
        "/v1/change-requests/CHG-REQ-001/impact",
        json={
            "field_diff": {
                "target_min": {"old": 4.0, "new": 4.5, "unit": "GHz"},
                "target_max": {"old": 6.0, "new": 6.5, "unit": "GHz"},
            }
        },
    )
    assert impact.status_code == 201, impact.text
    impact_items = impact.json()["items"]
    assert impact_items
    assert any(
        item["target_id"] == "MC-CHIP-IND"
        and item["classification"] == "review"
        for item in impact_items
    )

    simulation = client.post(
        "/v1/simulation-runs",
        json={
            "project_id": "PRJ-SQ01",
            "object_id": "OBJ-Q1",
            "kind": "transmon",
            "parameters": {
                "EJ_GHz": 15.0,
                "EC_GHz": 0.25,
                "ncut": 30,
                "levels": 4,
            },
        },
    )
    assert simulation.status_code == 201, simulation.text
    assert simulation.json()["result"]["f01_GHz"] > 0

    coverage = client.get("/v1/provenance/coverage")
    assert coverage.status_code == 200, coverage.text
    evidence = coverage.json()
    # A fresh database contains only placeholder drawings. The simulation
    # above has its own evidence and cannot count as a drawing publication.
    if seeded or not evidence["total"]:
        assert evidence["status"] == "no_publications"
        assert evidence["total"] == 0 and evidence["coverage"] is None
    else:
        assert evidence["coverage"] == 1.0
    assert evidence["simulation_runs"]["total"] >= 1
    assert evidence["simulation_runs"]["issues"] == []
    dossier = client.get("/v1/objects/OBJ-Q1/dossier", params={"project_id": "PRJ-SQ01"})
    assert dossier.status_code == 200, dossier.text
    assert any(r["id"] == simulation.json()["id"] and r["has_snapshot"]
               for r in dossier.json()["simulations"])

    print(
        json.dumps(
            {
                "ok": True,
                "seeded": seeded,
                "objects": len(object_items),
                "ports": len(interface_body["ports"]),
                "connections": len(interface_body["connections"]),
                "chains": len(chains.json()["chains"]),
                "impact_items": len(impact_items),
                "simulation_f01_GHz": simulation.json()["result"]["f01_GHz"],
                "coverage": coverage.json()["coverage"],
                "simulation_count": evidence["simulation_runs"]["total"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
