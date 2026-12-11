"""Minimal bearer-token authentication and role checks for the V0.2 API.

Production is expected to replace ``PLATFORM_V2_TOKENS`` with AD/LDAP/SSO
group resolution. The token map is intentionally simple so the first version
can enforce submit/review separation without adding an identity provider.

Environment
-----------
PLATFORM_V2_AUTH_REQUIRED
    ``1``/``true``/``yes`` requires a bearer token for protected endpoints.
PLATFORM_V2_TOKENS
    JSON object mapping token to ``{"principal_id": "...", "roles": [...]}``.
    A plain string value is treated as a principal ID with no roles.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request


ALL_ROLES = frozenset(
    {"architect", "chip_designer", "sim_engineer", "test_engineer", "reviewer", "admin"}
)


@dataclass(frozen=True)
class Actor:
    principal_id: str
    roles: frozenset[str]
    authenticated: bool


def _token_map() -> dict:
    raw = os.getenv("PLATFORM_V2_TOKENS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _auth_required() -> bool:
    return os.getenv("PLATFORM_V2_AUTH_REQUIRED", "0").lower() in {"1", "true", "yes"}


def get_actor(request: Request) -> Actor:
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    tokens = _token_map()
    if token and token in tokens:
        entry = tokens[token]
        if isinstance(entry, str):
            entry = {"principal_id": entry, "roles": []}
        if isinstance(entry, dict):
            return Actor(
                principal_id=str(entry.get("principal_id") or "USR-SYSTEM"),
                roles=frozenset(str(role) for role in entry.get("roles", [])),
                authenticated=True,
            )
    if _auth_required():
        raise HTTPException(
            status_code=401,
            detail="authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Actor("USR-SYSTEM", ALL_ROLES, authenticated=False)


def require_roles(*roles: str):
    def dependency(actor: Actor = Depends(get_actor)) -> Actor:
        if roles and not (actor.roles & set(roles)):
            raise HTTPException(
                status_code=403,
                detail="insufficient role for this action",
            )
        return actor

    return dependency
