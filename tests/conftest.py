"""Shared test fixtures and helpers.

Eliminates duplication of FakeAgent, token installation, state reset,
stub drivers, and header/skill constants across test modules.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import Principal, clear_tokens, register_token
from app.callbacks import AUDIT, idempotency_clear
from app.db import reset_tables
from app.domain import CallContext, ToolCallRecord


# ----- Constants --------------------------------------------------------------

SKILL = "fractions.add_unlike_denominators"
SKILL_BASIC = "fractions.basic_concept"
SKILL_EQUIV = "fractions.equivalent"
SKILL_LCD = "fractions.lcd"
SKILL_ADD_LIKE = "fractions.add_like_denominators"
SKILL_SUB_UNLIKE = "fractions.subtract_unlike_denominators"
CLASS_ID = "math6-fractions"
ITEM_ID = "pi-fractions-unlike-1"

STUDENT_T1 = {"Authorization": "Bearer tok-student-t1"}
STUDENT_T1_ALT = {"Authorization": "Bearer tok-student-t1-alt"}
TEACHER_T1 = {"Authorization": "Bearer tok-teacher-t1"}
TEACHER_T2 = {"Authorization": "Bearer tok-teacher-t2"}
ADMIN_T1 = {"Authorization": "Bearer tok-admin-t1"}


# ----- Helpers ----------------------------------------------------------------


class FakeAgent:
    """Minimal stand-in for an ADK agent in tests that stub drive_agent."""

    def __init__(self, name: str) -> None:
        self.name = name


def install_tokens() -> None:
    """Register test bearer tokens for all roles."""
    clear_tokens()
    register_token(
        "tok-student-t1",
        Principal(tenant="t1", actor_role="student", user_id="s1"),
    )
    register_token(
        "tok-student-t1-alt",
        Principal(tenant="t1", actor_role="student", user_id="s2"),
    )
    register_token(
        "tok-teacher-t1",
        Principal(tenant="t1", actor_role="teacher", user_id="tch1"),
    )
    register_token(
        "tok-admin-t1",
        Principal(tenant="t1", actor_role="admin", user_id="a1"),
    )
    register_token(
        "tok-teacher-t2",
        Principal(tenant="t2", actor_role="teacher", user_id="tch2"),
    )


def ctx(role: str = "student", corr: str = "c1", user_id: str = "s1") -> CallContext:
    """Build a CallContext for unit tests."""
    return CallContext(tenant="t1", correlation_id=corr, actor_role=role, user_id=user_id)


def stub_drive(text: str, tool_records: list[dict] | None = None):
    """Return an async fake for ``drive_agent`` that returns fixed text."""
    async def _fake(agent, ctx, operation, prompt):
        recs = [ToolCallRecord(**r) for r in (tool_records or [])]
        return text, recs
    return _fake


def explanation_json(skill: str = SKILL) -> str:
    """Canned tutor explanation response."""
    return (
        f'{{"explanation": {{"skill_id": "{skill}", "body": "ok", '
        f'"citations": ["course:x"], "confidence": 0.7}}}}'
    )


def plan_json(skill: str = SKILL, draft_only: bool = True) -> str:
    """Canned educator plan response."""
    flag = str(draft_only).lower()
    return (
        f'{{"plan": {{"student_ids": ["s1"], "target_skill": "{skill}", '
        f'"activities": ["x"], "rationale": "y", "draft_only": {flag}}}}}'
    )


def tutor_body() -> dict:
    """Standard tutor /explain request body."""
    return {
        "student_id": "s1",
        "skill_id": SKILL,
        "learner_state": {"student_id": "s1", "skill_mastery": {SKILL: 0.4}},
    }


def publish_body() -> dict:
    """Standard educator /publish_intervention request body."""
    return {
        "class_id": CLASS_ID, "target_skill": SKILL,
        "student_signals": [{"student_id": "s1"}],
    }


def practice_body(answer: str = "7/12") -> dict:
    """Standard /practice/attempts request body."""
    return {
        "student_id": "s1",
        "class_id": CLASS_ID,
        "skill_id": SKILL,
        "item_id": ITEM_ID,
        "submitted_answer": answer,
    }


def import_course(client: TestClient, headers=None, corr: str = "import") -> None:
    """Import the mock course via the API."""
    headers = headers or TEACHER_T1
    r = client.post(
        "/lms/mock_import",
        json={"course_id": CLASS_ID},
        headers={**headers, "X-Correlation-Id": corr},
    )
    assert r.status_code == 200, r.text


# ----- Fixtures ---------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset DB, audit, idempotency, tokens, and agent singletons."""
    AUDIT.clear()
    idempotency_clear()
    reset_tables()
    install_tokens()
    main._tutor_agent = FakeAgent("tutor")
    main._educator_agent = FakeAgent("educator")
    yield
    AUDIT.clear()
    idempotency_clear()
    reset_tables()
    clear_tokens()
    main._tutor_agent = None
    main._educator_agent = None
