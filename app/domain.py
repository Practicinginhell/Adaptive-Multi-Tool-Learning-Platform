"""Plain Pydantic domain types.

Rule: nothing here imports an LLM SDK, an LMS SDK, or a framework. Whatever
ships over A2A later must be expressible as these types.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

TenantId = str
StudentId = str
SkillId = str
CorrelationId = str
ActorRole = Literal["student", "teacher", "admin"]


class CallContext(BaseModel):
    tenant: TenantId
    correlation_id: CorrelationId
    actor_role: ActorRole
    user_id: str


class StudentSignal(BaseModel):
    student_id: StudentId
    mastery: float | None = Field(default=None, ge=0.0, le=1.0)
    recent_errors: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class LearnerState(BaseModel):
    student_id: StudentId
    skill_mastery: dict[SkillId, float] = Field(default_factory=dict)
    open_misconceptions: list[str] = Field(default_factory=list)


class Material(BaseModel):
    title: str
    snippet: str
    source: str


class Explanation(BaseModel):
    skill_id: SkillId
    body: str
    citations: list[str]
    confidence: float = Field(ge=0.0, le=1.0)


class InterventionPlan(BaseModel):
    student_ids: list[StudentId]
    target_skill: SkillId
    activities: list[str]
    rationale: str
    draft_only: bool = True


class ToolCallRecord(BaseModel):
    name: str
    args: dict[str, Any]
    result_summary: str


class AuditEntry(BaseModel):
    tenant: TenantId
    correlation_id: CorrelationId
    agent: str
    operation: str
    tool_calls: list[ToolCallRecord]
    ok: bool
    error: str | None
    started_at: datetime
    finished_at: datetime
