"""Mandatory JWT-protected compatibility routes for the 8 legacy /api/* operations.

Note: Does not import the broken legacy backend/services/analyzer.py (scheduled for Phase 5
P5-T4). AuthN/RBAC is enforced across all 8 legacy routes in every environment, including
development, per Phase 2 architectural decision.
"""

import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.interviews.schemas import (
    InterviewListResponse,
    InterviewSummary,
    LegacyDashboardDetailResponse,
    LegacyUploadResponse,
)
from app.modules.interviews.service import InterviewService
from app.modules.tasks.schemas import (
    AnalyzeAcceptedResponse,
    AnalyzeInterviewRequest,
    LegacyAnalyzeRequest,
)
from app.modules.tasks.service import TaskService
from app.modules.users.models import User
from app.shared.storage.s3_client import S3StorageService, get_storage_service

legacy_router = APIRouter(prefix="/api", tags=["Legacy Compatibility"])


def _pending_phase_response(operation: str, target_phase: str) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        content={
            "detail": (
                f"Legacy operation '{operation}' is authenticated and reserved; "
                f"async AI/email execution will be wired in {target_phase}."
            )
        },
    )


@legacy_router.post("/upload/", response_model=LegacyUploadResponse)
async def legacy_upload(
    request: Request,
    file: UploadFile = File(...),
    job_role: str = Form(default="Software Engineer"),
    experience_level: str = Form(default="mid"),
    candidate_name: str | None = Form(default=None),
    candidate_email: str | None = Form(default=None),
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> LegacyUploadResponse:
    """Preserved legacy multipart upload routed through S3 + PostgreSQL."""
    ip_address = request.client.host if request.client else None
    interview = await InterviewService(session, storage=storage).upload_multipart(
        file=file,
        actor=current_user,
        job_role=job_role,
        experience_level=experience_level,
        candidate_name=candidate_name,
        candidate_email=candidate_email,
        ip_address=ip_address,
    )
    return LegacyUploadResponse(
        session_id=str(interview.session_id),
        filename=interview.original_filename,
        file_path=f"s3://{interview.s3_bucket}/{interview.s3_key}",
        message="File uploaded successfully. Use session_id to trigger analysis.",
    )


@legacy_router.post(
    "/analyze/",
    response_model=AnalyzeAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def legacy_analyze(
    payload: LegacyAnalyzeRequest,
    request: Request,
    actor: User = Depends(require_roles("admin", "interviewer")),
    session: AsyncSession = Depends(get_db_session),
) -> AnalyzeAcceptedResponse:
    """Preserved legacy /api/analyze/ wired to async TaskService + transactional outbox."""
    ip_address = request.client.host if request.client else None
    task, _ = await TaskService(session).submit_interview_analysis(
        session_id=payload.session_id,
        payload=AnalyzeInterviewRequest(
            job_role=payload.job_role,
            experience_level=payload.experience_level,
            idempotency_key=payload.idempotency_key,
        ),
        actor=actor,
        ip_address=ip_address,
    )
    return AnalyzeAcceptedResponse(
        task_id=task.id,
        session_id=payload.session_id,
        status=task.status,
        progress=task.progress_pct,
        message=f"Analysis queued. Poll /api/v1/tasks/{task.id}.",
    )


@legacy_router.get("/dashboard/", response_model=InterviewListResponse)
async def legacy_list_sessions(
    status_filter: str | None = Query(default=None, alias="status"),
    job_role: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewListResponse:
    """Preserved legacy dashboard listing backed by RBAC-scoped PostgreSQL query."""
    items, total = await InterviewService(session).list_interviews(
        actor=current_user,
        status=status_filter,
        job_role=job_role,
        search=search,
        page=page,
        page_size=page_size,
    )
    return InterviewListResponse(
        sessions=[InterviewSummary.model_validate(item) for item in items],
        count=len(items),
        total=total,
        page=page,
        page_size=page_size,
    )


@legacy_router.get("/dashboard/{session_id}", response_model=LegacyDashboardDetailResponse)
async def legacy_get_report(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> LegacyDashboardDetailResponse:
    """Preserved legacy report detail shape backed by RBAC-scoped interview metadata."""
    ip_address = request.client.host if request.client else None
    interview = await InterviewService(session).get_interview(
        session_id=session_id,
        actor=current_user,
        ip_address=ip_address,
    )
    return LegacyDashboardDetailResponse(
        session_id=str(interview.session_id),
        report={
            "session_id": str(interview.session_id),
            "generated_at": interview.updated_at.isoformat(),
            "job_role": interview.job_role,
            "experience_level": interview.experience_level,
            "media_type": interview.media_type,
            "original_filename": interview.original_filename,
            "file_size_bytes": interview.file_size_bytes,
            "status": interview.status,
            "overall_score": None,
            "summary": {},
        },
    )


@legacy_router.delete("/dashboard/{session_id}")
async def legacy_delete_session(
    session_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> dict[str, str]:
    """Preserved legacy delete backed by soft delete and S3 object removal."""
    ip_address = request.client.host if request.client else None
    await InterviewService(session, storage=storage).delete_interview(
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
