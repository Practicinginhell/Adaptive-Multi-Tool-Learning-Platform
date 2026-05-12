"""Pydantic request/response contracts for the API boundary.

Every input/output model inherits from ``StrictPayload`` which sets
``extra="forbid"`` — unknown fields in incoming JSON cause a 422.

These types are import-safe: nothing here imports an LLM SDK, a
framework router, or a database session.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domain import (
    Explanation,
    InterventionPlan,
    LearnerState,
    SkillId,
    StudentId,
    StudentSignal,
)


# ----- Base -------------------------------------------------------------------


class StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ----- Tutor ------------------------------------------------------------------


class TutorExplainInput(StrictPayload):
    student_id: StudentId
    skill_id: SkillId
    attempt: str | None = None
    learner_state: LearnerState


class TutorExplainOutput(StrictPayload):
    explanation: Explanation


# ----- Educator ---------------------------------------------------------------


class EducatorDraftInterventionInput(StrictPayload):
    class_id: str
    target_skill: SkillId
    student_signals: list[StudentSignal] = Field(default_factory=list)
    mastery_threshold: float = Field(default=0.7, ge=0.0, le=1.0)


class EducatorDraftInterventionOutput(StrictPayload):
    plan: InterventionPlan


# ----- LMS mock import --------------------------------------------------------


class MockImportRequest(StrictPayload):
    course_id: str = "math6-fractions"


class MockImportOutput(StrictPayload):
    course_id: str
    students: int
    materials: int
    practice_items: int


# ----- Practice ---------------------------------------------------------------


class PracticeAttemptInput(StrictPayload):
    student_id: StudentId
    class_id: str
    skill_id: SkillId
    item_id: str
    submitted_answer: str


class PracticeAttemptOutput(StrictPayload):
    attempt_id: int
    student_id: StudentId
    skill_id: SkillId
    item_id: str
    submitted_answer: str
    expected_answer: str
    is_correct: bool
    mastery: float
    evidence: str


class NextItemInput(StrictPayload):
    student_id: StudentId
    class_id: str


class NextItemOutput(StrictPayload):
    item_id: str
    skill_id: SkillId
    prompt: str
    reason: str


# ----- Feedback draft ---------------------------------------------------------


class FeedbackDraftInput(StrictPayload):
    student_id: StudentId
    class_id: str
    skill_id: SkillId
    attempt_id: int


class FeedbackDraftOutput(StrictPayload):
    draft_id: int
    student_id: StudentId
    skill_id: SkillId
    attempt_id: int
    body: str
    approved: bool


# ----- Gradebook write --------------------------------------------------------


class GradebookWriteInput(StrictPayload):
    class_id: str
    student_id: StudentId
    score: float = Field(ge=0.0, le=1.0)
    evidence: str


class GradebookWriteOutput(StrictPayload):
    gradebook_write_id: int
    class_id: str
    student_id: StudentId
    score: float
    written: bool


# ----- Teacher evidence read models -------------------------------------------


class ClassSkillMastery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: SkillId
    student_id: StudentId
    mastery: float


class StrugglingStudent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: StudentId
    mastery: float
    recent_error_count: int


class AttemptRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: int
    student_id: StudentId
    skill_id: SkillId
    item_id: str
    submitted_answer: str
    expected_answer: str
    is_correct: bool
    evidence: str
    created_at: datetime


class InterventionDraftRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: int
    teacher_id: str
    class_id: str
    target_skill: SkillId
    plan: InterventionPlan
    created_at: datetime


class MisconceptionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submitted_answer: str
    count: int
    sample_evidence: str


class FeedbackDraftRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: int
    teacher_id: str
    student_id: StudentId
    class_id: str
    skill_id: SkillId
    attempt_id: int
    body: str
    approved: bool
    created_at: datetime
    approved_at: datetime | None
