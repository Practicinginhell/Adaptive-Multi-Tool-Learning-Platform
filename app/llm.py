"""Model factory.

ADK's LlmAgent takes a model instance. We wire Claude via LiteLLM so we
get Anthropic without binding to a Google model. At runtime,
ANTHROPIC_API_KEY must be set.
"""
from __future__ import annotations

import os

# Default to a current Claude. Override with CLAUDE_MODEL env var.
DEFAULT_CLAUDE_MODEL = "anthropic/claude-sonnet-4-5"


def build_model():
    """Return an ADK-compatible model wrapping Claude over LiteLLM.

    Imports are lazy so the test suite (which mocks the Runner) does not
    require google-adk or litellm to be importable.
    """
    from google.adk.models.lite_llm import LiteLlm

    return LiteLlm(model=os.environ.get("CLAUDE_MODEL", DEFAULT_CLAUDE_MODEL))
