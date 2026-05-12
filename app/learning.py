"""Learning-loop services for the first pilot."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain import InterventionPlan, StudentSignal
from app.lms import LMSAdapter, MockLMSAdapter
from app.models import (
    ClassEnrollment,
    Classroom,
    FeedbackDraft,
    GradebookWrite,
    InterventionDraft,
    LearningMaterial,
    PracticeItem,
    Skill,
    SkillMastery,
    SkillPrerequisite,
    Student,
    StudentAttempt,
    utcnow,
)

PILOT_SKILL = "fractions.add_unlike_denominators"
DEFAULT_MASTERY = 0.5
MASTERY_CORRECT_DELTA = 0.15
MASTERY_INCORRECT_DELTA = -0.05
PREREQ_READY_THRESHOLD = 0.7
SKILL_DONE_THRESHOLD = 0.95


@dataclass(frozen=True)
class ImportSummary:
    course_id: str
    students: int
    materials: int
    practice_items: int


@dataclass(frozen=True)
class AttemptResult:
    attempt_id: int
    student_id: str
    skill_id: str
    item_id: str
    submitted_answer: str
    expected_answer: str
    is_correct: bool
    mastery: float
    evidence: str


def import_mock_course(
    db: Session,
    *,
    tenant: str,
    course_id: str,
    adapter: LMSAdapter | None = None,
) -> ImportSummary:
    adapter = adapter or MockLMSAdapter()
    course = next((c for c in adapter.list_courses() if c.course_id == course_id), None)
    if course is None:
        raise ValueError(f"unknown mock course: {course_id}")

    _upsert_classroom(
        db,
        tenant=tenant,
        class_id=course.course_id,
        title=course.title,
        subject=course.subject,
        grade_band=course.grade_band,
    )
    for skill in adapter.get_skills(course_id):
        _upsert_skill(
            db,
            tenant=tenant,
            skill_id=skill.skill_id,
            title=skill.title,
            grade_band=course.grade_band,
        )
    for edge in adapter.get_skill_graph(course_id):
        _upsert_prerequisite(
            db,
            tenant=tenant,
            skill_id=edge.skill_id,
            prereq_skill_id=edge.prereq_skill_id,
        )

    students = adapter.list_roster(course_id)
    for student in students:
        _upsert_student(
            db,
            tenant=tenant,
            student_id=student.student_id,
            display_name=student.display_name,
        )
        _upsert_enrollment(
            db,
            tenant=tenant,
            class_id=course.course_id,
            student_id=student.student_id,
        )

    materials = adapter.get_course_materials(course_id)
    for material in materials:
        _upsert_material(
            db,
            tenant=tenant,
            material_id=material.material_id,
            skill_id=material.skill_id,
            title=material.title,
            snippet=material.snippet,
            source=material.source,
        )

    items = adapter.get_practice_items(course_id)
    for item in items:
        _upsert_practice_item(
            db,
            tenant=tenant,
            item_id=item.item_id,
            skill_id=item.skill_id,
            prompt=item.prompt,
            expected_answer=item.expected_answer,
        )

    db.commit()
    return ImportSummary(
        course_id=course.course_id,
        students=len(students),
        materials=len(materials),
        practice_items=len(items),
    )


def submit_attempt(
    db: Session,
    *,
    tenant: str,
    student_id: str,
    class_id: str,
    skill_id: str,
    item_id: str,
    submitted_answer: str,
) -> AttemptResult:
    if not _is_enrolled(db, tenant=tenant, class_id=class_id, student_id=student_id):
        raise ValueError(f"student {student_id} is not enrolled in class {class_id}")

    item = _practice_item(db, tenant=tenant, item_id=item_id)
    if item is None:
        raise ValueError(f"unknown practice item: {item_id}")
    if item.skill_id != skill_id:
        raise ValueError(f"practice item {item_id} does not belong to skill {skill_id}")

    is_correct = _answers_match(submitted_answer, item.expected_answer)
    evidence = _attempt_evidence(submitted_answer, item.expected_answer, is_correct)
    mastery = _update_mastery(
        db,
        tenant=tenant,
        student_id=student_id,
        skill_id=skill_id,
        is_correct=is_correct,
    )

    attempt = StudentAttempt(
        tenant=tenant,
        student_id=student_id,
        class_id=class_id,
        skill_id=skill_id,
        item_id=item_id,
        submitted_answer=submitted_answer,
        expected_answer=item.expected_answer,
        is_correct=is_correct,
        evidence=evidence,
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)

    return AttemptResult(
        attempt_id=attempt.id,
        student_id=student_id,
        skill_id=skill_id,
        item_id=item_id,
        submitted_answer=submitted_answer,
        expected_answer=item.expected_answer,
        is_correct=is_correct,
        mastery=mastery,
        evidence=evidence,
    )


def student_signals_for_intervention(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    skill_id: str,
    threshold: float = 0.7,
) -> list[StudentSignal]:
    rows = db.execute(
        select(ClassEnrollment.student_id)
        .where(ClassEnrollment.tenant == tenant)
        .where(ClassEnrollment.class_id == class_id)
    ).all()
    signals: list[StudentSignal] = []
    for (student_id,) in rows:
        mastery_row = _mastery_row(
            db, tenant=tenant, student_id=student_id, skill_id=skill_id,
        )
        mastery = mastery_row.mastery if mastery_row else DEFAULT_MASTERY
        recent_errors = recent_failed_attempts(
            db,
            tenant=tenant,
            class_id=class_id,
            student_id=student_id,
            skill_id=skill_id,
            limit=3,
        )
        if mastery_row is None and not recent_errors:
            continue
        if mastery < threshold or recent_errors:
            signals.append(
                StudentSignal(
                    student_id=student_id,
                    mastery=mastery,
                    recent_errors=[a.submitted_answer for a in recent_errors],
                    evidence=[a.evidence for a in recent_errors],
                )
            )
    return signals


def latest_mastery(
    db: Session, *, tenant: str, student_id: str, skill_id: str,
) -> float:
    mastery = _mastery_row(db, tenant=tenant, student_id=student_id, skill_id=skill_id)
    return mastery.mastery if mastery else DEFAULT_MASTERY


def _mastery_row(
    db: Session, *, tenant: str, student_id: str, skill_id: str,
) -> SkillMastery | None:
    return db.scalar(
        select(SkillMastery)
        .where(SkillMastery.tenant == tenant)
        .where(SkillMastery.student_id == student_id)
        .where(SkillMastery.skill_id == skill_id)
    )


def recent_failed_attempts(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    student_id: str,
    skill_id: str,
    limit: int,
) -> list[StudentAttempt]:
    return list(
        db.scalars(
            select(StudentAttempt)
            .where(StudentAttempt.tenant == tenant)
            .where(StudentAttempt.class_id == class_id)
            .where(StudentAttempt.student_id == student_id)
            .where(StudentAttempt.skill_id == skill_id)
            .where(StudentAttempt.is_correct.is_(False))
            .order_by(StudentAttempt.created_at.desc())
            .limit(limit)
        )
    )


@dataclass(frozen=True)
class ClassMasteryRow:
    student_id: str
    skill_id: str
    mastery: float


@dataclass(frozen=True)
class StrugglingStudentRow:
    student_id: str
    mastery: float
    recent_error_count: int


def class_mastery_overview(
    db: Session, *, tenant: str, class_id: str,
) -> list[ClassMasteryRow]:
    enrolled = [
        sid for (sid,) in db.execute(
            select(ClassEnrollment.student_id)
            .where(ClassEnrollment.tenant == tenant)
            .where(ClassEnrollment.class_id == class_id)
        ).all()
    ]
    if not enrolled:
        return []
    mastery_rows = db.scalars(
        select(SkillMastery)
        .where(SkillMastery.tenant == tenant)
        .where(SkillMastery.student_id.in_(enrolled))
        .order_by(SkillMastery.student_id, SkillMastery.skill_id)
    ).all()
    return [
        ClassMasteryRow(
            student_id=row.student_id,
            skill_id=row.skill_id,
            mastery=row.mastery,
        )
        for row in mastery_rows
    ]


def struggling_students_for_skill(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    skill_id: str,
    threshold: float = 0.7,
) -> list[StrugglingStudentRow]:
    rows = db.execute(
        select(ClassEnrollment.student_id)
        .where(ClassEnrollment.tenant == tenant)
        .where(ClassEnrollment.class_id == class_id)
    ).all()
    result: list[StrugglingStudentRow] = []
    for (student_id,) in rows:
        mastery_row = _mastery_row(
            db, tenant=tenant, student_id=student_id, skill_id=skill_id,
        )
        mastery = mastery_row.mastery if mastery_row else DEFAULT_MASTERY
        errors = recent_failed_attempts(
            db,
            tenant=tenant,
            class_id=class_id,
            student_id=student_id,
            skill_id=skill_id,
            limit=3,
        )
        if mastery_row is None and not errors:
            continue
        if mastery < threshold or errors:
            result.append(
                StrugglingStudentRow(
                    student_id=student_id,
                    mastery=mastery,
                    recent_error_count=len(errors),
                )
            )
    return result


def class_student_attempts(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    student_id: str,
    limit: int = 25,
) -> list[StudentAttempt]:
    return list(
        db.scalars(
            select(StudentAttempt)
            .where(StudentAttempt.tenant == tenant)
            .where(StudentAttempt.class_id == class_id)
            .where(StudentAttempt.student_id == student_id)
            .order_by(StudentAttempt.created_at.desc())
            .limit(limit)
        )
    )


def class_intervention_drafts(
    db: Session, *, tenant: str, class_id: str,
) -> list[InterventionDraft]:
    return list(
        db.scalars(
            select(InterventionDraft)
            .where(InterventionDraft.tenant == tenant)
            .where(InterventionDraft.class_id == class_id)
            .order_by(InterventionDraft.created_at.desc())
        )
    )


def store_intervention_draft(
    db: Session,
    *,
    tenant: str,
    teacher_id: str,
    class_id: str,
    target_skill: str,
    plan: InterventionPlan,
) -> int:
    draft = InterventionDraft(
        tenant=tenant,
        teacher_id=teacher_id,
        class_id=class_id,
        target_skill=target_skill,
        plan_json=json.dumps(plan.model_dump()),
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft.id


# ----- Adaptive next-item selection ------------------------------------------


@dataclass(frozen=True)
class NextItemChoice:
    item: PracticeItem
    skill_id: str
    reason: str  # "ready_to_practice" or "prerequisite_gap:<skill_id>"


def next_practice_item(
    db: Session, *, tenant: str, class_id: str, student_id: str,
) -> NextItemChoice | None:
    """Choose the next practice item for a student.

    Rules:
    - Consider every skill that has at least one practice item in this tenant.
    - Compute the student's mastery per skill (default 0.5 if no row yet).
    - A skill is "ready" iff every prerequisite has mastery >= READY_THRESHOLD.
    - Prefer the lowest-mastery ready skill that the student has not mastered
      (mastery < DONE_THRESHOLD).
    - If no skill is ready (because a prerequisite is unmet), fall back to the
      lowest-mastery unmet prerequisite that itself has items.
    """
    if not _is_enrolled(db, tenant=tenant, class_id=class_id, student_id=student_id):
        raise ValueError(
            f"student {student_id} is not enrolled in class {class_id}"
        )

    skills_with_items = [
        sid for (sid,) in db.execute(
            select(PracticeItem.skill_id)
            .where(PracticeItem.tenant == tenant)
            .group_by(PracticeItem.skill_id)
        ).all()
    ]
    if not skills_with_items:
        return None

    mastery_map = {
        row.skill_id: row.mastery
        for row in db.scalars(
            select(SkillMastery)
            .where(SkillMastery.tenant == tenant)
            .where(SkillMastery.student_id == student_id)
        ).all()
    }
    prereqs_by_skill: dict[str, list[str]] = {}
    for row in db.scalars(
        select(SkillPrerequisite).where(SkillPrerequisite.tenant == tenant)
    ).all():
        prereqs_by_skill.setdefault(row.skill_id, []).append(row.prereq_skill_id)

    def _mastery(skill: str) -> float:
        return mastery_map.get(skill, DEFAULT_MASTERY)

    ready_candidates: list[tuple[float, str]] = []
    gap_candidates: list[tuple[float, str, str]] = []  # (mastery, prereq, child)
    for skill in skills_with_items:
        if _mastery(skill) >= SKILL_DONE_THRESHOLD:
            continue
        unmet = [
            p for p in prereqs_by_skill.get(skill, [])
            if _mastery(p) < PREREQ_READY_THRESHOLD
        ]
        if not unmet:
            ready_candidates.append((_mastery(skill), skill))
        else:
            for prereq in unmet:
                if prereq in skills_with_items:
                    gap_candidates.append((_mastery(prereq), prereq, skill))

    if ready_candidates:
        ready_candidates.sort(key=lambda r: (r[0], r[1]))
        chosen_skill = ready_candidates[0][1]
        reason = "ready_to_practice"
    elif gap_candidates:
        gap_candidates.sort(key=lambda r: (r[0], r[1]))
        chosen_skill = gap_candidates[0][1]
        reason = f"prerequisite_gap:{gap_candidates[0][2]}"
    else:
        return None

    item = _pick_item_for_skill(
        db,
        tenant=tenant,
        student_id=student_id,
        skill_id=chosen_skill,
    )
    if item is None:
        return None
    return NextItemChoice(item=item, skill_id=chosen_skill, reason=reason)


def _pick_item_for_skill(
    db: Session, *, tenant: str, student_id: str, skill_id: str,
) -> PracticeItem | None:
    """Prefer items the student has never attempted; fall back to the oldest attempted."""
    items = list(
        db.scalars(
            select(PracticeItem)
            .where(PracticeItem.tenant == tenant)
            .where(PracticeItem.skill_id == skill_id)
            .order_by(PracticeItem.id.asc())
        )
    )
    if not items:
        return None
    last_seen: dict[str, datetime] = {}
    for row in db.execute(
        select(StudentAttempt.item_id, func.max(StudentAttempt.created_at))
        .where(StudentAttempt.tenant == tenant)
        .where(StudentAttempt.student_id == student_id)
        .where(StudentAttempt.skill_id == skill_id)
        .group_by(StudentAttempt.item_id)
    ).all():
        last_seen[row[0]] = row[1]
    fresh = [it for it in items if it.item_id not in last_seen]
    if fresh:
        return fresh[0]
    items.sort(key=lambda it: last_seen.get(it.item_id) or datetime.min.replace(tzinfo=timezone.utc))
    return items[0]


# ----- Misconception aggregation ---------------------------------------------


@dataclass(frozen=True)
class MisconceptionSignal:
    submitted_answer: str
    count: int
    sample_evidence: str


def misconception_signals(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    skill_id: str,
    limit: int = 10,
) -> list[MisconceptionSignal]:
    rows = db.execute(
        select(
            StudentAttempt.submitted_answer,
            func.count().label("c"),
            func.min(StudentAttempt.evidence).label("evidence"),
        )
        .where(StudentAttempt.tenant == tenant)
        .where(StudentAttempt.class_id == class_id)
        .where(StudentAttempt.skill_id == skill_id)
        .where(StudentAttempt.is_correct.is_(False))
        .group_by(StudentAttempt.submitted_answer)
        .order_by(func.count().desc(), StudentAttempt.submitted_answer.asc())
        .limit(limit)
    ).all()
    return [
        MisconceptionSignal(
            submitted_answer=row.submitted_answer,
            count=row.c,
            sample_evidence=row.evidence,
        )
        for row in rows
    ]


# ----- Feedback drafts -------------------------------------------------------


def get_attempt(db: Session, *, tenant: str, attempt_id: int) -> StudentAttempt | None:
    return db.scalar(
        select(StudentAttempt)
        .where(StudentAttempt.tenant == tenant)
        .where(StudentAttempt.id == attempt_id)
    )


def store_feedback_draft(
    db: Session,
    *,
    tenant: str,
    teacher_id: str,
    student_id: str,
    class_id: str,
    skill_id: str,
    attempt_id: int,
    body: str,
) -> int:
    draft = FeedbackDraft(
        tenant=tenant,
        teacher_id=teacher_id,
        student_id=student_id,
        class_id=class_id,
        skill_id=skill_id,
        attempt_id=attempt_id,
        body=body,
        approved=False,
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft.id


def get_feedback_draft(
    db: Session, *, tenant: str, draft_id: int,
) -> FeedbackDraft | None:
    return db.scalar(
        select(FeedbackDraft)
        .where(FeedbackDraft.tenant == tenant)
        .where(FeedbackDraft.id == draft_id)
    )


def approve_feedback_draft(
    db: Session, *, tenant: str, draft_id: int,
) -> FeedbackDraft:
    draft = get_feedback_draft(db, tenant=tenant, draft_id=draft_id)
    if draft is None:
        raise ValueError(f"unknown feedback draft: {draft_id}")
    if draft.approved:
        return draft
    draft.approved = True
    draft.approved_at = utcnow()
    db.commit()
    db.refresh(draft)
    return draft


def list_feedback_drafts(
    db: Session, *, tenant: str, class_id: str, student_id: str | None = None,
) -> list[FeedbackDraft]:
    stmt = (
        select(FeedbackDraft)
        .where(FeedbackDraft.tenant == tenant)
        .where(FeedbackDraft.class_id == class_id)
        .order_by(FeedbackDraft.created_at.desc())
    )
    if student_id is not None:
        stmt = stmt.where(FeedbackDraft.student_id == student_id)
    return list(db.scalars(stmt))


# ----- Gradebook write-back --------------------------------------------------


def record_gradebook_write(
    db: Session,
    *,
    tenant: str,
    teacher_id: str,
    class_id: str,
    student_id: str,
    score: float,
    evidence: str,
    response: dict,
) -> int:
    row = GradebookWrite(
        tenant=tenant,
        teacher_id=teacher_id,
        class_id=class_id,
        student_id=student_id,
        score=score,
        evidence=evidence,
        response_json=json.dumps(response),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row.id


def _answers_match(submitted: str, expected: str) -> bool:
    try:
        return Fraction(submitted.strip()) == Fraction(expected.strip())
    except (ValueError, ZeroDivisionError):
        return submitted.strip().lower() == expected.strip().lower()


def _attempt_evidence(submitted: str, expected: str, is_correct: bool) -> str:
    if is_correct:
        return f"Submitted {submitted!r}, matching expected answer {expected!r}."
    return f"Submitted {submitted!r}; expected {expected!r}."


def _update_mastery(
    db: Session,
    *,
    tenant: str,
    student_id: str,
    skill_id: str,
    is_correct: bool,
) -> float:
    row = db.scalar(
        select(SkillMastery)
        .where(SkillMastery.tenant == tenant)
        .where(SkillMastery.student_id == student_id)
        .where(SkillMastery.skill_id == skill_id)
    )
    current = row.mastery if row else DEFAULT_MASTERY
    delta = MASTERY_CORRECT_DELTA if is_correct else MASTERY_INCORRECT_DELTA
    updated = max(0.0, min(1.0, current + delta))
    if row is None:
        row = SkillMastery(
            tenant=tenant,
            student_id=student_id,
            skill_id=skill_id,
            mastery=updated,
        )
        db.add(row)
    else:
        row.mastery = updated
        row.updated_at = utcnow()
    db.flush()
    return updated


def _is_enrolled(db: Session, *, tenant: str, class_id: str, student_id: str) -> bool:
    return db.scalar(
        select(ClassEnrollment)
        .where(ClassEnrollment.tenant == tenant)
        .where(ClassEnrollment.class_id == class_id)
        .where(ClassEnrollment.student_id == student_id)
    ) is not None


def _practice_item(db: Session, *, tenant: str, item_id: str) -> PracticeItem | None:
    return db.scalar(
        select(PracticeItem)
        .where(PracticeItem.tenant == tenant)
        .where(PracticeItem.item_id == item_id)
    )


def _upsert_student(
    db: Session, *, tenant: str, student_id: str, display_name: str,
) -> None:
    student = db.scalar(
        select(Student)
        .where(Student.tenant == tenant)
        .where(Student.student_id == student_id)
    )
    if student is None:
        db.add(Student(tenant=tenant, student_id=student_id, display_name=display_name))
    else:
        student.display_name = display_name


def _upsert_classroom(
    db: Session,
    *,
    tenant: str,
    class_id: str,
    title: str,
    subject: str,
    grade_band: str,
) -> None:
    classroom = db.scalar(
        select(Classroom)
        .where(Classroom.tenant == tenant)
        .where(Classroom.class_id == class_id)
    )
    if classroom is None:
        db.add(
            Classroom(
                tenant=tenant,
                class_id=class_id,
                title=title,
                subject=subject,
                grade_band=grade_band,
            )
        )
    else:
        classroom.title = title
        classroom.subject = subject
        classroom.grade_band = grade_band


def _upsert_enrollment(
    db: Session, *, tenant: str, class_id: str, student_id: str,
) -> None:
    enrollment = db.scalar(
        select(ClassEnrollment)
        .where(ClassEnrollment.tenant == tenant)
        .where(ClassEnrollment.class_id == class_id)
        .where(ClassEnrollment.student_id == student_id)
    )
    if enrollment is None:
        db.add(
            ClassEnrollment(
                tenant=tenant, class_id=class_id, student_id=student_id,
            )
        )


def _upsert_skill(
    db: Session,
    *,
    tenant: str,
    skill_id: str,
    title: str,
    grade_band: str,
) -> None:
    skill = db.scalar(
        select(Skill)
        .where(Skill.tenant == tenant)
        .where(Skill.skill_id == skill_id)
    )
    if skill is None:
        db.add(
            Skill(
                tenant=tenant,
                skill_id=skill_id,
                title=title,
                grade_band=grade_band,
            )
        )
    else:
        skill.title = title
        skill.grade_band = grade_band


def _upsert_prerequisite(
    db: Session, *, tenant: str, skill_id: str, prereq_skill_id: str,
) -> None:
    existing = db.scalar(
        select(SkillPrerequisite)
        .where(SkillPrerequisite.tenant == tenant)
        .where(SkillPrerequisite.skill_id == skill_id)
        .where(SkillPrerequisite.prereq_skill_id == prereq_skill_id)
    )
    if existing is None:
        db.add(
            SkillPrerequisite(
                tenant=tenant,
                skill_id=skill_id,
                prereq_skill_id=prereq_skill_id,
            )
        )


def _upsert_material(
    db: Session,
    *,
    tenant: str,
    material_id: str,
    skill_id: str,
    title: str,
    snippet: str,
    source: str,
) -> None:
    material = db.scalar(
        select(LearningMaterial)
        .where(LearningMaterial.tenant == tenant)
        .where(LearningMaterial.material_id == material_id)
    )
    if material is None:
        db.add(
            LearningMaterial(
                tenant=tenant,
                material_id=material_id,
                skill_id=skill_id,
                title=title,
                snippet=snippet,
                source=source,
            )
        )
    else:
        material.skill_id = skill_id
        material.title = title
        material.snippet = snippet
        material.source = source


def _upsert_practice_item(
    db: Session,
    *,
    tenant: str,
    item_id: str,
    skill_id: str,
    prompt: str,
    expected_answer: str,
) -> None:
    item = db.scalar(
        select(PracticeItem)
        .where(PracticeItem.tenant == tenant)
        .where(PracticeItem.item_id == item_id)
    )
    if item is None:
        db.add(
            PracticeItem(
                tenant=tenant,
                item_id=item_id,
                skill_id=skill_id,
                prompt=prompt,
                expected_answer=expected_answer,
            )
        )
    else:
        item.skill_id = skill_id
        item.prompt = prompt
        item.expected_answer = expected_answer
