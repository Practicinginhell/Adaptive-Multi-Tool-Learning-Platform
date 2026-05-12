"""Health probes and audit retrieval endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.auth import Principal, current_principal
from app.callbacks import AUDIT
from app.db import database_ready
from app.domain import AuditEntry

router = APIRouter()


@router.get("/audit/{correlation_id}", response_model=list[AuditEntry])
def get_audit(
    correlation_id: str,
    principal: Principal = Depends(current_principal),
) -> list[AuditEntry]:
    if principal.actor_role not in {"admin", "teacher"}:
        raise HTTPException(status_code=403, detail="audit requires admin or teacher")
    return AUDIT.for_tenant(principal.tenant, correlation_id=correlation_id)


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> dict[str, str]:
    if not database_ready():
        raise HTTPException(status_code=503, detail="database not ready")
    return {"status": "ready"}
