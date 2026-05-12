"""Practice endpoints: attempt submission and adaptive next-item selection."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import call_context
from app.callbacks import POLICY, PolicyError, emit_audit_entry
from app.db import get_db
from app.domain import CallContext, ToolCallRecord
from app.learning import next_practice_item, submit_attempt
from app.routes._errors import audit_simple, to_http
from app.schemas import (
    NextItemInput,
    NextItemOutput,
    PracticeAttemptInput,
    PracticeAttemptOutput,
)

router = APIRouter()


@router.post("/practice/attempts", response_model=PracticeAttemptOutput)
def practice_attempt(
    payload: PracticeAttemptInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> PracticeAttemptOutput:
    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, "practice.submit_attempt")
        if payload.student_id != ctx.user_id:
            raise PolicyError("students can submit attempts only for themselves")
        result = submit_attempt(
            db,
            tenant=ctx.tenant,
            student_id=payload.student_id,
            class_id=payload.class_id,
            skill_id=payload.skill_id,
            item_id=payload.item_id,
            submitted_answer=payload.submitted_answer,
        )
    except Exception as exc:
        audit_simple(ctx, "practice", "submit_attempt", started, ok=False, error=str(exc))
        raise to_http(exc) from exc
    audit_simple(ctx, "practice", "submit_attempt", started, ok=True, error=None)
    return PracticeAttemptOutput(
        attempt_id=result.attempt_id,
        student_id=result.student_id,
        skill_id=result.skill_id,
        item_id=result.item_id,
        submitted_answer=result.submitted_answer,
        expected_answer=result.expected_answer,
        is_correct=result.is_correct,
        mastery=result.mastery,
        evidence=result.evidence,
    )


@router.post("/practice/next_item", response_model=NextItemOutput)
def practice_next_item(
    payload: NextItemInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> NextItemOutput:
    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, "practice.next_item")
        if payload.student_id != ctx.user_id:
            raise PolicyError("students can request next item only for themselves")
        choice = next_practice_item(
            db,
            tenant=ctx.tenant,
            class_id=payload.class_id,
            student_id=payload.student_id,
        )
        if choice is None:
            raise ValueError("no practice items available for this student")
        records = [
            ToolCallRecord(
                name="next_practice_item",
                args={
                    "student_id": payload.student_id,
                    "class_id": payload.class_id,
                },
                result_summary=f"chose {choice.item.item_id} (skill={choice.skill_id}, reason={choice.reason})",
            )
        ]
    except Exception as exc:
        emit_audit_entry(
            ctx, "practice", "next_item", [],
            started_at=started, ok=False, error=str(exc),
        )
        raise to_http(exc) from exc
    emit_audit_entry(
        ctx, "practice", "next_item", records,
        started_at=started, ok=True, error=None,
    )
    return NextItemOutput(
        item_id=choice.item.item_id,
        skill_id=choice.skill_id,
        prompt=choice.item.prompt,
        reason=choice.reason,
    )
