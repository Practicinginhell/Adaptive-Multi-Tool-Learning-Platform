"""Educator AI endpoints: interventions, feedback drafts, gradebook."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth import call_context
from app.callbacks import POLICY, emit_audit_entry
from app.db import get_db
from app.domain import CallContext, ToolCallRecord
from app.learning import (
    approve_feedback_draft,
    get_attempt,
    get_feedback_draft,
    record_gradebook_write,
    store_feedback_draft,
    store_intervention_draft,
    student_signals_for_intervention,
)
from app.lms import MockLMSAdapter
from app.prompts import educator_prompt, feedback_prompt
from app.routes._errors import audit_simple, to_http
from app.schemas import (
    EducatorDraftInterventionInput,
    EducatorDraftInterventionOutput,
    FeedbackDraftInput,
    FeedbackDraftRecord,
    GradebookWriteInput,
    GradebookWriteOutput,
    TutorExplainOutput,
)

router = APIRouter()

_LMS_ADAPTER = MockLMSAdapter()


def _get_tutor_agent():
    from app.main import get_tutor_agent

    return get_tutor_agent()


def _get_educator_agent():
    from app.main import get_educator_agent

    return get_educator_agent()


# ----- Intervention endpoints -------------------------------------------------


@router.post(
    "/educator/draft_intervention",
    response_model=EducatorDraftInterventionOutput,
)
async def educator_draft(
    payload: EducatorDraftInterventionInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> EducatorDraftInterventionOutput:
    from app.driver import invoke_typed

    try:
        if not payload.student_signals:
            payload = payload.model_copy(
                update={
                    "student_signals": student_signals_for_intervention(
                        db,
                        tenant=ctx.tenant,
                        class_id=payload.class_id,
                        skill_id=payload.target_skill,
                        threshold=payload.mastery_threshold,
                    )
                }
            )
        result = await invoke_typed(
            _get_educator_agent(), ctx, "draft_intervention",
            educator_prompt(payload, draft_only=True),
            EducatorDraftInterventionOutput,
        )
        assert isinstance(result, EducatorDraftInterventionOutput)
        store_intervention_draft(
            db,
            tenant=ctx.tenant,
            teacher_id=ctx.user_id,
            class_id=payload.class_id,
            target_skill=payload.target_skill,
            plan=result.plan,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise to_http(exc) from exc


@router.post(
    "/educator/publish_intervention",
    response_model=EducatorDraftInterventionOutput,
)
async def educator_publish(
    payload: EducatorDraftInterventionInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> EducatorDraftInterventionOutput:
    from app.driver import invoke_typed

    try:
        if not payload.student_signals:
            payload = payload.model_copy(
                update={
                    "student_signals": student_signals_for_intervention(
                        db,
                        tenant=ctx.tenant,
                        class_id=payload.class_id,
                        skill_id=payload.target_skill,
                        threshold=payload.mastery_threshold,
                    )
                }
            )
        result = await invoke_typed(
            _get_educator_agent(), ctx, "publish_intervention",
            educator_prompt(payload, draft_only=False),
            EducatorDraftInterventionOutput,
        )
        assert isinstance(result, EducatorDraftInterventionOutput)
        store_intervention_draft(
            db,
            tenant=ctx.tenant,
            teacher_id=ctx.user_id,
            class_id=payload.class_id,
            target_skill=payload.target_skill,
            plan=result.plan,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise to_http(exc) from exc


# ----- Feedback draft endpoints -----------------------------------------------


@router.post("/educator/feedback_draft", response_model=FeedbackDraftRecord)
async def educator_feedback_draft(
    payload: FeedbackDraftInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> FeedbackDraftRecord:
    from app.driver import invoke_typed

    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, "educator.feedback_draft")
        attempt = get_attempt(db, tenant=ctx.tenant, attempt_id=payload.attempt_id)
        if attempt is None:
            raise ValueError(f"unknown attempt: {payload.attempt_id}")
        if attempt.student_id != payload.student_id:
            raise ValueError("attempt does not belong to the named student")
        if attempt.skill_id != payload.skill_id:
            raise ValueError("attempt does not match the named skill")
        if attempt.class_id != payload.class_id:
            raise ValueError("attempt does not belong to the named class")
    except Exception as exc:
        audit_simple(
            ctx, "educator", "feedback_draft", started, ok=False, error=str(exc),
        )
        raise to_http(exc) from exc

    prompt = feedback_prompt(
        student_id=payload.student_id,
        skill_id=payload.skill_id,
        submitted_answer=attempt.submitted_answer,
        expected_answer=attempt.expected_answer,
        evidence=attempt.evidence,
    )
    try:
        result = await invoke_typed(
            _get_tutor_agent(), ctx, "feedback_draft",
            prompt, TutorExplainOutput,
        )
        assert isinstance(result, TutorExplainOutput)
        draft_id = store_feedback_draft(
            db,
            tenant=ctx.tenant,
            teacher_id=ctx.user_id,
            student_id=payload.student_id,
            class_id=payload.class_id,
            skill_id=payload.skill_id,
            attempt_id=payload.attempt_id,
            body=result.explanation.body,
        )
        draft = get_feedback_draft(db, tenant=ctx.tenant, draft_id=draft_id)
        assert draft is not None
        return FeedbackDraftRecord(
            draft_id=draft.id,
            teacher_id=draft.teacher_id,
            student_id=draft.student_id,
            class_id=draft.class_id,
            skill_id=draft.skill_id,
            attempt_id=draft.attempt_id,
            body=draft.body,
            approved=draft.approved,
            created_at=draft.created_at,
            approved_at=draft.approved_at,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise to_http(exc) from exc


@router.post(
    "/educator/feedback_draft/{draft_id}/approve",
    response_model=FeedbackDraftRecord,
)
def educator_feedback_approve(
    draft_id: int,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> FeedbackDraftRecord:
    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, "educator.approve_feedback")
        draft = approve_feedback_draft(db, tenant=ctx.tenant, draft_id=draft_id)
    except Exception as exc:
        audit_simple(
            ctx, "educator", "approve_feedback", started, ok=False, error=str(exc),
        )
        raise to_http(exc) from exc
    audit_simple(
        ctx, "educator", "approve_feedback", started, ok=True, error=None,
    )
    return FeedbackDraftRecord(
        draft_id=draft.id,
        teacher_id=draft.teacher_id,
        student_id=draft.student_id,
        class_id=draft.class_id,
        skill_id=draft.skill_id,
        attempt_id=draft.attempt_id,
        body=draft.body,
        approved=draft.approved,
        created_at=draft.created_at,
        approved_at=draft.approved_at,
    )


# ----- Gradebook write-back --------------------------------------------------


@router.post("/educator/gradebook_write", response_model=GradebookWriteOutput)
def educator_gradebook_write(
    payload: GradebookWriteInput,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> GradebookWriteOutput:
    started = datetime.now(timezone.utc)
    records: list[ToolCallRecord] = []
    try:
        POLICY.check_operation(ctx, "educator.write_gradebook")
        response = _LMS_ADAPTER.write_gradebook_entry(
            course_id=payload.class_id,
            student_id=payload.student_id,
            score=payload.score,
        )
        records.append(
            ToolCallRecord(
                name="write_gradebook_entry",
                args={
                    "course_id": payload.class_id,
                    "student_id": payload.student_id,
                    "score": payload.score,
                },
                result_summary=str(response),
            )
        )
        write_id = record_gradebook_write(
            db,
            tenant=ctx.tenant,
            teacher_id=ctx.user_id,
            class_id=payload.class_id,
            student_id=payload.student_id,
            score=payload.score,
            evidence=payload.evidence,
            response=response,
        )
    except Exception as exc:
        emit_audit_entry(
            ctx, "educator", "write_gradebook", records,
            started_at=started, ok=False, error=str(exc),
        )
        raise to_http(exc) from exc
    emit_audit_entry(
        ctx, "educator", "write_gradebook", records,
        started_at=started, ok=True, error=None,
    )
    return GradebookWriteOutput(
        gradebook_write_id=write_id,
        class_id=payload.class_id,
        student_id=payload.student_id,
        score=payload.score,
        written=bool(response.get("written", True)),
    )
