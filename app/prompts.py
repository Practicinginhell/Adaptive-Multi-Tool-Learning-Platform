"""Prompt builders for agent invocations.

Each function assembles a natural-language prompt string that instructs
an ADK agent what to do. Prompts are kept separate from routing so they
can evolve independently and be unit-tested in isolation.
"""
from __future__ import annotations

from app.schemas import (
    EducatorDraftInterventionInput,
    TutorExplainInput,
)


def tutor_prompt(p: TutorExplainInput) -> str:
    """Build the prompt for the Tutor agent's ``explain`` operation."""
    mastery = p.learner_state.skill_mastery.get(p.skill_id, 0.0)
    attempt = f"Their attempt was: {p.attempt!r}. " if p.attempt else ""
    return (
        f"Student {p.student_id} is working on skill {p.skill_id}. "
        f"Current mastery: {mastery:.2f}. {attempt}"
        "First call retrieve_materials(skill_id), then get_prerequisites(skill_id). "
        "Return ONLY a JSON object of the form: "
        '{"explanation": {"skill_id": "...", "body": "...", '
        '"citations": ["..."], "confidence": 0.0-1.0}}.'
    )


def educator_prompt(p: EducatorDraftInterventionInput, draft_only: bool) -> str:
    """Build the prompt for the Educator agent's intervention operations."""
    student_ids = [s.student_id for s in p.student_signals]
    evidence = [
        {
            "student_id": s.student_id,
            "mastery": s.mastery,
            "recent_errors": s.recent_errors,
            "evidence": s.evidence,
        }
        for s in p.student_signals
    ]
    return (
        f"Target skill: {p.target_skill}. Struggling students: {student_ids}. "
        f"Evidence: {evidence}. "
        "First call get_prerequisites(skill_id). "
        "Return ONLY a JSON object of the form: "
        '{"plan": {"student_ids": [...], "target_skill": "...", '
        '"activities": ["..."], "rationale": "...", '
        f'"draft_only": {str(draft_only).lower()}}}}}}.'
    )


def feedback_prompt(
    *,
    student_id: str,
    skill_id: str,
    submitted_answer: str,
    expected_answer: str,
    evidence: str,
) -> str:
    """Build the prompt for generating per-student feedback."""
    return (
        f"Student {student_id} attempted a problem on skill {skill_id}. "
        f"They submitted {submitted_answer!r}; the expected answer was "
        f"{expected_answer!r}. Evidence: {evidence}. "
        "First call retrieve_materials(skill_id), then produce a short, "
        "encouraging feedback paragraph (2-4 sentences) that names the "
        "misconception, points to one cited source, and suggests the next "
        "small step. Return ONLY a JSON object of the form: "
        '{"explanation": {"skill_id": "...", "body": "...", '
        '"citations": ["..."], "confidence": 0.0-1.0}}.'
    )
