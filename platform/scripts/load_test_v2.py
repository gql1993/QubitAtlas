"""Local load smoke test for the V0.2 metadata queries.

This script seeds a temporary SQLite database with 500 objects, 2,000
dependency edges and 200 drawings, then measures object/drawing/trace query
latency with 10 concurrent readers. It is a development indicator, not a
substitute for the intranet PostgreSQL acceptance test.

Run from ``platform/``:

    python scripts/load_test_v2.py
    python scripts/load_test_v2.py --large  # 10k objects, 50k edges and 2k drawings, pages of 100
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.api import create_v2_app
from app.v2.models import (
    Artifact,
    Base,
    Configuration,
    DependencyEdge,
    Drawing,
    DrawingRevision,
    Object,
    ObjectRevision,
    Principal,
    Project,
)


PROJECT_ID = "PRJ-PERF"
CONFIG_ID = "CFG-PERF-DESIGN"
SYSTEM = "USR-SYSTEM"
ARTIFACT_SHA = "a" * 64


def seed_database(url: str, *, large=False) -> list[str]:
    engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    object_ids: list[str] = []
    rng = random.Random(20261211)

    with sessions() as session:
        session.add(Project(id=PROJECT_ID, code="PERF", name="Load test", status="active"))
        session.add(
            Configuration(
                id=CONFIG_ID,
                project_id=PROJECT_ID,
                name="Load test design",
                state="design",
            )
        )
        session.add(
            Principal(
                id=SYSTEM,
                username="system",
                display_name="Load test",
                source="local",
            )
        )
        session.add(
            Artifact(
                sha256=ARTIFACT_SHA,
                byte_size=1,
                media_type="application/octet-stream",
            )
        )

        parents = {0: [None]}
        for level in range(6):
            count = ((1, 19, 80, 500, 2000, 7400) if large else (1, 5, 20, 100, 150, 224))[level]
            current_parents = parents.get(level, [None])
            next_parents: list[str] = []
            for index in range(count):
                object_id = f"OBJ-L{level}-{index:04d}"
                if index % 1000 == 0:
                    session.flush()
                object_ids.append(object_id)
                next_parents.append(object_id)
                parent_id = (
                    None if level == 0 else current_parents[index % len(current_parents)]
                )
                session.add(
                    Object(
                        id=object_id,
                        project_id=PROJECT_ID,
                        parent_id=parent_id,
                        level=level,
                        kind={0: "整机", 1: "分系统", 2: "模块", 3: "器件", 4: "组件", 5: "元件"}[level],
                        name=f"Object {level}-{index}",
                        configuration_id=CONFIG_ID,
                        lifecycle_status="active",
                        current_revision_id=f"OREV-{object_id}",
                    )
                )
                session.add(
                    ObjectRevision(
                        id=f"OREV-{object_id}",
                        object_id=object_id,
                        revision_no=1,
                        name=f"Object {level}-{index}",
                        status="current",
                        created_by=SYSTEM,
                    )
                )
            parents[level + 1] = next_parents
        session.flush()
        for index in range(2000 if large else 200):
            drawing_id = f"DWG-PERF-{index:04d}"
            revision_id = f"REV-PERF-{index:04d}"
            session.add(
                Drawing(
                    id=drawing_id,
                    project_id=PROJECT_ID,
                    number=f"PERF-{index:04d}",
                    title=f"Load drawing {index}",
                    kind="test_timing",
                    object_id=object_ids[index % len(object_ids)],
                    tool_route="test",
                    status="published",
                    current_revision_id=revision_id,
                )
            )
            session.add(
                DrawingRevision(
                    id=revision_id,
                    drawing_id=drawing_id,
                    revision_no=1,
                    source_revision="A",
                    artifact_sha=ARTIFACT_SHA,
                    filename=f"drawing_{index}.dxf",
                    status="verified",
                    created_by=SYSTEM,
                )
            )

        for index in range(50000 if large else 2000):
            if index % 1000 == 0:
                session.flush()
            source = rng.choice(object_ids)
            target = rng.choice(object_ids)
            if source == target:
                target = object_ids[(object_ids.index(target) + 1) % len(object_ids)]
            session.add(
                DependencyEdge(
                    id=f"DEP-PERF-{index:05d}",
                    project_id=PROJECT_ID,
                    source_type="object",
                    source_id=source,
                    source_revision=f"OREV-{source}",
                    target_type="object",
                    target_id=target,
                    target_revision=f"OREV-{target}",
                    edge_type="model_delivery",
                    field_scope="Ic",
                    status="active",
                    created_by=SYSTEM,
                )
            )
        session.commit()
    engine.dispose()
    return object_ids


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[index]


def measure(client: TestClient, object_ids: list[str]) -> dict:
    large = len(object_ids) == 10000

    def page(index, drawings=False):
        params = {"project_id": PROJECT_ID}
        if not drawings:
            params["level"] = 5
        if large:
            params.update(limit=100, offset=100*(index%(20 if drawings else 74)))
        response = client.get("/v1/drawings" if drawings else "/v1/objects", params=params)
        if large and response.is_success and len(response.json()["items"]) != 100:
            raise RuntimeError("Page size mismatch")
        return response
    def timed(call):
        start = time.perf_counter()
        response = call()
        elapsed = (time.perf_counter() - start) * 1000.0
        if response.status_code != 200:
            raise RuntimeError(f"{response.status_code}: {response.text[:200]}")
        return elapsed

    object_latencies = [
        timed(lambda: page(i)) for i in range(60)
    ]
    drawing_latencies = [
        timed(lambda: page(i, True)) for i in range(60)
    ]
    trace_latencies = [
        timed(
            lambda: client.get(
                f"/v1/objects/{object_ids[len(object_ids) - 1 - (i % 20)]}/trace"
            )
        )
        for i in range(30)
    ]

    def reader(index: int) -> list[float]:
        results = []
        for i in range(20):
            results.append(timed(lambda: page(index*20+i)))
            results.append(timed(lambda: page(index+i, True)))
        return results

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=10) as pool:
        concurrent = [value for batch in pool.map(reader, range(10)) for value in batch]
    elapsed = time.perf_counter() - start

    return {
        "objects_ms": {
            "p50": statistics.median(object_latencies),
            "p95": p95(object_latencies),
        },
        "drawings_ms": {
            "p50": statistics.median(drawing_latencies),
            "p95": p95(drawing_latencies),
        },
        "trace_ms": {
            "p50": statistics.median(trace_latencies),
            "p95": p95(trace_latencies),
        },
        "concurrent_10x40_ms": {
            "p50": statistics.median(concurrent),
            "p95": p95(concurrent),
            "wall_seconds": elapsed,
        },
        "dataset": ({"objects": 10000, "dependency_edges": 50000, "drawings": 2000}
                    if large else {"objects": 500, "dependency_edges": 2000, "drawings": 200}),
        "page_size": 100 if large else None,
        "environment": "Temporary SQLite, local FastAPI TestClient, synthetic metadata",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        db_path = Path(directory) / "load.db"
        url = f"sqlite:///{db_path.as_posix()}"
        object_ids = seed_database(url, large=args.large)
        app = create_v2_app(database_url=url, auto_create=False, data_dir=directory)
        client = TestClient(app)
        result = measure(client, object_ids)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        app.state.engine.dispose()


if __name__ == "__main__":
    main()
