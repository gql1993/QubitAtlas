"""Rule-based change-impact calculation for the V0.2 target schema.

The engine walks directed ``dependency_edges`` from a change request. Each edge
declares the target fields it affects. A target is classified as
``recompute``, ``review`` or ``valid``; every impacted target keeps the causal
path that led to it.

The implementation is intentionally small and testable. It is the reference
behaviour for the four golden cases in ``design/04-golden-cases.md``.
"""

from __future__ import annotations

from collections import deque
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m


REVIEWABLE_CHANGE_TYPES = {"design_delivery", "requirement", "drawing", "test_timing"}
TRAVERSABLE_TARGET_TYPES = {"model_contract", "test_recipe", "requirement", "design_delivery"}
RECOMPUTE_RUN_SCOPES = {"EJ_eff", "f01", "pulse_sequence", "geometry"}
REVIEW_CONTRACT_OUTPUTS = {"indicators", "capability", "budget"}


def _scope_tokens(scope: str) -> list[str]:
    return [token.strip() for token in scope.split(",") if token.strip()]


def _field_matches(
    change_type: str,
    fields: set[str],
    scope: list[str],
    source_type: str,
    target_type: str,
) -> bool:
    if not scope or "*" in scope:
        return True

    for field in fields:
        for token in scope:
            if field == token or field in token or token in field:
                return True

    if change_type == "requirement":
        if any(field.startswith("target_") for field in fields) and any(
            token.startswith("target_") for token in scope
        ):
            return True

    if change_type in {"test_timing", "drawing"} and any(
        token in {"timing", "pulse_sequence", "sequence"} for token in scope
    ):
        return True

    if change_type == "design_delivery" and "geometry" in fields and "geometry" in scope:
        return True

    if target_type == "measurement_run" and source_type == "model_contract":
        return True

    if target_type == "requirement" and source_type == "model_contract":
        return True

    return False


def _contract_outputs(
    session: Session, target_type: str, target_id: str
) -> list[dict[str, Any]]:
    if target_type != "model_contract":
        return []
    contract = session.get(m.ModelContract, target_id)
    if contract is None or not contract.current_revision_id:
        return []
    revision = session.get(m.ModelContractRevision, contract.current_revision_id)
    return list(revision.outputs or []) if revision else []


def _output_names(outputs: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for output in outputs:
        if isinstance(output, dict) and output.get("name"):
            names.add(str(output["name"]))
    return names


def _classify(
    change_type: str,
    edge: m.DependencyEdge,
    source_type: str,
    target_type: str,
    target_outputs: list[dict[str, Any]],
    scope: list[str],
) -> str:
    if target_type == "model_contract":
        if source_type in {"object", "requirement"}:
            return "review"
        if source_type == "design_delivery":
            return "recompute"
        if _output_names(target_outputs) & REVIEW_CONTRACT_OUTPUTS:
            return "review"
        return "recompute"

    if target_type == "simulation_run":
        if any(token in RECOMPUTE_RUN_SCOPES for token in scope):
            return "recompute"
        return "review"

    if target_type in {
        "measurement_run",
        "requirement",
        "drawing",
        "test_recipe",
        "design_delivery",
    }:
        return "review"

    return "review"


def _next_fields(
    target_type: str, target_outputs: list[dict[str, Any]], scope: list[str]
) -> set[str]:
    if target_type == "model_contract":
        names = _output_names(target_outputs)
        return names or set(scope)
    if target_type == "test_recipe":
        return {"pulse_sequence", "sequence", "timing"}
    if target_type == "requirement":
        return {"target_f01", "indicator_conclusion"}
    if target_type == "design_delivery":
        return {"geometry"}
    return set(scope)


def _target_revision(session: Session, target_type: str, target_id: str) -> str | None:
    model = {
        "model_contract": m.ModelContract,
        "test_recipe": m.TestRecipe,
        "requirement": m.Requirement,
        "design_delivery": m.DesignDelivery,
        "drawing": m.Drawing,
    }.get(target_type)
    if model is None:
        return None
    entity = session.get(model, target_id)
    return getattr(entity, "current_revision_id", None) if entity else None


def calculate_impact(
    session: Session,
    change_id: str,
    field_diff: dict[str, Any] | None = None,
    *,
    created_by: str = "USR-SYSTEM",
) -> m.ImpactAssessment:
    change = session.get(m.ChangeRequest, change_id)
    if change is None:
        raise ValueError(f"change request not found: {change_id}")

    diff = field_diff if field_diff is not None else {}
    start = (change.entity_type, change.entity_id)
    start_label = f"{change.entity_id}.{change.scope}"
    start_fields = set(diff.keys())

    results: dict[tuple[str, str], dict[str, Any]] = {}
    if change.change_type in REVIEWABLE_CHANGE_TYPES:
        results[start] = {
            "target_type": start[0],
            "target_id": start[1],
            "target_revision": _target_revision(session, start[0], start[1]),
            "classification": "review",
            "causal_path": [start_label],
            "reason": "变更实体本身需重新核验",
        }

    best_path: dict[tuple[str, str], list[str]] = {start: [start_label]}
    queue: deque[tuple[tuple[str, str], set[str], list[str]]] = deque(
        [(start, start_fields, [start_label])]
    )

    while queue:
        (node_type, node_id), fields, path = queue.popleft()
        if len(path) > 12:
            continue

        edges = session.scalars(
            select(m.DependencyEdge).where(
                m.DependencyEdge.project_id == change.project_id,
                m.DependencyEdge.source_type == node_type,
                m.DependencyEdge.source_id == node_id,
                m.DependencyEdge.status == "active",
            )
        ).all()

        for edge in edges:
            scope = _scope_tokens(edge.field_scope)
            if not _field_matches(
                change.change_type, fields, scope, node_type, edge.target_type
            ):
                continue

            target = (edge.target_type, edge.target_id)
            new_path = path + [edge.target_id]
            target_outputs = _contract_outputs(session, edge.target_type, edge.target_id)
            classification = _classify(
                change.change_type, edge, node_type, edge.target_type,
                target_outputs, scope,
            )

            existing = results.get(target)
            if existing is None or len(new_path) < len(existing["causal_path"]):
                results[target] = {
                    "target_type": edge.target_type,
                    "target_id": edge.target_id,
                    "target_revision": _target_revision(
                        session, edge.target_type, edge.target_id
                    ),
                    "classification": classification,
                    "causal_path": new_path,
                    "reason": f"{edge.edge_type}: {edge.field_scope}",
                }

            if target in best_path and len(best_path[target]) <= len(new_path):
                continue
            best_path[target] = new_path

            # Only traverse the new extraction path. Normal computation results
            # remain leaves, otherwise calibration feedback can form cycles.
            if (edge.target_type in TRAVERSABLE_TARGET_TYPES
                    or edge.target_type == "simulation_run" and edge.target_id.startswith("FLD-")
                    or edge.target_type == "parameter_value" and edge.id.startswith("CAP-FLD-")):
                next_fields = _next_fields(edge.target_type, target_outputs, scope)
                if next_fields:
                    queue.append((target, next_fields, new_path))

    assessment = m.ImpactAssessment(
        id="IMP-" + uuid4().hex[:12],
        project_id=change.project_id,
        change_id=change.id,
        field_diff=diff,
        status="calculated",
        created_by=created_by,
    )
    session.add(assessment)
    session.flush()

    for item in results.values():
        session.add(
            m.ImpactItem(
                id="IMPI-" + uuid4().hex[:12],
                assessment_id=assessment.id,
                target_type=item["target_type"],
                target_id=item["target_id"],
                target_revision=item["target_revision"],
                classification=item["classification"],
                causal_path=item["causal_path"],
                reason=item["reason"],
                confirmed=False,
            )
        )

    session.commit()
    session.refresh(assessment)
    return assessment


def load_impact_items(session: Session, assessment_id: str) -> list[m.ImpactItem]:
    return list(
        session.scalars(
            select(m.ImpactItem).where(m.ImpactItem.assessment_id == assessment_id)
        ).all()
    )
