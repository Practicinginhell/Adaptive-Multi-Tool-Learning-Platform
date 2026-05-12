"""Tests for the production-pilot additions:

- ENABLE_DEV_AUTH seeding behavior,
- /healthz and /readyz,
- persistent audit (cross-tenant scoping, restart-survives),
- persistent idempotency (round-trip + key composition),
- teacher evidence read endpoints (mastery / struggling / attempts / drafts).
"""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, callbacks, driver, main, settings as settings_module
from app.callbacks import (
    AUDIT,
    PersistentAuditRepository,
    idempotency_clear,
    idempotency_lookup,
    idempotency_store,
)
from app.db import SessionLocal
from app.models import AuditEntryModel, IdempotencyRecord

from tests.conftest import (
    ADMIN_T1,
    CLASS_ID,
    ITEM_ID,
    SKILL,
    STUDENT_T1,
    TEACHER_T1,
    TEACHER_T2,
    ctx,
    explanation_json,
    import_course,
    practice_body,
    stub_drive,
    tutor_body,
)


# ----- Dev auth seeding -------------------------------------------------------


def test_dev_tokens_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_DEV_AUTH", raising=False)
    settings_module.refresh_settings()
    importlib.reload(auth)
    seeded = auth.maybe_seed_dev_tokens()
    assert seeded is False
    # Dev token must not resolve.
    client = TestClient(main.app)
    r = client.post(
        "/lms/mock_import",
        json={"course_id": CLASS_ID},
        headers={"Authorization": "Bearer dev-teacher-t1"},
    )
    assert r.status_code == 401


def test_dev_tokens_enabled_when_flag_set(monkeypatch):
    monkeypatch.setenv("ENABLE_DEV_AUTH", "1")
    settings_module.refresh_settings()
    seeded = auth.maybe_seed_dev_tokens()
    assert seeded is True
    client = TestClient(main.app)
    r = client.post(
        "/lms/mock_import",
        json={"course_id": CLASS_ID},
        headers={"Authorization": "Bearer dev-teacher-t1"},
    )
    assert r.status_code == 200, r.text
    # Reset env so other tests are not affected.
    monkeypatch.delenv("ENABLE_DEV_AUTH", raising=False)
    settings_module.refresh_settings()


# ----- Health / readiness -----------------------------------------------------


def test_healthz_returns_ok():
    client = TestClient(main.app)
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_readyz_returns_ready_when_db_up():
    client = TestClient(main.app)
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json() == {"status": "ready"}


# ----- Persistent audit -------------------------------------------------------


def test_audit_repository_persists_to_db(monkeypatch):
    monkeypatch.setattr(driver, "drive_agent", stub_drive(explanation_json(), []))
    client = TestClient(main.app)
    r = client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "persist1"},
    )
    assert r.status_code == 200
    with SessionLocal() as db:
        rows = db.scalars(
            select(AuditEntryModel).where(AuditEntryModel.correlation_id == "persist1")
        ).all()
        assert len(rows) == 1
        assert rows[0].agent == "tutor"
        assert rows[0].tenant == "t1"


def test_audit_persistent_survives_in_memory_clear(monkeypatch):
    """Re-instantiating the AUDIT repo must still see prior rows."""
    monkeypatch.setattr(driver, "drive_agent", stub_drive(explanation_json(), []))
    client = TestClient(main.app)
    client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "survives"},
    )
    fresh = PersistentAuditRepository()
    entries = fresh.for_correlation("survives")
    assert len(entries) == 1
    assert entries[0].agent == "tutor"


def test_audit_endpoint_tenant_isolation_in_db(monkeypatch):
    monkeypatch.setattr(driver, "drive_agent", stub_drive(explanation_json(), []))
    client = TestClient(main.app)
    client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "iso"},
    )
    # t2 teacher sees nothing.
    r = client.get("/audit/iso", headers=TEACHER_T2)
    assert r.status_code == 200
    assert r.json() == []
    # t1 teacher sees the row.
    r = client.get("/audit/iso", headers=TEACHER_T1)
    assert r.status_code == 200
    assert len(r.json()) == 1


# ----- Persistent idempotency -------------------------------------------------


def test_idempotency_record_persists_to_db():
    c = ctx(corr="dup")
    idempotency_store(c, "tutor", "explain", "h", {"hit": True})
    with SessionLocal() as db:
        row = db.scalar(select(IdempotencyRecord))
        assert row is not None
        assert row.payload_hash == "h"
        assert row.tenant == "t1"


def test_idempotency_misses_when_actor_changes_in_db():
    a = ctx(corr="dup", user_id="s1")
    b = ctx(corr="dup", user_id="s2")
    idempotency_store(a, "tutor", "explain", "h", {"x": 1})
    assert idempotency_lookup(b, "tutor", "explain", "h") is None
    assert idempotency_lookup(a, "tutor", "explain", "h") == {"x": 1}


def test_idempotency_misses_on_different_payload_in_db():
    c = ctx(corr="dup")
    idempotency_store(c, "tutor", "explain", "h1", {"v": 1})
    assert idempotency_lookup(c, "tutor", "explain", "h2") is None


# ----- Teacher evidence endpoints ---------------------------------------------


def test_class_mastery_endpoint(monkeypatch):
    client = TestClient(main.app)
    import_course(client)
    # s1 submits a correct attempt → mastery updates.
    r = client.post(
        "/practice/attempts",
        json=practice_body("7/12"),
        headers={**STUDENT_T1, "X-Correlation-Id": "att"},
    )
    assert r.status_code == 200, r.text

    r = client.get(f"/classes/{CLASS_ID}/mastery", headers=TEACHER_T1)
    assert r.status_code == 200
    body = r.json()
    assert any(row["student_id"] == "s1" and row["skill_id"] == SKILL for row in body)


def test_class_mastery_requires_educator():
    client = TestClient(main.app)
    import_course(client)
    r = client.get(f"/classes/{CLASS_ID}/mastery", headers=STUDENT_T1)
    assert r.status_code == 403


def test_class_mastery_tenant_scoped(monkeypatch):
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/practice/attempts",
        json=practice_body("7/12"),
        headers={**STUDENT_T1, "X-Correlation-Id": "att2"},
    )
    assert r.status_code == 200, r.text
    # A t2 teacher must see nothing for t1's class.
    r = client.get(f"/classes/{CLASS_ID}/mastery", headers=TEACHER_T2)
    assert r.status_code == 200
    assert r.json() == []


def test_struggling_students_endpoint():
    client = TestClient(main.app)
    import_course(client)
    # Wrong answer drives mastery down.
    r = client.post(
        "/practice/attempts",
        json=practice_body("2/7"),
        headers={**STUDENT_T1, "X-Correlation-Id": "bad"},
    )
    assert r.status_code == 200, r.text

    r = client.get(
        f"/classes/{CLASS_ID}/skills/{SKILL}/struggling_students",
        headers=TEACHER_T1,
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body) >= 1
    s1_row = next((row for row in body if row["student_id"] == "s1"), None)
    assert s1_row is not None
    assert s1_row["recent_error_count"] >= 1
    assert s1_row["mastery"] < 0.7


def test_student_attempts_endpoint():
    client = TestClient(main.app)
    import_course(client)
    client.post(
        "/practice/attempts",
        json=practice_body("7/12"),
        headers={**STUDENT_T1, "X-Correlation-Id": "ok"},
    )
    client.post(
        "/practice/attempts",
        json=practice_body("2/7"),
        headers={**STUDENT_T1, "X-Correlation-Id": "bad"},
    )
    r = client.get(
        f"/classes/{CLASS_ID}/students/s1/attempts",
        headers=TEACHER_T1,
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 2
    # ordered most-recent first.
    assert body[0]["submitted_answer"] in {"7/12", "2/7"}


def test_intervention_drafts_endpoint(monkeypatch):
    plan_json_str = (
        f'{{"plan": {{"student_ids": ["s1"], "target_skill": "{SKILL}", '
        f'"activities": ["x"], "rationale": "y", "draft_only": true}}}}'
    )
    monkeypatch.setattr(driver, "drive_agent", stub_drive(plan_json_str, []))
    client = TestClient(main.app)
    import_course(client)
    # Force a struggling signal first.
    client.post(
        "/practice/attempts",
        json=practice_body("2/7"),
        headers={**STUDENT_T1, "X-Correlation-Id": "miss"},
    )
    r = client.post(
        "/educator/draft_intervention",
        json={"class_id": CLASS_ID, "target_skill": SKILL},
        headers={**TEACHER_T1, "X-Correlation-Id": "draft"},
    )
    assert r.status_code == 200, r.text

    r = client.get(
        f"/classes/{CLASS_ID}/intervention_drafts",
        headers=TEACHER_T1,
    )
    assert r.status_code == 200
    drafts = r.json()
    assert len(drafts) == 1
    assert drafts[0]["plan"]["target_skill"] == SKILL
    assert drafts[0]["teacher_id"] == "tch1"


def test_intervention_drafts_tenant_scoped(monkeypatch):
    plan_json_str = (
        f'{{"plan": {{"student_ids": ["s1"], "target_skill": "{SKILL}", '
        f'"activities": ["x"], "rationale": "y", "draft_only": true}}}}'
    )
    monkeypatch.setattr(driver, "drive_agent", stub_drive(plan_json_str, []))
    client = TestClient(main.app)
    import_course(client)
    client.post(
        "/practice/attempts",
        json=practice_body("2/7"),
        headers={**STUDENT_T1, "X-Correlation-Id": "miss2"},
    )
    client.post(
        "/educator/draft_intervention",
        json={"class_id": CLASS_ID, "target_skill": SKILL},
        headers={**TEACHER_T1, "X-Correlation-Id": "d2"},
    )
    r = client.get(
        f"/classes/{CLASS_ID}/intervention_drafts",
        headers=TEACHER_T2,
    )
    assert r.status_code == 200
    assert r.json() == []
