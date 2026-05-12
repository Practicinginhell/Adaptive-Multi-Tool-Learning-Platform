"""Tests for MVP-completion additions:

- expanded multi-skill corpus + DB-backed prerequisite graph,
- adaptive `/practice/next_item` with ready vs prerequisite-gap branches,
- misconception aggregation read endpoint,
- per-student feedback drafts (create + approve) with tutor-agent path stubbed,
- gradebook write-back through the LMS adapter, teacher-approval gated.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import driver, main
from app.db import SessionLocal
from app.models import (
    FeedbackDraft,
    GradebookWrite,
    PracticeItem,
    SkillMastery,
    SkillPrerequisite,
)

from tests.conftest import (
    ADMIN_T1,
    CLASS_ID,
    ITEM_ID,
    SKILL,
    SKILL_ADD_LIKE,
    SKILL_BASIC,
    SKILL_EQUIV,
    SKILL_LCD,
    STUDENT_T1,
    STUDENT_T1_ALT,
    TEACHER_T1,
    TEACHER_T2,
    import_course,
)

SKILL_ADD_UNLIKE = SKILL
ITEM_ADD_UNLIKE = ITEM_ID


def _set_mastery(student_id: str, skill_id: str, value: float, tenant: str = "t1") -> None:
    with SessionLocal() as db:
        row = db.scalar(
            select(SkillMastery)
            .where(SkillMastery.tenant == tenant)
            .where(SkillMastery.student_id == student_id)
            .where(SkillMastery.skill_id == skill_id)
        )
        if row is None:
            db.add(SkillMastery(
                tenant=tenant, student_id=student_id,
                skill_id=skill_id, mastery=value,
            ))
        else:
            row.mastery = value
        db.commit()


# ----- Corpus expansion ------------------------------------------------------


def test_import_seeds_full_skill_graph():
    client = TestClient(main.app)
    import_course(client)
    with SessionLocal() as db:
        prereqs = db.scalars(select(SkillPrerequisite)).all()
        items = db.scalars(select(PracticeItem)).all()
    # 6 edges, 6 skills × 2 items
    assert len(prereqs) == 6
    assert len(items) == 12
    pairs = {(p.skill_id, p.prereq_skill_id) for p in prereqs}
    assert (SKILL_ADD_UNLIKE, SKILL_LCD) in pairs
    assert (SKILL_ADD_UNLIKE, SKILL_EQUIV) in pairs
    assert (SKILL_EQUIV, SKILL_BASIC) in pairs


# ----- Adaptive next-item ----------------------------------------------------


def test_next_item_picks_lowest_mastery_ready_skill():
    client = TestClient(main.app)
    import_course(client)
    # s1: basic and add_like are easy (≥ ready threshold); equivalent is low.
    # All prerequisites of equivalent are met → equivalent should be picked.
    _set_mastery("s1", SKILL_BASIC, 0.9)
    _set_mastery("s1", SKILL_ADD_LIKE, 0.9)
    _set_mastery("s1", SKILL_EQUIV, 0.4)
    _set_mastery("s1", SKILL_LCD, 0.85)

    r = client.post(
        "/practice/next_item",
        json={"student_id": "s1", "class_id": CLASS_ID},
        headers={**STUDENT_T1, "X-Correlation-Id": "nx1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["skill_id"] == SKILL_EQUIV
    assert body["reason"] == "ready_to_practice"


def test_next_item_falls_back_to_unmet_prerequisite():
    """When no reachable skill is ready, fall back to an unmet prerequisite.

    We restrict the available practice items to `add_unlike` and
    `subtract_unlike` so the only skill the student has not yet mastered
    (subtract_unlike) has an unmet prereq (add_unlike) — and add_unlike
    itself has prereqs that aren't in the item set, so it can't be a ready
    candidate either.
    """
    client = TestClient(main.app)
    import_course(client)
    with SessionLocal() as db:
        db.execute(
            delete(PracticeItem)
            .where(PracticeItem.skill_id.notin_(
                [SKILL_ADD_UNLIKE, "fractions.subtract_unlike_denominators"]
            ))
        )
        db.commit()

    r = client.post(
        "/practice/next_item",
        json={"student_id": "s1", "class_id": CLASS_ID},
        headers={**STUDENT_T1, "X-Correlation-Id": "nx2"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["skill_id"] == SKILL_ADD_UNLIKE
    assert body["reason"] == "prerequisite_gap:fractions.subtract_unlike_denominators"


def test_next_item_blocks_other_student():
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/practice/next_item",
        json={"student_id": "s2", "class_id": CLASS_ID},
        headers={**STUDENT_T1, "X-Correlation-Id": "nx3"},
    )
    assert r.status_code == 403


def test_next_item_blocks_teacher():
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/practice/next_item",
        json={"student_id": "tch1", "class_id": CLASS_ID},
        headers={**TEACHER_T1, "X-Correlation-Id": "nx4"},
    )
    assert r.status_code == 403


# ----- Misconception aggregation --------------------------------------------


def test_misconceptions_group_failed_attempts():
    client = TestClient(main.app)
    import_course(client)
    # Two wrong attempts with same answer + one with a different wrong answer.
    for _ in range(2):
        r = client.post(
            "/practice/attempts",
            json={
                "student_id": "s1", "class_id": CLASS_ID,
                "skill_id": SKILL_ADD_UNLIKE, "item_id": ITEM_ADD_UNLIKE,
                "submitted_answer": "2/7",
            },
            headers={**STUDENT_T1, "X-Correlation-Id": "miscount"},
        )
        assert r.status_code == 200
    r3 = client.post(
        "/practice/attempts",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "item_id": ITEM_ADD_UNLIKE,
            "submitted_answer": "1/12",
        },
        headers={**STUDENT_T1, "X-Correlation-Id": "miscount2"},
    )
    assert r3.status_code == 200

    r = client.get(
        f"/classes/{CLASS_ID}/skills/{SKILL_ADD_UNLIKE}/misconceptions",
        headers=TEACHER_T1,
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert rows[0]["submitted_answer"] == "2/7"
    assert rows[0]["count"] == 2
    answers = {row["submitted_answer"] for row in rows}
    assert "1/12" in answers


def test_misconceptions_requires_educator():
    client = TestClient(main.app)
    import_course(client)
    r = client.get(
        f"/classes/{CLASS_ID}/skills/{SKILL_ADD_UNLIKE}/misconceptions",
        headers=STUDENT_T1,
    )
    assert r.status_code == 403


def test_misconceptions_is_tenant_scoped():
    client = TestClient(main.app)
    import_course(client)  # seeds tenant t1
    # A teacher from a different tenant should see no rows (no data yet).
    r = client.get(
        f"/classes/{CLASS_ID}/skills/{SKILL_ADD_UNLIKE}/misconceptions",
        headers=TEACHER_T2,
    )
    assert r.status_code == 200
    assert r.json() == []


# ----- Feedback drafts -------------------------------------------------------


def _feedback_explanation_json() -> str:
    return (
        f'{{"explanation": {{"skill_id": "{SKILL_ADD_UNLIKE}", '
        '"body": "You used the wrong common denominator. Try finding the LCD first.", '
        '"citations": ["course:math6/unit3/lesson2"], "confidence": 0.8}}'
    )


def _stub_drive_returning(text: str):
    async def _fake(agent, ctx, operation, prompt):
        return text, []
    return _fake


def test_feedback_draft_creates_unapproved_draft(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent", _stub_drive_returning(_feedback_explanation_json()),
    )
    client = TestClient(main.app)
    import_course(client)
    # Generate one failed attempt that the draft will hang off.
    r_att = client.post(
        "/practice/attempts",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "item_id": ITEM_ADD_UNLIKE,
            "submitted_answer": "2/7",
        },
        headers={**STUDENT_T1, "X-Correlation-Id": "att-fb"},
    )
    assert r_att.status_code == 200
    attempt_id = r_att.json()["attempt_id"]

    r = client.post(
        "/educator/feedback_draft",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "attempt_id": attempt_id,
        },
        headers={**TEACHER_T1, "X-Correlation-Id": "fb1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["approved"] is False
    assert "LCD" in body["body"]
    with SessionLocal() as db:
        drafts = db.scalars(select(FeedbackDraft)).all()
        assert len(drafts) == 1
        assert drafts[0].teacher_id == "tch1"


def test_feedback_draft_rejects_mismatched_attempt(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent", _stub_drive_returning(_feedback_explanation_json()),
    )
    client = TestClient(main.app)
    import_course(client)
    # s2 attempt, but the draft request claims student_id=s1 → mismatch.
    r_att = client.post(
        "/practice/attempts",
        json={
            "student_id": "s2", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "item_id": ITEM_ADD_UNLIKE,
            "submitted_answer": "2/7",
        },
        headers={**STUDENT_T1_ALT, "X-Correlation-Id": "att-mismatch"},
    )
    assert r_att.status_code == 200
    attempt_id = r_att.json()["attempt_id"]

    r = client.post(
        "/educator/feedback_draft",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "attempt_id": attempt_id,
        },
        headers={**TEACHER_T1, "X-Correlation-Id": "fb-mismatch"},
    )
    assert r.status_code == 400


def test_feedback_draft_blocks_student(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent", _stub_drive_returning(_feedback_explanation_json()),
    )
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/educator/feedback_draft",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "attempt_id": 1,
        },
        headers={**STUDENT_T1, "X-Correlation-Id": "fb-deny"},
    )
    assert r.status_code == 403


def test_feedback_approval_flips_flag(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent", _stub_drive_returning(_feedback_explanation_json()),
    )
    client = TestClient(main.app)
    import_course(client)
    r_att = client.post(
        "/practice/attempts",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "item_id": ITEM_ADD_UNLIKE,
            "submitted_answer": "2/7",
        },
        headers={**STUDENT_T1, "X-Correlation-Id": "att-app"},
    )
    attempt_id = r_att.json()["attempt_id"]
    r_draft = client.post(
        "/educator/feedback_draft",
        json={
            "student_id": "s1", "class_id": CLASS_ID,
            "skill_id": SKILL_ADD_UNLIKE, "attempt_id": attempt_id,
        },
        headers={**TEACHER_T1, "X-Correlation-Id": "fb-app-create"},
    )
    draft_id = r_draft.json()["draft_id"]

    r = client.post(
        f"/educator/feedback_draft/{draft_id}/approve",
        headers={**TEACHER_T1, "X-Correlation-Id": "fb-app-approve"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["approved"] is True
    assert body["approved_at"] is not None


def test_feedback_approval_requires_teacher():
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/educator/feedback_draft/999/approve",
        headers={**ADMIN_T1, "X-Correlation-Id": "fb-admin-deny"},
    )
    # admin is not in WRITE_OPERATIONS allow-list → 403
    assert r.status_code == 403


# ----- Gradebook write-back --------------------------------------------------


def test_gradebook_write_records_and_audits():
    from app.callbacks import AUDIT

    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/educator/gradebook_write",
        json={
            "class_id": CLASS_ID,
            "student_id": "s1",
            "score": 0.85,
            "evidence": "Hit 5/6 on the add_unlike set; recommend graduation.",
        },
        headers={**TEACHER_T1, "X-Correlation-Id": "gb1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] is True
    assert body["score"] == 0.85
    with SessionLocal() as db:
        rows = db.scalars(select(GradebookWrite)).all()
        assert len(rows) == 1
        assert rows[0].teacher_id == "tch1"

    audits = AUDIT.for_correlation("gb1")
    assert len(audits) == 1
    assert audits[0].ok is True
    assert audits[0].operation == "write_gradebook"
    assert {tc.name for tc in audits[0].tool_calls} == {"write_gradebook_entry"}


def test_gradebook_write_blocks_student():
    from app.callbacks import AUDIT

    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/educator/gradebook_write",
        json={
            "class_id": CLASS_ID, "student_id": "s1",
            "score": 0.9, "evidence": "x",
        },
        headers={**STUDENT_T1, "X-Correlation-Id": "gb-deny"},
    )
    assert r.status_code == 403
    audits = AUDIT.for_correlation("gb-deny")
    assert len(audits) == 1
    assert audits[0].ok is False


def test_gradebook_write_blocks_admin():
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/educator/gradebook_write",
        json={
            "class_id": CLASS_ID, "student_id": "s1",
            "score": 0.9, "evidence": "x",
        },
        headers={**ADMIN_T1, "X-Correlation-Id": "gb-admin"},
    )
    # admin is not in WRITE_OPERATIONS allow-list → 403
    assert r.status_code == 403
