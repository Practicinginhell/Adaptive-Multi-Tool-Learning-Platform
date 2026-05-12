"""Agent builders.

Each builder returns an ADK LlmAgent with:
- the Claude model (via LiteLLM)
- typed Python tool functions (auto-wrapped as FunctionTools by ADK)
- the policy/audit callbacks from app.callbacks

Imports of google.adk are lazy so unit tests for tools/callbacks can run
without the ADK install present.
"""
from __future__ import annotations

from typing import Any

from app.callbacks import after_tool_callback, before_tool_callback
from app.llm import build_model
from app.tools import get_prerequisites, retrieve_materials


TUTOR_NAME = "tutor"
EDUCATOR_NAME = "educator"


TUTOR_INSTRUCTION = """\
You are a 6-10 math tutor. When a student asks about a skill:
1. Call retrieve_materials to fetch approved course content for that skill.
2. Call get_prerequisites to check for missing groundwork.
3. Produce a short explanation that cites the source paths returned by
   retrieve_materials. If prerequisites came back, mention which to revisit.
Never invent citations. If retrieve_materials returns no items, say so.
"""

EDUCATOR_INSTRUCTION = """\
You assist a teacher in planning small-group interventions.
Given a target skill and a list of struggling students:
1. Call get_prerequisites for the target skill.
2. Draft an InterventionPlan: a short rationale, a list of warmup activities
   (one per prerequisite), then 1-2 guided-practice activities on the skill.
Return ONLY a single JSON object of the form:
{"plan": {"student_ids": [...], "target_skill": "...",
"activities": ["..."], "rationale": "...", "draft_only": true|false}}.
For draft_intervention, set draft_only=true.
For publish_intervention, set draft_only=false (the policy layer has
already verified the caller is authorized).
"""


def build_tutor_agent() -> Any:
    from google.adk.agents import LlmAgent
    return LlmAgent(
        name=TUTOR_NAME,
        model=build_model(),
        instruction=TUTOR_INSTRUCTION,
        tools=[retrieve_materials, get_prerequisites],
        before_tool_callback=before_tool_callback,
        after_tool_callback=after_tool_callback,
    )


def build_educator_agent() -> Any:
    from google.adk.agents import LlmAgent
    return LlmAgent(
        name=EDUCATOR_NAME,
        model=build_model(),
        instruction=EDUCATOR_INSTRUCTION,
        tools=[get_prerequisites],
        before_tool_callback=before_tool_callback,
        after_tool_callback=after_tool_callback,
    )
