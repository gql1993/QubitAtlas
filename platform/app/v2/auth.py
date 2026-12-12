"""Authentication and role resolution for the V0.2 API.

Two bearer-token forms are accepted:

1. Static service tokens from ``PLATFORM_V2_TOKENS`` (existing deployments and
   worker processes).
2. Short-lived HMAC-signed tokens issued by ``POST /v1/auth/login`` after the
   username/password is verified against a local user store or an LDAP/AD
   directory.

Local users are configured with ``PLATFORM_V2_USERS``; passwords are stored as
PBKDF2-SHA256 hashes produced by ``scripts/hash_password.py``. LDAP/AD is
configured with ``PLATFORM_V2_LDAP_*`` and maps directory groups to platform
roles. Production SSO can replace the LDAP backend without changing the token
or role-gating contract.

Environment
-----------
PLATFORM_V2_AUTH_REQUIRED
    ``1``/``true``/``yes`` requires a valid token for protected endpoints.
PLATFORM_V2_TOKENS
    Static token map: token -> ``{"principal_id": "...", "roles": [...]}``.
PLATFORM_V2_USERS
    Local login users: username -> ``{"principal_id", "roles", "password_hash"}``.
PLATFORM_V2_TOKEN_SECRET
    Secret used to sign and verify short-lived tokens.
PLATFORM_V2_TOKEN_TTL_SECONDS
    Token lifetime, default 3600.
PLATFORM_V2_LDAP_URL, PLATFORM_V2_LDAP_USER_TEMPLATE, PLATFORM_V2_LDAP_ROLE_ATTR,
PLATFORM_V2_LDAP_ROLE_MAP, PLATFORM_V2_LDAP_PRINCIPAL_ATTR, PLATFORM_V2_LDAP_START_TLS
    LDAP/AD login backend. ``ldap3`` must be installed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request


ALL_ROLES = frozenset(
    {"architect", "chip_designer", "sim_engineer", "test_engineer", "reviewer", "admin"}
)

TOKEN_PREFIX = "v2"
PASSWORD_SCHEME = "pbkdf2_sha256"
DEFAULT_PASSWORD_ITERATIONS = 260_000


class IdentityError(Exception):
    """Base class for identity backend failures."""


class InvalidCredentials(IdentityError):
    """The username/password pair was rejected."""


class IdentityBackendUnavailable(IdentityError):
    """No usable identity backend is configured or reachable."""


@dataclass(frozen=True)
class Actor:
    principal_id: str
    roles: frozenset[str]
    authenticated: bool
    source: str = "static"


def _flag(name: str) -> bool:
    return os.getenv(name, "0").lower() in {"1", "true", "yes"}


def _auth_required() -> bool:
    return _flag("PLATFORM_V2_AUTH_REQUIRED")


def _token_map() -> dict:
    raw = os.getenv("PLATFORM_V2_TOKENS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _users() -> dict:
    raw = os.getenv("PLATFORM_V2_USERS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _token_secret() -> bytes | None:
    secret = os.getenv("PLATFORM_V2_TOKEN_SECRET", "").strip()
    return secret.encode("utf-8") if secret else None


def token_ttl_seconds() -> int:
    try:
        value = int(os.getenv("PLATFORM_V2_TOKEN_TTL_SECONDS", "3600"))
    except ValueError:
        value = 3600
    return max(60, min(value, 86_400))


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(
    password: str, iterations: int = DEFAULT_PASSWORD_ITERATIONS
) -> str:
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return (
        f"{PASSWORD_SCHEME}${iterations}${_b64encode(salt)}"
        f"${_b64encode(digest)}"
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, iterations_raw, salt_raw, digest_raw = encoded.split("$", 3)
        if scheme != PASSWORD_SCHEME:
            return False
        iterations = int(iterations_raw)
        salt = _b64decode(salt_raw)
        expected = _b64decode(digest_raw)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return hmac.compare_digest(actual, expected)


def issue_token(
    principal_id: str,
    roles: Any,
    *,
    ttl_seconds: int | None = None,
    name: str | None = None,
    source: str = "local",
) -> str:
    secret = _token_secret()
    if secret is None:
        raise IdentityBackendUnavailable("PLATFORM_V2_TOKEN_SECRET is not configured")
    now = int(time.time())
    ttl = token_ttl_seconds() if ttl_seconds is None else int(ttl_seconds)
    payload: dict[str, Any] = {
        "sub": str(principal_id),
        "roles": sorted(str(role) for role in roles),
        "iat": now,
        "exp": now + ttl,
        "src": source,
    }
    if name:
        payload["name"] = name
    body = _b64encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    )
    signature = _b64encode(
        hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{TOKEN_PREFIX}.{body}.{signature}"


def verify_signed_token(token: str) -> Actor | None:
    secret = _token_secret()
    if secret is None:
        return None
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return None
    body, signature = parts[1], parts[2]
    expected = _b64encode(
        hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
        subject = str(payload["sub"])
        expires = int(payload["exp"])
        roles = frozenset(str(role) for role in payload.get("roles", []))
        source = str(payload.get("src") or "local")
    except (KeyError, TypeError, ValueError):
        return None
    if expires <= int(time.time()):
        return None
    return Actor(subject, roles, authenticated=True, source=source)


def _static_actor(token: str) -> Actor | None:
    entry = _token_map().get(token)
    if entry is None:
        return None
    if isinstance(entry, str):
        entry = {"principal_id": entry, "roles": []}
    if not isinstance(entry, dict):
        return None
    return Actor(
        principal_id=str(entry.get("principal_id") or "USR-SYSTEM"),
        roles=frozenset(str(role) for role in entry.get("roles", [])),
        authenticated=True,
        source="static",
    )


def _group_matches(group: str, pattern: str) -> bool:
    value = str(group).strip().lower()
    target = str(pattern).strip().lower()
    if not target:
        return False
    if value == target:
        return True
    common_name = value.split(",", 1)[0]
    if target.startswith("cn=") and "," not in target:
        return common_name == target
    if "=" not in target and "," not in target:
        return common_name == f"cn={target}"
    return False


def roles_from_groups(groups: Any, mapping: dict[str, Any]) -> frozenset[str]:
    if isinstance(groups, str):
        groups = [groups]
    roles: set[str] = set()
    for group in groups or []:
        for pattern, mapped in mapping.items():
            if not _group_matches(str(group), str(pattern)):
                continue
            if isinstance(mapped, str):
                roles.add(mapped)
            elif isinstance(mapped, (list, tuple, set)):
                roles.update(str(role) for role in mapped)
    return frozenset(roles)


def _ldap_role_map() -> dict[str, Any]:
    raw = os.getenv("PLATFORM_V2_LDAP_ROLE_MAP", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def authenticate_local(username: str, password: str) -> Actor:
    entry = _users().get(username)
    if not isinstance(entry, dict):
        raise InvalidCredentials("invalid username or password")
    if not verify_password(password, str(entry.get("password_hash", ""))):
        raise InvalidCredentials("invalid username or password")
    roles = entry.get("roles", [])
    if not isinstance(roles, (list, tuple, set)):
        roles = []
    principal = str(entry.get("principal_id") or f"USR-{username.upper()}")
    return Actor(
        principal,
        frozenset(str(role) for role in roles),
        True,
        source="local",
    )


def authenticate_ldap(username: str, password: str) -> Actor:
    url = os.getenv("PLATFORM_V2_LDAP_URL", "").strip()
    if not url:
        raise IdentityBackendUnavailable("LDAP is not configured")
    try:
        import ldap3
    except ImportError as exc:
        raise IdentityBackendUnavailable("ldap3 is not installed") from exc

    template = os.getenv("PLATFORM_V2_LDAP_USER_TEMPLATE", "{username}")
    try:
        user_dn = template.format(username=username)
    except (KeyError, ValueError) as exc:
        raise IdentityBackendUnavailable(
            "PLATFORM_V2_LDAP_USER_TEMPLATE is invalid"
        ) from exc
    role_attr = os.getenv("PLATFORM_V2_LDAP_ROLE_ATTR", "memberOf").strip()
    principal_attr = os.getenv(
        "PLATFORM_V2_LDAP_PRINCIPAL_ATTR", "sAMAccountName"
    ).strip()
    timeout = float(os.getenv("PLATFORM_V2_LDAP_TIMEOUT_SECONDS", "5"))

    try:
        server = ldap3.Server(url, get_info=ldap3.NONE)
        connection = ldap3.Connection(
            server,
            user=user_dn,
            password=password,
            authentication=ldap3.SIMPLE,
            receive_timeout=timeout,
            auto_bind=False,
        )
        if _flag("PLATFORM_V2_LDAP_START_TLS"):
            connection.start_tls()
        if not connection.bind():
            raise InvalidCredentials("invalid username or password")
        try:
            connection.search(
                user_dn,
                "(objectClass=*)",
                attributes=[role_attr, principal_attr],
                size_limit=1,
            )
            groups = []
            principal = username
            if connection.entries:
                attributes = connection.entries[0].entry_attributes_as_dict
                groups = attributes.get(role_attr) or []
                if isinstance(groups, str):
                    groups = [groups]
                values = attributes.get(principal_attr) or []
                if isinstance(values, str):
                    values = [values]
                if values:
                    principal = str(values[0])
        finally:
            connection.unbind()
    except InvalidCredentials:
        raise
    except ldap3.core.exceptions.LDAPBindError as exc:
        raise InvalidCredentials("invalid username or password") from exc
    except ldap3.core.exceptions.LDAPException as exc:
        raise IdentityBackendUnavailable(f"LDAP error: {exc}") from exc

    roles = roles_from_groups(groups, _ldap_role_map())
    principal_id = str(
        os.getenv("PLATFORM_V2_LDAP_PRINCIPAL_PREFIX", "USR-")
        + principal.upper().replace(" ", "-")
    )
    return Actor(principal_id, roles, True, source="ldap")


def authenticate(username: str, password: str) -> Actor:
    users = _users()
    if username in users:
        return authenticate_local(username, password)
    if os.getenv("PLATFORM_V2_LDAP_URL", "").strip():
        return authenticate_ldap(username, password)
    if users:
        raise InvalidCredentials("invalid username or password")
    raise IdentityBackendUnavailable("no identity backend configured")


def get_actor(request: Request) -> Actor:
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if token:
        actor = _static_actor(token) or verify_signed_token(token)
        if actor is not None:
            return actor
    if _auth_required():
        raise HTTPException(
            status_code=401,
            detail="authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Actor("USR-SYSTEM", ALL_ROLES, authenticated=False, source="system")


def require_roles(*roles: str):
    def dependency(actor: Actor = Depends(get_actor)) -> Actor:
        if roles and not (actor.roles & set(roles)):
            raise HTTPException(
                status_code=403,
                detail="insufficient role for this action",
            )
        return actor

    return dependency
