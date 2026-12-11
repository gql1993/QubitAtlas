"""Golden-case regression tests for the V0.2 change-impact engine."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.v2.impact import calculate_impact, load_impact_items
from app.v2.models import Base, ChangeRequest, DependencyEdge, ImpactItem
from app.v2.seed import seed_golden_cases


@pytest.fixture()
def seeded(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'golden.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    session = factory()
    data = seed_golden_cases(session)
    try:
        yield session, data
    finally:
        session.close()
        engine.dispose()


def _items_by_target(session, assessment):
    return {
        (item.target_type, item.target_id): item
        for item in load_impact_items(session, assessment.id)
    }


@pytest.mark.parametrize("case_id", ["G1", "G2", "G3", "G4"])
def test_golden_case_expected_impacts(seeded, case_id):
    session, data = seeded
    case = next(item for item in data["cases"] if item["id"] == case_id)
    change = session.get(ChangeRequest, case["change"]["id"])
    assert change is not None, f"change not seeded: {case['change']['id']}"

    assessment = calculate_impact(
        session, change.id, case["change"]["field_diff"]
    )
    items = _items_by_target(session, assessment)
    assert assessment.status == "calculated"
    assert items, f"{case_id}: impact list is empty"

    for expected in case["expected"]:
        key = (expected["target_type"], expected["target_id"])
        if expected["classification"] == "valid":
            assert key not in items or items[key].classification == "valid", (
                f"{case_id}: {key} should be valid, got "
                f"{items[key].classification if key in items else 'missing'}"
            )
            continue

        assert key in items, f"{case_id}: missing impact item {key}"
        item = items[key]
        assert item.classification == expected["classification"], (
            f"{case_id}: {key} expected {expected['classification']}, "
            f"got {item.classification}"
        )
        prefix = expected["path_prefix"]
        assert item.causal_path[: len(prefix)] == prefix, (
            f"{case_id}: {key} path {item.causal_path} does not start with {prefix}"
        )

    for forbidden in case["forbidden"]:
        key = (forbidden["target_type"], forbidden["target_id"])
        assert key not in items or items[key].classification != forbidden["classification"], (
            f"{case_id}: {key} must not be {forbidden['classification']}"
        )

    for edge_id in case["direct_dependencies"]:
        edge = session.get(DependencyEdge, edge_id)
        assert edge is not None, f"{case_id}: missing dependency edge {edge_id}"
        key = (edge.target_type, edge.target_id)
        assert key in items, f"{case_id}: direct dependency target {key} was not reported"
        assert items[key].classification in {"recompute", "review"}, (
            f"{case_id}: direct dependency target {key} is "
            f"{items[key].classification}, expected an impacted classification"
        )


def test_every_impact_item_has_reason_and_path(seeded):
    session, data = seeded
    case = next(item for item in data["cases"] if item["id"] == "G1")
    change = session.get(ChangeRequest, case["change"]["id"])
    assessment = calculate_impact(session, change.id, case["change"]["field_diff"])

    items = session.scalars(
        select(ImpactItem).where(ImpactItem.assessment_id == assessment.id)
    ).all()
    assert items
    for item in items:
        assert item.reason
        assert item.causal_path
        assert item.causal_path[0].startswith(change.entity_id)
