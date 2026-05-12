"""Server-side identity for FastAPI endpoints.

Skeleton-grade: bearer tokens resolve via an in-memory map. Swap the
resolver for a real IdP later without changing the boundary contract
(`current_principal` and `call_context` are the only seams callers see).
"""
from __future__ import annotations

import uuid

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel

from app.domain import ActorRole, CallContext


class Principal(BaseModel):
    tenant: str
    actor_role: ActorRole
    user_id: str


_TOKEN_PRINCIPALS: dict[str, Principal] = {}


# Deterministic local tokens for manual API testing. They are seeded only
# when ENABLE_DEV_AUTH=1, so production deployments cannot accidentally
# accept them.
DEV_TENANT = "dev"
DEV_TOKENS: dict[str, Principal] = {
    "dev-student-s1": Principal(tenant=DEV_TENANT, actor_role="student", user_id="s1"),
    "dev-student-s2": Principal(tenant=DEV_TENANT, actor_role="student", user_id="s2"),
    "dev-teacher-t1": Principal(tenant=DEV_TENANT, actor_role="teacher", user_id="t1"),
    "dev-admin-a1": Principal(tenant=DEV_TENANT, actor_role="admin", user_id="a1"),
}


def register_token(token: str, principal: Principal) -> None:
    _TOKEN_PRINCIPALS[token] = principal


def clear_tokens() -> None:
    _TOKEN_PRINCIPALS.clear()


def seed_dev_tokens() -> None:
    """Install the deterministic dev tokens. Safe to call repeatedly."""
    for token, principal in DEV_TOKENS.items():
        _TOKEN_PRINCIPALS[token] = principal


def maybe_seed_dev_tokens() -> bool:
    """Seed dev tokens if ENABLE_DEV_AUTH=1. Returns whether seeding occurred."""
    from app.settings import settings

    if settings.enable_dev_auth:
        seed_dev_tokens()
        return True
    return False


def current_principal(authorization: str | None = Header(default=None)) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    principal = _TOKEN_PRINCIPALS.get(token)
    if principal is None:
        raise HTTPException(status_code=401, detail="unknown bearer token")
    return principal


def call_context(
    principal: Principal = Depends(current_principal),
    x_correlation_id: str | None = Header(default=None),
) -> CallContext:
    return CallContext(
        tenant=principal.tenant,
        actor_role=principal.actor_role,
        user_id=principal.user_id,
        correlation_id=x_correlation_id or str(uuid.uuid4()),
    )
