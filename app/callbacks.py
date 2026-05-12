"""Policy, audit, and tracing — wired into ADK as agent/tool callbacks.

The discipline is unchanged from the previous skeleton; the surface moved.
Policy gating happens at the FastAPI boundary (before we drive the ADK
Runner). Tool calls accumulate into a per-session record list and the
boundary emits one rolled-up AuditEntry per agent invocation.

Audit entries and idempotency records persist to the database via
SQLAlchemy. The module-level `AUDIT` object keeps a small in-memory
compatibility wrapper around the persistent store so existing call sites
remain unchanged.
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Protocol

from pydantic import BaseModel
from sqlalchemy import delete, select

from app.domain import AuditEntry, CallContext, ToolCallRecord

logger = logging.getLogger("app.callbacks")

# Keys we stash into ADK session.state. Underscore prefix marks them
# infrastructure, not user-visible.
CALL_CONTEXT_KEY = "_call_context"
TOOL_RECORDS_KEY = "_tool_records"


# ----- Policy -----------------------------------------------------------------


class PolicyError(Exception):
    """Operation not permitted for this actor."""


class Policy:
    READ_OPERATIONS: set[str] = {
        "tutor.explain",
        "tutor.feedback_draft",
    }
    WRITE_OPERATIONS: set[str] = {
        "educator.publish_intervention",
        "educator.approve_feedback",
        "educator.write_gradebook",
    }
    EDUCATOR_OPERATIONS: set[str] = {
        "educator.draft_intervention",
        "educator.feedback_draft",
        "lms.mock_import",
    }
    STUDENT_OPERATIONS: set[str] = {
        "practice.submit_attempt",
        "practice.next_item",
    }

    def check_operation(self, ctx: CallContext, operation: str) -> None:
        known_operations = (
            self.READ_OPERATIONS
            | self.WRITE_OPERATIONS
            | self.EDUCATOR_OPERATIONS
            | self.STUDENT_OPERATIONS
        )
        if operation not in known_operations:
            raise PolicyError(f"unknown operation: {operation}")
        if operation in self.WRITE_OPERATIONS and ctx.actor_role != "teacher":
            raise PolicyError(
                f"operation {operation} requires actor_role=teacher; "
                f"got {ctx.actor_role}"
            )
        if (
            operation in self.EDUCATOR_OPERATIONS
            and ctx.actor_role not in {"teacher", "admin"}
        ):
            raise PolicyError(
                f"operation {operation} requires actor_role=teacher|admin; "
                f"got {ctx.actor_role}"
            )
        if operation in self.STUDENT_OPERATIONS and ctx.actor_role != "student":
            raise PolicyError(
                f"operation {operation} requires actor_role=student; "
                f"got {ctx.actor_role}"
            )


# ----- Audit ------------------------------------------------------------------


@dataclass
class AuditLog:
    """In-memory audit log. Retained for isolated unit tests."""

    entries: list[AuditEntry] = field(default_factory=list)

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

    def for_correlation(self, correlation_id: str) -> list[AuditEntry]:
        return [e for e in self.entries if e.correlation_id == correlation_id]

    def clear(self) -> None:
        self.entries.clear()


class PersistentAuditRepository:
    """Database-backed audit store.

    Each call opens a short-lived SQLAlchemy session — this matches how
    `emit_audit_entry` is called from places that don't already hold a
    request-scoped session (e.g. the ADK invoke wrapper).
    """

    def record(self, entry: AuditEntry) -> None:
        from app.db import SessionLocal
        from app.models import AuditEntryModel

        row = AuditEntryModel(
            tenant=entry.tenant,
            correlation_id=entry.correlation_id,
            agent=entry.agent,
            operation=entry.operation,
            tool_calls_json=json.dumps(
                [tc.model_dump() for tc in entry.tool_calls]
            ),
            ok=entry.ok,
            error=entry.error,
            started_at=entry.started_at,
            finished_at=entry.finished_at,
        )
        with SessionLocal() as db:
            db.add(row)
            db.commit()

    def for_correlation(self, correlation_id: str) -> list[AuditEntry]:
        from app.db import SessionLocal
        from app.models import AuditEntryModel

        with SessionLocal() as db:
            rows = db.scalars(
                select(AuditEntryModel)
                .where(AuditEntryModel.correlation_id == correlation_id)
                .order_by(AuditEntryModel.id.asc())
            ).all()
            return [_row_to_audit_entry(r) for r in rows]

    def for_tenant(
        self, tenant: str, correlation_id: str | None = None,
    ) -> list[AuditEntry]:
        from app.db import SessionLocal
        from app.models import AuditEntryModel

        stmt = (
            select(AuditEntryModel)
            .where(AuditEntryModel.tenant == tenant)
            .order_by(AuditEntryModel.id.asc())
        )
        if correlation_id is not None:
            stmt = stmt.where(AuditEntryModel.correlation_id == correlation_id)
        with SessionLocal() as db:
            return [_row_to_audit_entry(r) for r in db.scalars(stmt).all()]

    def clear(self) -> None:
        from app.db import SessionLocal
        from app.models import AuditEntryModel

        with SessionLocal() as db:
            db.execute(delete(AuditEntryModel))
            db.commit()


def _row_to_audit_entry(row: Any) -> AuditEntry:
    raw_calls = json.loads(row.tool_calls_json) if row.tool_calls_json else []
    return AuditEntry(
        tenant=row.tenant,
        correlation_id=row.correlation_id,
        agent=row.agent,
        operation=row.operation,
        tool_calls=[ToolCallRecord(**c) for c in raw_calls],
        ok=row.ok,
        error=row.error,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


# Module-level singletons — explicit, swappable to repositories later.
AUDIT: PersistentAuditRepository = PersistentAuditRepository()
POLICY = Policy()


# ----- Tracing (Langfuse v3 with NoOp fallback) -------------------------------


class Tracer(Protocol):
    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[None]: ...


class NoOpTracer:
    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[None]:
        yield


class LangfuseTracer:
    def __init__(self, client: Any) -> None:
        self._client = client

    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[None]:
        with self._client.start_as_current_span(name=name) as span:
            if attrs:
                span.update(metadata=attrs)
            try:
                yield
            except Exception as exc:
                span.update(level="ERROR", status_message=str(exc))
                raise


def build_tracer() -> Tracer:
    pk = os.environ.get("LANGFUSE_PUBLIC_KEY")
    sk = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (pk and sk):
        return NoOpTracer()
    try:
        from langfuse import get_client
    except ImportError:
        return NoOpTracer()
    client = get_client()
    if client is None:
        return NoOpTracer()
    return LangfuseTracer(client)


TRACER: Tracer = build_tracer()


# ----- Idempotency ------------------------------------------------------------
#
# Persistent idempotency cache keyed on (tenant, correlation_id, user_id,
# agent, operation, payload_hash). The response is stored as JSON; callers
# pass `output_model` on lookup to get a typed BaseModel back. When no model
# is provided the raw dict is returned (used by the round-trip unit test).


def idempotency_lookup(
    ctx: CallContext,
    agent_name: str,
    operation: str,
    payload_hash: str,
    output_model: type[BaseModel] | None = None,
) -> Any | None:
    from app.db import SessionLocal
    from app.models import IdempotencyRecord

    with SessionLocal() as db:
        row = db.scalar(
            select(IdempotencyRecord)
            .where(IdempotencyRecord.tenant == ctx.tenant)
            .where(IdempotencyRecord.correlation_id == ctx.correlation_id)
            .where(IdempotencyRecord.user_id == ctx.user_id)
            .where(IdempotencyRecord.agent == agent_name)
            .where(IdempotencyRecord.operation == operation)
            .where(IdempotencyRecord.payload_hash == payload_hash)
        )
        if row is None:
            return None
        data = json.loads(row.response_json)
    if output_model is not None:
        return output_model(**data)
    return data


def idempotency_store(
    ctx: CallContext,
    agent_name: str,
    operation: str,
    payload_hash: str,
    result: Any,
) -> None:
    from app.db import SessionLocal
    from app.models import IdempotencyRecord

    if isinstance(result, BaseModel):
        payload = result.model_dump_json()
    else:
        payload = json.dumps(result)

    with SessionLocal() as db:
        existing = db.scalar(
            select(IdempotencyRecord)
            .where(IdempotencyRecord.tenant == ctx.tenant)
            .where(IdempotencyRecord.correlation_id == ctx.correlation_id)
            .where(IdempotencyRecord.user_id == ctx.user_id)
            .where(IdempotencyRecord.agent == agent_name)
            .where(IdempotencyRecord.operation == operation)
            .where(IdempotencyRecord.payload_hash == payload_hash)
        )
        if existing is None:
            db.add(
                IdempotencyRecord(
                    tenant=ctx.tenant,
                    correlation_id=ctx.correlation_id,
                    user_id=ctx.user_id,
                    agent=agent_name,
                    operation=operation,
                    payload_hash=payload_hash,
                    response_json=payload,
                )
            )
        else:
            existing.response_json = payload
        db.commit()


def idempotency_clear() -> None:
    from app.db import SessionLocal
    from app.models import IdempotencyRecord

    with SessionLocal() as db:
        db.execute(delete(IdempotencyRecord))
        db.commit()


# ----- ADK callbacks ----------------------------------------------------------


def before_tool_callback(tool, args: dict, tool_context):  # noqa: ANN001
    """Reserved hook. No-op today; future: per-tool policy & redaction."""
    return None


def after_tool_callback(tool, args: dict, tool_context, tool_response):  # noqa: ANN001
    """Append a ToolCallRecord to the per-session record list.

    The FastAPI driver rolls these up into one AuditEntry per agent run.
    """
    state = tool_context.state
    records: list[dict] = state.get(TOOL_RECORDS_KEY) or []
    records.append(
        ToolCallRecord(
            name=getattr(tool, "name", str(tool)),
            args=dict(args) if args else {},
            result_summary=_summarize(tool_response),
        ).model_dump()
    )
    state[TOOL_RECORDS_KEY] = records
    return None


# ----- Boundary helpers (used by main.py) -------------------------------------


def call_context_from_state(state: Any) -> CallContext:
    raw = state.get(CALL_CONTEXT_KEY) if hasattr(state, "get") else state[CALL_CONTEXT_KEY]
    if raw is None:
        raise PolicyError("missing call_context in session state")
    return CallContext(**raw) if isinstance(raw, dict) else raw


def emit_audit_entry(
    ctx: CallContext,
    agent_name: str,
    operation: str,
    tool_records: list[ToolCallRecord],
    *,
    started_at: datetime,
    ok: bool,
    error: str | None,
) -> None:
    AUDIT.record(
        AuditEntry(
            tenant=ctx.tenant,
            correlation_id=ctx.correlation_id,
            agent=agent_name,
            operation=operation,
            tool_calls=tool_records,
            ok=ok,
            error=error,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
        )
    )


def _summarize(result: Any) -> str:
    s = str(result)
    return s if len(s) <= 200 else s[:200] + "..."
