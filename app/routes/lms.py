"""LMS data import endpoint."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import call_context
from app.callbacks import POLICY
from app.db import get_db
from app.domain import CallContext
from app.learning import ImportSummary, import_mock_course
from app.routes._errors import audit_simple, to_http
from app.schemas import MockImportOutput, MockImportRequest

router = APIRouter()


def _import_output(summary: ImportSummary) -> MockImportOutput:
    return MockImportOutput(
        course_id=summary.course_id,
        students=summary.students,
        materials=summary.materials,
        practice_items=summary.practice_items,
    )


@router.post("/lms/mock_import", response_model=MockImportOutput)
def lms_mock_import(
    payload: MockImportRequest,
    ctx: CallContext = Depends(call_context),
    db: Session = Depends(get_db),
) -> MockImportOutput:
    started = datetime.now(timezone.utc)
    try:
        POLICY.check_operation(ctx, "lms.mock_import")
        summary = import_mock_course(
            db,
            tenant=ctx.tenant,
            course_id=payload.course_id,
        )
    except Exception as exc:
        audit_simple(ctx, "lms", "mock_import", started, ok=False, error=str(exc))
        raise to_http(exc) from exc
    audit_simple(ctx, "lms", "mock_import", started, ok=True, error=None)
    return _import_output(summary)
