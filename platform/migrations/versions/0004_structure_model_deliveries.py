"""Structure the legacy model-delivery text into model-contract entries.

Revision ID: 0004_structure_model_deliveries
Revises: 0003_verify_backfill
Create Date: 2026-12-11

The legacy MVP stored output and input descriptions as free text, for example
``Ic [A]、Rn [Ω]``. This revision turns those strings into entries with name,
unit, quantity, definition, source and adjudication status. It does not claim
the values are calibrated or verified; every entry is marked ``pending``.
"""

from __future__ import annotations

import re

from alembic import op
from sqlalchemy import select

from app.v2 import models as m


revision = "0004_structure_model_deliveries"
down_revision = "0003_verify_backfill"
branch_labels = None
depends_on = None


UNIT_TO_QUANTITY = {
    "A": "current",
    "mA": "current",
    "Ω": "resistance",
    "ohm": "resistance",
    "GHz": "frequency",
    "MHz": "frequency",
    "kHz": "frequency",
    "Hz": "frequency",
    "V": "voltage",
    "mV": "voltage",
    "dB": "ratio",
    "ns": "time",
    "us": "time",
    "μs": "time",
    "K": "temperature",
}

NAME_TO_QUANTITY = {
    "Ic": "current",
    "Rn": "resistance",
    "Cj": "capacitance",
    "EJ": "energy",
    "EJ_eff": "energy",
    "f01": "frequency",
    "f12": "frequency",
    "anharmonicity": "frequency",
    "非谐性": "frequency",
}


def _split(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[、,;；]", text) if part.strip()]


def _entry(token: str, condition_text: str) -> dict:
    unit_match = re.match(r"^(.*?)\s*\[([^\]]+)\]\s*$", token)
    if unit_match:
        name_part = unit_match.group(1).strip()
        unit = unit_match.group(2).strip()
    else:
        name_part = token.strip()
        unit = None

    base = re.sub(r"\([^)]*\)\s*$", "", name_part).strip() or name_part
    quantity = NAME_TO_QUANTITY.get(base) or (
        UNIT_TO_QUANTITY.get(unit) if unit else None
    )
    return {
        "name": base,
        "unit": unit,
        "quantity": quantity or "unknown",
        "definition": token,
        "condition": {"text": condition_text} if condition_text else {},
        "uncertainty": None,
        "source": "legacy_model_delivery",
        "adjudication_status": "pending",
    }


def _structure(values, condition_text: str) -> list[dict]:
    if not values:
        return []
    if all(isinstance(item, dict) and "definition" in item for item in values):
        return values

    tokens: list[str] = []
    for item in values:
        if isinstance(item, dict):
            text = str(item.get("name") or "").strip()
        else:
            text = str(item).strip()
        tokens.extend(_split(text))
    return [_entry(token, condition_text) for token in tokens]


def _condition_text(value) -> str:
    if isinstance(value, dict):
        return str(value.get("text") or "").strip()
    return str(value or "").strip()


def upgrade() -> None:
    bind = op.get_bind()
    contract_ids = bind.execute(
        select(m.ModelContract.__table__.c.id).where(
            m.ModelContract.__table__.c.id.like("MC-LEG-%")
        )
    ).scalars().all()

    for contract_id in contract_ids:
        contract = bind.execute(
            select(
                m.ModelContract.__table__.c.current_revision_id
            ).where(m.ModelContract.__table__.c.id == contract_id)
        ).first()
        if contract is None or not contract[0]:
            continue
        revision_id = contract[0]
        revision = bind.execute(
            select(
                m.ModelContractRevision.__table__.c.inputs,
                m.ModelContractRevision.__table__.c.outputs,
                m.ModelContractRevision.__table__.c.conditions,
            ).where(m.ModelContractRevision.__table__.c.id == revision_id)
        ).first()
        if revision is None:
            continue

        condition = _condition_text(revision[2])
        bind.execute(
            m.ModelContractRevision.__table__.update()
            .where(m.ModelContractRevision.__table__.c.id == revision_id)
            .values(
                inputs=_structure(revision[0], condition),
                outputs=_structure(revision[1], condition),
                conditions={
                    "text": condition,
                    "source": "legacy_model_delivery",
                    "calibrated": False,
                },
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    contract_ids = bind.execute(
        select(m.ModelContract.__table__.c.id).where(
            m.ModelContract.__table__.c.id.like("MC-LEG-%")
        )
    ).scalars().all()

    for contract_id in contract_ids:
        contract = bind.execute(
            select(
                m.ModelContract.__table__.c.current_revision_id
            ).where(m.ModelContract.__table__.c.id == contract_id)
        ).first()
        if contract is None or not contract[0]:
            continue
        revision_id = contract[0]
        revision = bind.execute(
            select(
                m.ModelContractRevision.__table__.c.inputs,
                m.ModelContractRevision.__table__.c.outputs,
                m.ModelContractRevision.__table__.c.conditions,
            ).where(m.ModelContractRevision.__table__.c.id == revision_id)
        ).first()
        if revision is None:
            continue

        def flatten(values) -> list[dict]:
            return [
                {"name": str(item.get("definition") or item.get("name"))}
                for item in (values or [])
                if isinstance(item, dict)
            ]

        condition = _condition_text(revision[2])
        bind.execute(
            m.ModelContractRevision.__table__.update()
            .where(m.ModelContractRevision.__table__.c.id == revision_id)
            .values(
                inputs=flatten(revision[0]),
                outputs=flatten(revision[1]),
                conditions={"text": condition} if condition else None,
            )
        )
