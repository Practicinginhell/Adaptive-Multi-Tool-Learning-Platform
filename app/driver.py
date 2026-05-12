"""ADK agent driver and typed invocation boundary.

This module owns the async machinery that turns a prompt + agent into a
parsed, audited, idempotent response. It is intentionally separate from
routing so it can be tested and stubbed independently.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from app.callbacks import (
    CALL_CONTEXT_KEY,
    POLICY,
    PolicyError,
    TOOL_RECORDS_KEY,
    emit_audit_entry,
    idempotency_lookup,
    idempotency_store,
)
from app.domain import CallContext, ToolCallRecord

logger = logging.getLogger("app.driver")

APP_NAME = "adaptive-platform"


# ----- ADK driver -------------------------------------------------------------


async def drive_agent(
    agent: Any, ctx: CallContext, operation: str, prompt: str,
) -> tuple[str, list[ToolCallRecord]]:
    """Run an ADK agent end-to-end. Returns (final_text, tool_records).

    Tool records are pulled from the session state, which the
    after_tool_callback appended to throughout the run.
    """
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types as genai_types

    session_service = InMemorySessionService()
    session = await session_service.create_session(
        app_name=APP_NAME,
        user_id=f"{ctx.tenant}:{ctx.actor_role}",
        session_id=f"{ctx.correlation_id}:{operation}",
        state={
            CALL_CONTEXT_KEY: ctx.model_dump(),
            TOOL_RECORDS_KEY: [],
        },
    )
    runner = Runner(app_name=APP_NAME, agent=agent, session_service=session_service)

    final_text = ""
    async for event in runner.run_async(
        user_id=session.user_id,
        session_id=session.id,
        new_message=genai_types.Content(
            role="user",
            parts=[genai_types.Part(text=prompt)],
        ),
    ):
        if event.is_final_response() and event.content and event.content.parts:
            for part in event.content.parts:
                if getattr(part, "text", None):
                    final_text += part.text

    refreshed = await session_service.get_session(
        app_name=APP_NAME, user_id=session.user_id, session_id=session.id,
    )
    raw_records = (refreshed.state.get(TOOL_RECORDS_KEY) if refreshed else []) or []
    return final_text, [ToolCallRecord(**r) for r in raw_records]


# ----- Boundary invocation (policy + audit + idempotency rollup) --------------


async def invoke_typed(
    agent: Any,
    ctx: CallContext,
    operation: str,
    prompt: str,
    output_model: type[BaseModel],
) -> BaseModel:
    """Run an agent with full policy, idempotency, and audit wrapping."""
    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, f"{agent.name}.{operation}")
    except PolicyError as exc:
        emit_audit_entry(
            ctx, agent.name, operation, [],
            started_at=started, ok=False, error=str(exc),
        )
        raise

    payload_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    cached = idempotency_lookup(
        ctx, agent.name, operation, payload_hash, output_model=output_model,
    )
    if cached is not None:
        return cached

    ok = True
    err_msg: str | None = None
    records: list[ToolCallRecord] = []
    result: BaseModel | None = None
    try:
        final_text, records = await drive_agent(agent, ctx, operation, prompt)
        parsed = extract_json(final_text)
        result = output_model(**parsed)
    except Exception as exc:
        ok = False
        err_msg = str(exc)
        raise
    finally:
        emit_audit_entry(
            ctx, agent.name, operation, records,
            started_at=started, ok=ok, error=err_msg,
        )

    assert result is not None  # only reached on success
    idempotency_store(ctx, agent.name, operation, payload_hash, result)
    return result


# ----- JSON extraction --------------------------------------------------------


def extract_json(text: str) -> dict:
    """Extract a JSON object from potentially markdown-wrapped LLM output."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
        text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"no JSON object found in response: {text[:200]}")
    return json.loads(text[start : end + 1])
