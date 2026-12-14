"""FastAPI router and dependency wiring for versioned resume ATS/alignment endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.resumes.matcher import GeminiResumeMatcher
from app.modules.resumes.schemas import (
    ResumeMatchWithSessionResponse,
    ResumeUploadMatchResponse,
)
from app.modules.resumes.service import ResumeService
from app.modules.users.models import User
from app.shared.storage.s3_client import S3StorageService, get_storage_service

router = APIRouter(prefix="/resumes", tags=["Resumes"])


def get_resume_matcher() -> GeminiResumeMatcher:
    """FastAPI dependency returning a `GeminiResumeMatcher` instance (overridable in tests)."""
    return GeminiResumeMatcher()


@router.post("/upload-and-match", response_model=ResumeUploadMatchResponse)
async def upload_and_match_resume(
    request: Request,
    file: UploadFile = File(...),
    job_role: str = Form(default="Software Engineer"),
    job_description: str = Form(default=""),
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
    matcher: GeminiResumeMatcher = Depends(get_resume_matcher),
) -> ResumeUploadMatchResponse:
    """Upload a resume (.pdf/.docx/.txt), persist to private S3/DB, and return ATS evaluation."""
    ip_address = request.client.host if request.client else None
    return await ResumeService(session, storage=storage, matcher=matcher).upload_and_match(
        file=file,
        job_role=job_role,
        job_description=job_description,
        actor=current_user,
        ip_address=ip_address,
    )


@router.post("/match-with-session", response_model=ResumeMatchWithSessionResponse)
async def match_resume_with_session(
    request: Request,
    resume_file: UploadFile = File(...),
    session_id: uuid.UUID = Form(...),
    job_role: str | None = Form(default=None),
    actor: User = Depends(require_roles("admin", "interviewer")),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
    matcher: GeminiResumeMatcher = Depends(get_resume_matcher),
) -> ResumeMatchWithSessionResponse:
    """Upload a resume and align it with an existing interview session transcript."""
    ip_address = request.client.host if request.client else None
    return await ResumeService(session, storage=storage, matcher=matcher).match_with_session(
        file=resume_file,
        session_id=session_id,
        job_role=job_role,
        actor=actor,
        ip_address=ip_address,
    )
