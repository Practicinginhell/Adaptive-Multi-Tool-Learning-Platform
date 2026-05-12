"""Teacher evidence read endpoints: mastery, struggling students, attempts, drafts."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import Principal, current_principal
from app.db import get_db
from app.domain import InterventionPlan, SkillId, StudentId
from app.learning import (
    class_intervention_drafts,
    class_mastery_overview,
    class_student_attempts,
    list_feedback_drafts,
    misconception_signals,
    struggling_students_for_skill,
)
from app.routes._errors import to_http
from app.schemas import (
    AttemptRecord,
    ClassSkillMastery,
    FeedbackDraftRecord,
    InterventionDraftRecord,
    MisconceptionRecord,
    StrugglingStudent,
)

router = APIRouter()


def _require_educator(principal: Principal) -> None:
    from fastapi import HTTPException

    if principal.actor_role not in {"teacher", "admin"}:
        raise HTTPException(
            status_code=403, detail="teacher or admin required",
        )


@router.get(
    "/classes/{class_id}/mastery",
    response_model=list[ClassSkillMastery],
)
def class_mastery(
    class_id: str,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
) -> list[ClassSkillMastery]:
    _require_educator(principal)
    rows = class_mastery_overview(db, tenant=principal.tenant, class_id=class_id)
    return [
        ClassSkillMastery(
            skill_id=r.skill_id, student_id=r.student_id, mastery=r.mastery,
        )
        for r in rows
    ]


@router.get(
    "/classes/{class_id}/skills/{skill_id}/struggling_students",
    response_model=list[StrugglingStudent],
)
def class_struggling_students(
    class_id: str,
    skill_id: SkillId,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
    mastery_threshold: float = Query(0.7, ge=0.0, le=1.0),
) -> list[StrugglingStudent]:
    _require_educator(principal)
    rows = struggling_students_for_skill(
        db,
        tenant=principal.tenant,
        class_id=class_id,
        skill_id=skill_id,
        threshold=mastery_threshold,
    )
    return [
        StrugglingStudent(
            student_id=r.student_id,
            mastery=r.mastery,
            recent_error_count=r.recent_error_count,
        )
        for r in rows
    ]


@router.get(
    "/classes/{class_id}/students/{student_id}/attempts",
    response_model=list[AttemptRecord],
)
def class_student_attempts_endpoint(
    class_id: str,
    student_id: StudentId,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
    limit: int = Query(25, ge=1, le=100),
) -> list[AttemptRecord]:
    _require_educator(principal)
    attempts = class_student_attempts(
        db,
        tenant=principal.tenant,
        class_id=class_id,
        student_id=student_id,
        limit=limit,
    )
    return [
        AttemptRecord(
            attempt_id=a.id,
            student_id=a.student_id,
            skill_id=a.skill_id,
            item_id=a.item_id,
            submitted_answer=a.submitted_answer,
            expected_answer=a.expected_answer,
            is_correct=a.is_correct,
            evidence=a.evidence,
            created_at=a.created_at,
        )
        for a in attempts
    ]


@router.get(
    "/classes/{class_id}/intervention_drafts",
    response_model=list[InterventionDraftRecord],
)
def class_intervention_drafts_endpoint(
    class_id: str,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
) -> list[InterventionDraftRecord]:
    _require_educator(principal)
    drafts = class_intervention_drafts(
        db, tenant=principal.tenant, class_id=class_id,
    )
    out: list[InterventionDraftRecord] = []
    for d in drafts:
        plan = InterventionPlan(**json.loads(d.plan_json))
        out.append(
            InterventionDraftRecord(
                draft_id=d.id,
                teacher_id=d.teacher_id,
                class_id=d.class_id,
                target_skill=d.target_skill,
                plan=plan,
                created_at=d.created_at,
            )
        )
    return out


@router.get(
    "/classes/{class_id}/skills/{skill_id}/misconceptions",
    response_model=list[MisconceptionRecord],
)
def class_misconceptions(
    class_id: str,
    skill_id: SkillId,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
    limit: int = Query(10, ge=1, le=50),
) -> list[MisconceptionRecord]:
    _require_educator(principal)
    rows = misconception_signals(
        db,
        tenant=principal.tenant,
        class_id=class_id,
        skill_id=skill_id,
        limit=limit,
    )
    return [
        MisconceptionRecord(
            submitted_answer=r.submitted_answer,
            count=r.count,
            sample_evidence=r.sample_evidence,
        )
        for r in rows
    ]


@router.get(
    "/classes/{class_id}/feedback_drafts",
    response_model=list[FeedbackDraftRecord],
)
def class_feedback_drafts(
    class_id: str,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
    student_id: StudentId | None = Query(default=None),
) -> list[FeedbackDraftRecord]:
    _require_educator(principal)
    rows = list_feedback_drafts(
        db, tenant=principal.tenant, class_id=class_id, student_id=student_id,
    )
    return [
        FeedbackDraftRecord(
            draft_id=r.id,
            teacher_id=r.teacher_id,
            student_id=r.student_id,
            class_id=r.class_id,
            skill_id=r.skill_id,
            attempt_id=r.attempt_id,
            body=r.body,
            approved=r.approved,
            created_at=r.created_at,
            approved_at=r.approved_at,
        )
        for r in rows
    ]
