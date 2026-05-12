"""Bare typed Python functions. ADK auto-wraps each as a FunctionTool.

The corpus and skill graph are derived once from the MockLMSAdapter at
module load so there is exactly one source of truth for what the LLM sees
and what `import_mock_course` seeds into the database. Swapping the
adapter (e.g. for Canvas) later is the only change required.
"""
from __future__ import annotations

from app.domain import Material
from app.lms import MockLMSAdapter

_PILOT_COURSE_ID = "math6-fractions"
_ADAPTER = MockLMSAdapter()


def _build_corpus() -> dict[str, list[Material]]:
    out: dict[str, list[Material]] = {}
    for m in _ADAPTER.get_course_materials(_PILOT_COURSE_ID):
        out.setdefault(m.skill_id, []).append(
            Material(title=m.title, snippet=m.snippet, source=m.source)
        )
    return out


def _build_skill_graph() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for edge in _ADAPTER.get_skill_graph(_PILOT_COURSE_ID):
        out.setdefault(edge.skill_id, []).append(edge.prereq_skill_id)
    return out


_CORPUS: dict[str, list[Material]] = _build_corpus()
_SKILL_GRAPH: dict[str, list[str]] = _build_skill_graph()


def retrieve_materials(skill_id: str, max_items: int = 3) -> dict:
    """Retrieve approved course materials for a skill.

    Args:
        skill_id: The skill identifier (e.g. "fractions.add_unlike_denominators").
        max_items: Maximum number of materials to return.

    Returns:
        A dict with "items": list of {title, snippet, source}.
    """
    items = _CORPUS.get(skill_id, [])[:max_items]
    return {"items": [m.model_dump() for m in items]}


def get_prerequisites(skill_id: str) -> dict:
    """Get prerequisite skills for a skill in the skill graph.

    Args:
        skill_id: The skill identifier whose prerequisites we want.

    Returns:
        A dict with "prerequisites": list of skill_id strings.
    """
    return {"prerequisites": list(_SKILL_GRAPH.get(skill_id, []))}
