"""Tutor AI endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.auth import call_context
from app.domain import CallContext
from app.prompts import tutor_prompt
from app.routes._errors import to_http
from app.schemas import TutorExplainInput, TutorExplainOutput

router = APIRouter()


def _get_tutor_agent():
    from app.main import get_tutor_agent

    return get_tutor_agent()


@router.post("/tutor/explain", response_model=TutorExplainOutput)
async def tutor_explain(
    payload: TutorExplainInput,
    ctx: CallContext = Depends(call_context),
) -> TutorExplainOutput:
    from app.driver import invoke_typed

    try:
        return await invoke_typed(
            _get_tutor_agent(), ctx, "explain",
            tutor_prompt(payload), TutorExplainOutput,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise to_http(exc) from exc
