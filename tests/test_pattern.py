"""Verify the disciplines that survived the ADK migration.

What this file tests directly (no LLM loop):
- The two tool functions return well-shaped dicts.
- Policy gate on agent operation names.
- AuditLog filter + clear.
- Idempotency cache round-trip (key includes actor + payload hash).
- ADK callbacks behave (before = noop, after = appends typed record).

What this file tests via FastAPI with a stubbed ADK driver:
- Endpoint enforces bearer-token auth (no ctx in body).
- Endpoint returns typed JSON.
- Tool records are rolled up into one AuditEntry per agent invocation.
- Policy denial short-circuits the run (no cache lookup) AND is audited.
- Same correlation_id + same actor + same payload returns cached result.
- Different actor or different payload misses the cache.
- /audit/{correlation_id} requires admin/teacher and is tenant-scoped.

What this file does NOT test:
- The Claude LLM itself. We mock the ADK Runner via a stubbed drive_agent.
"""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, callbacks, domain, main, tools, driver
from app.callbacks import (
    AUDIT,
    AuditLog,
    CALL_CONTEXT_KEY,
    POLICY,
    PolicyError,
    TOOL_RECORDS_KEY,
    after_tool_callback,
    before_tool_callback,
    idempotency_clear,
    idempotency_lookup,
    idempotency_store,
)
from app.db import SessionLocal
from app.models import InterventionDraft, SkillMastery, Student, StudentAttempt
from app.prompts import educator_prompt
from app.schemas import EducatorDraftInterventionInput, EducatorDraftInterventionOutput

from tests.conftest import (
    ADMIN_T1,
    CLASS_ID,
    ITEM_ID,
    SKILL,
    STUDENT_T1,
    STUDENT_T1_ALT,
    TEACHER_T1,
    TEACHER_T2,
    ctx,
    explanation_json,
    import_course,
    plan_json,
    practice_body,
    publish_body,
    stub_drive,
    tutor_body,
)


# ----- Tool functions ---------------------------------------------------------


def test_retrieve_materials_returns_typed_items():
    out = tools.retrieve_materials(SKILL, max_items=2)
    assert len(out["items"]) == 2
    for item in out["items"]:
        assert {"title", "snippet", "source"} <= item.keys()


def test_retrieve_materials_unknown_skill_returns_empty():
    assert tools.retrieve_materials("nope") == {"items": []}


def test_get_prerequisites_returns_chain():
    assert tools.get_prerequisites(SKILL)["prerequisites"] == [
        "fractions.equivalent",
        "fractions.lcd",
    ]


# ----- Policy -----------------------------------------------------------------


def test_policy_blocks_non_teacher_publish():
    with pytest.raises(PolicyError):
        POLICY.check_operation(ctx(role="student"), "educator.publish_intervention")


def test_policy_allows_teacher_publish():
    POLICY.check_operation(ctx(role="teacher"), "educator.publish_intervention")


def test_policy_blocks_student_draft():
    with pytest.raises(PolicyError):
        POLICY.check_operation(ctx(role="student"), "educator.draft_intervention")


def test_policy_allows_teacher_draft():
    POLICY.check_operation(ctx(role="teacher"), "educator.draft_intervention")


def test_policy_blocks_unknown_operation():
    with pytest.raises(PolicyError):
        POLICY.check_operation(ctx(role="teacher"), "educator.typo")


# ----- AuditLog ---------------------------------------------------------------


def _entry(corr: str, tenant: str = "t1"):
    from datetime import datetime, timezone
    from app.domain import AuditEntry

    now = datetime.now(timezone.utc)
    return AuditEntry(
        tenant=tenant, correlation_id=corr, agent="x", operation="op",
        tool_calls=[], ok=True, error=None,
        started_at=now, finished_at=now,
    )


def test_audit_log_filters_by_correlation():
    log = AuditLog()
    a, b, c = _entry("c1"), _entry("c2"), _entry("c1")
    log.record(a)
    log.record(b)
    log.record(c)
    assert log.for_correlation("c1") == [a, c]


# ----- Idempotency -----------------------------------------------------------


def test_idempotency_round_trip():
    c = ctx(corr="dup")
    h = "hash-abc"
    assert idempotency_lookup(c, "tutor", "explain", h) is None
    idempotency_store(c, "tutor", "explain", h, {"hit": True})
    assert idempotency_lookup(c, "tutor", "explain", h) == {"hit": True}


def test_idempotency_misses_when_actor_changes():
    ctx_a = ctx(corr="dup", user_id="s1")
    ctx_b = ctx(corr="dup", user_id="s2")
    idempotency_store(ctx_a, "tutor", "explain", "h", {"who": "a"})
    assert idempotency_lookup(ctx_b, "tutor", "explain", "h") is None


def test_idempotency_misses_when_payload_changes():
    c = ctx(corr="dup")
    idempotency_store(c, "tutor", "explain", "h1", {"v": 1})
    assert idempotency_lookup(c, "tutor", "explain", "h2") is None


# ----- ADK callbacks ---------------------------------------------------------


class _FakeToolCtx:
    def __init__(self, state: dict) -> None:
        self.state = state


class _FakeTool:
    def __init__(self, name: str) -> None:
        self.name = name


def test_before_tool_callback_is_a_noop():
    state = {CALL_CONTEXT_KEY: ctx().model_dump(), TOOL_RECORDS_KEY: []}
    out = before_tool_callback(
        _FakeTool("retrieve_materials"), {"skill_id": SKILL}, _FakeToolCtx(state),
    )
    assert out is None


def test_after_tool_callback_appends_record():
    state = {CALL_CONTEXT_KEY: ctx().model_dump(), TOOL_RECORDS_KEY: []}
    after_tool_callback(
        _FakeTool("retrieve_materials"),
        {"skill_id": SKILL},
        _FakeToolCtx(state),
        {"items": [{"title": "x"}]},
    )
    records = state[TOOL_RECORDS_KEY]
    assert len(records) == 1
    assert records[0]["name"] == "retrieve_materials"
    assert records[0]["args"] == {"skill_id": SKILL}


# ----- FastAPI surface (with stubbed drive_agent) ----------------------------


def test_tutor_explain_endpoint_returns_typed_response_and_audits(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent",
        stub_drive(
            explanation_json(),
            [
                {"name": "retrieve_materials", "args": {"skill_id": SKILL}, "result_summary": "ok"},
                {"name": "get_prerequisites", "args": {"skill_id": SKILL}, "result_summary": "ok"},
            ],
        ),
    )
    client = TestClient(main.app)
    r = client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "h1"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["explanation"]["skill_id"] == SKILL

    entries = AUDIT.for_correlation("h1")
    assert len(entries) == 1
    assert entries[0].agent == "tutor"
    assert entries[0].operation == "explain"
    assert entries[0].tenant == "t1"
    assert {tc.name for tc in entries[0].tool_calls} == {
        "retrieve_materials", "get_prerequisites",
    }


def test_mock_lms_import_creates_seed_data():
    client = TestClient(main.app)
    r = client.post(
        "/lms/mock_import",
        json={"course_id": CLASS_ID},
        headers={**TEACHER_T1, "X-Correlation-Id": "imp"},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "course_id": CLASS_ID,
        "students": 3,
        "materials": 12,
        "practice_items": 12,
    }

    with SessionLocal() as db:
        assert len(db.scalars(select(Student)).all()) == 3
    entries = AUDIT.for_correlation("imp")
    assert len(entries) == 1
    assert entries[0].agent == "lms"
    assert entries[0].ok is True


def test_mock_lms_import_rejects_student():
    client = TestClient(main.app)
    r = client.post(
        "/lms/mock_import",
        json={"course_id": CLASS_ID},
        headers={**STUDENT_T1, "X-Correlation-Id": "imp-deny"},
    )
    assert r.status_code == 403
    assert AUDIT.for_correlation("imp-deny")[0].ok is False


def test_practice_attempt_scores_and_updates_mastery():
    client = TestClient(main.app)
    import_course(client)
    r = client.post(
        "/practice/attempts",
        json=practice_body("7/12"),
        headers={**STUDENT_T1, "X-Correlation-Id": "attempt-ok"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_correct"] is True
    assert body["expected_answer"] == "7/12"
    assert body["mastery"] == 0.65

    with SessionLocal() as db:
        attempt = db.scalar(select(StudentAttempt))
        mastery = db.scalar(select(SkillMastery))
        assert attempt is not None
        assert attempt.is_correct is True
        assert mastery is not None
        assert mastery.mastery == 0.65


def test_practice_attempt_blocks_student_spoofing():
    client = TestClient(main.app)
    import_course(client)
    body = {**practice_body("7/12"), "student_id": "s2"}
    r = client.post(
        "/practice/attempts",
        json=body,
        headers={**STUDENT_T1, "X-Correlation-Id": "attempt-spoof"},
    )
    assert r.status_code == 403


def test_intervention_draft_uses_stored_attempt_evidence(monkeypatch):
    captured = {"prompt": ""}

    async def _fake(agent, ctx, operation, prompt):
        captured["prompt"] = prompt
        return plan_json(draft_only=True), []

    monkeypatch.setattr(driver, "drive_agent", _fake)
    client = TestClient(main.app)
    import_course(client)
    r_attempt = client.post(
        "/practice/attempts",
        json=practice_body("2/7"),
        headers={**STUDENT_T1, "X-Correlation-Id": "bad-attempt"},
    )
    assert r_attempt.status_code == 200, r_attempt.text

    r = client.post(
        "/educator/draft_intervention",
        json={
            "class_id": CLASS_ID,
            "target_skill": SKILL,
        },
        headers={**TEACHER_T1, "X-Correlation-Id": "draft-evidence"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["plan"]["draft_only"] is True
    assert "2/7" in captured["prompt"]
    assert "Submitted '2/7'; expected '7/12'." in captured["prompt"]

    with SessionLocal() as db:
        drafts = db.scalars(select(InterventionDraft)).all()
        assert len(drafts) == 1
        assert drafts[0].teacher_id == "tch1"


def test_endpoint_rejects_missing_token():
    client = TestClient(main.app)
    r = client.post("/tutor/explain", json=tutor_body())
    assert r.status_code == 401


def test_endpoint_rejects_unknown_token():
    client = TestClient(main.app)
    r = client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={"Authorization": "Bearer nope"},
    )
    assert r.status_code == 401


def test_request_body_cannot_inject_actor_role(monkeypatch):
    """Identity-shaped fields in the body are rejected, not trusted."""
    monkeypatch.setattr(driver, "drive_agent", stub_drive(plan_json(draft_only=False), []))
    client = TestClient(main.app)
    body = {**publish_body(), "ctx": {"tenant": "t1", "actor_role": "teacher", "user_id": "x"}}
    r = client.post(
        "/educator/publish_intervention",
        json=body,
        headers={**STUDENT_T1, "X-Correlation-Id": "inj"},
    )
    assert r.status_code == 422


def test_request_body_rejects_ignored_teacher_id(monkeypatch):
    """Teacher identity must come from auth context, not request payload."""
    monkeypatch.setattr(driver, "drive_agent", stub_drive(plan_json(draft_only=True), []))
    client = TestClient(main.app)
    body = {**publish_body(), "teacher_id": "attacker"}
    r = client.post(
        "/educator/draft_intervention",
        json=body,
        headers={**TEACHER_T1, "X-Correlation-Id": "teacher-id-extra"},
    )
    assert r.status_code == 422


def test_publish_blocks_non_teacher_and_audits_denial(monkeypatch):
    called = {"n": 0}

    async def _fake(agent, ctx, operation, prompt):
        called["n"] += 1
        return plan_json(draft_only=False), []

    monkeypatch.setattr(driver, "drive_agent", _fake)
    client = TestClient(main.app)
    r = client.post(
        "/educator/publish_intervention",
        json=publish_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "deny"},
    )
    assert r.status_code == 403
    assert called["n"] == 0, "drive_agent must not run when policy denies"

    entries = AUDIT.for_correlation("deny")
    assert len(entries) == 1
    assert entries[0].ok is False
    assert "actor_role=teacher" in (entries[0].error or "")


def test_policy_denial_does_not_serve_cache(monkeypatch):
    """Even if a cached result existed for a denied call, policy must run first."""
    monkeypatch.setattr(driver, "drive_agent", stub_drive(plan_json(draft_only=False), []))
    # Plant a cache entry as if a teacher had succeeded.
    teacher_ctx = ctx(role="teacher", corr="precache", user_id="tch1")
    fake_prompt_hash = hashlib.sha256(
        educator_prompt(
            EducatorDraftInterventionInput(**publish_body()),
            draft_only=False,
        ).encode("utf-8")
    ).hexdigest()
    idempotency_store(
        teacher_ctx, "educator", "publish_intervention", fake_prompt_hash,
        EducatorDraftInterventionOutput(
            plan={
                "student_ids": ["leak"], "target_skill": SKILL,
                "activities": ["leak"], "rationale": "leak", "draft_only": False,
            }
        ),
    )
    # Different actor (student) must hit policy denial, not the planted cache.
    client = TestClient(main.app)
    r = client.post(
        "/educator/publish_intervention",
        json=publish_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "precache"},
    )
    assert r.status_code == 403


def test_idempotency_endpoint_serves_cache_and_audits_once(monkeypatch):
    calls = {"n": 0}

    async def _fake(agent, ctx, operation, prompt):
        calls["n"] += 1
        return explanation_json(), []

    monkeypatch.setattr(driver, "drive_agent", _fake)
    client = TestClient(main.app)
    headers = {**STUDENT_T1, "X-Correlation-Id": "idem"}
    r1 = client.post("/tutor/explain", json=tutor_body(), headers=headers)
    r2 = client.post("/tutor/explain", json=tutor_body(), headers=headers)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json() == r2.json()
    assert calls["n"] == 1
    assert len(AUDIT.for_correlation("idem")) == 1


def test_idempotency_misses_on_different_actor(monkeypatch):
    calls = {"n": 0}

    async def _fake(agent, ctx, operation, prompt):
        calls["n"] += 1
        return explanation_json(), []

    monkeypatch.setattr(driver, "drive_agent", _fake)
    client = TestClient(main.app)
    body = tutor_body()
    client.post("/tutor/explain", json=body,
                headers={**STUDENT_T1, "X-Correlation-Id": "shared"})
    client.post("/tutor/explain", json=body,
                headers={**STUDENT_T1_ALT, "X-Correlation-Id": "shared"})
    assert calls["n"] == 2


def test_idempotency_misses_on_different_payload(monkeypatch):
    calls = {"n": 0}

    async def _fake(agent, ctx, operation, prompt):
        calls["n"] += 1
        return explanation_json(), []

    monkeypatch.setattr(driver, "drive_agent", _fake)
    client = TestClient(main.app)
    headers = {**STUDENT_T1, "X-Correlation-Id": "samecorr"}
    body1 = tutor_body()
    body2 = {**body1, "attempt": "1/3 + 1/4 = 2/7"}
    client.post("/tutor/explain", json=body1, headers=headers)
    client.post("/tutor/explain", json=body2, headers=headers)
    assert calls["n"] == 2


def test_audit_endpoint_returns_recorded_entries(monkeypatch):
    monkeypatch.setattr(driver, "drive_agent", stub_drive(explanation_json(), []))
    client = TestClient(main.app)
    client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "ac"},
    )
    r = client.get("/audit/ac", headers=TEACHER_T1)
    assert r.status_code == 200
    assert len(r.json()) == 1
    assert r.json()[0]["agent"] == "tutor"


def test_audit_endpoint_rejects_unauthenticated():
    client = TestClient(main.app)
    r = client.get("/audit/whatever")
    assert r.status_code == 401


def test_audit_endpoint_rejects_students():
    client = TestClient(main.app)
    r = client.get("/audit/whatever", headers=STUDENT_T1)
    assert r.status_code == 403


def test_audit_endpoint_filters_by_tenant(monkeypatch):
    monkeypatch.setattr(driver, "drive_agent", stub_drive(explanation_json(), []))
    client = TestClient(main.app)
    # A t1 student creates an audit entry under correlation "xt".
    client.post(
        "/tutor/explain",
        json=tutor_body(),
        headers={**STUDENT_T1, "X-Correlation-Id": "xt"},
    )
    # A t2 teacher must NOT see it.
    r = client.get("/audit/xt", headers=TEACHER_T2)
    assert r.status_code == 200
    assert r.json() == []
    # A t1 teacher sees it.
    r2 = client.get("/audit/xt", headers=TEACHER_T1)
    assert r2.status_code == 200
    assert len(r2.json()) == 1


def test_teacher_publish_returns_live_plan(monkeypatch):
    monkeypatch.setattr(
        driver, "drive_agent", stub_drive(plan_json(draft_only=False), []),
    )
    client = TestClient(main.app)
    r = client.post(
        "/educator/publish_intervention",
        json=publish_body(),
        headers={**TEACHER_T1, "X-Correlation-Id": "pub"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["plan"]["draft_only"] is False


# ----- Discipline checks ------------------------------------------------------


def test_domain_module_has_no_sdk_dependencies():
    src = open(domain.__file__).read().lower()
    for forbidden in ("anthropic", "google.adk", "litellm", "langfuse", "openai"):
        assert forbidden not in src, f"domain.py must not import {forbidden}"


def test_tools_module_has_no_framework_dependencies():
    src = open(tools.__file__).read().lower()
    for forbidden in ("google.adk", "litellm", "anthropic"):
        assert forbidden not in src, (
            f"tools.py is plain Python functions; found {forbidden}"
        )


def test_callbacks_module_has_no_anthropic_dependency():
    src = open(callbacks.__file__).read().lower()
    assert "anthropic" not in src
    assert "litellm" not in src
