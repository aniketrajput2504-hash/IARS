"""Mandatory JWT-protected compatibility routes for the 8 legacy /api/* operations.

Note: Does not import the broken legacy backend/services/analyzer.py (scheduled for Phase 5
P5-T4). AuthN/RBAC is enforced across all 8 legacy routes in every environment, including
development, per Phase 2 architectural decision.
"""

import uuid

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.interviews.schemas import InterviewListResponse, InterviewSummary
from app.modules.interviews.service import InterviewService
from app.modules.users.models import User

legacy_router = APIRouter(prefix="/api", tags=["Legacy Compatibility"])


def _pending_phase_response(operation: str, target_phase: str) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        content={
            "detail": (
                f"Legacy operation '{operation}' is authenticated and reserved; "
                f"cloud storage/async AI execution will be wired in {target_phase}."
            )
        },
    )


@legacy_router.post("/upload/")
async def legacy_upload(
    _current_user: User = Depends(get_current_active_user),
) -> JSONResponse:
    return _pending_phase_response("POST /api/upload/", "Phase 3")


@legacy_router.post("/analyze/")
async def legacy_analyze(
    _actor: User = Depends(require_roles("admin", "interviewer")),
) -> JSONResponse:
    return _pending_phase_response("POST /api/analyze/", "Phases 4-5")


@legacy_router.get("/dashboard/", response_model=InterviewListResponse)
async def legacy_list_sessions(
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewListResponse:
    items = await InterviewService(session).list_interviews(actor=current_user)
    return InterviewListResponse(
        sessions=[InterviewSummary.model_validate(item) for item in items],
        count=len(items),
    )


@legacy_router.get("/dashboard/{session_id}", response_model=InterviewSummary)
async def legacy_get_report(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewSummary:
    ip_address = request.client.host if request.client else None
    interview = await InterviewService(session).get_interview(
        session_id=session_id,
        actor=current_user,
        ip_address=ip_address,
    )
    return InterviewSummary.model_validate(interview)


@legacy_router.delete("/dashboard/{session_id}")
async def legacy_delete_session(
    session_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    ip_address = request.client.host if request.client else None
    await InterviewService(session).delete_interview(
        session_id=session_id,
        actor=admin_user,
        ip_address=ip_address,
    )
    return {"message": f"Session {session_id} deleted successfully."}


@legacy_router.post("/email/send")
async def legacy_email_send(
    _actor: User = Depends(require_roles("admin", "interviewer")),
) -> JSONResponse:
    return _pending_phase_response("POST /api/email/send", "Phase 6")


@legacy_router.post("/resume/upload-and-match")
async def legacy_resume_upload_and_match(
    _current_user: User = Depends(get_current_active_user),
) -> JSONResponse:
    return _pending_phase_response("POST /api/resume/upload-and-match", "Phase 6")


@legacy_router.post("/resume/match-with-session")
async def legacy_resume_match_with_session(
    _actor: User = Depends(require_roles("admin", "interviewer")),
) -> JSONResponse:
    return _pending_phase_response("POST /api/resume/match-with-session", "Phase 6")
