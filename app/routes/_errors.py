"""Shared helpers for route modules: error mapping and audit shortcuts."""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import HTTPException

from app.callbacks import PolicyError, emit_audit_entry
from app.domain import CallContext
from app.settings import settings

logger = logging.getLogger("app.routes")


def to_http(err: Exception) -> HTTPException:
    """Map a domain exception to an appropriate HTTP error response."""
    if isinstance(err, PolicyError):
        return HTTPException(status_code=403, detail=str(err))
    if isinstance(err, ValueError):
        return HTTPException(status_code=400, detail=str(err))
    # Avoid leaking internal exception detail to clients in production.
    logger.exception("unhandled endpoint error: %s", err)
    detail = str(err) if not settings.is_production else "internal server error"
    return HTTPException(status_code=500, detail=detail)


def audit_simple(
    ctx: CallContext,
    agent: str,
    operation: str,
    started: datetime,
    *,
    ok: bool,
    error: str | None,
) -> None:
    """Emit an audit entry for endpoints that don't produce tool records."""
    emit_audit_entry(
        ctx, agent, operation, [],
        started_at=started, ok=ok, error=error,
    )
