import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.database import get_db_session
from app.core.exceptions import BadRequestError
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.interviews.schemas import (
    AssignmentCreateRequest,
    AssignmentResponse,
    InterviewDetailResponse,
    InterviewListResponse,
    InterviewSummary,
    MediaDownloadResponse,
    PresignUploadRequest,
    PresignUploadResponse,
    UploadCompleteResponse,
    UploadConfirmRequest,
)
from app.modules.interviews.service import InterviewService
from app.modules.tasks.schemas import AnalyzeAcceptedResponse, AnalyzeInterviewRequest
from app.modules.tasks.service import TaskService
from app.modules.users.models import User
from app.shared.storage.s3_client import S3StorageService, get_storage_service

router = APIRouter(prefix="/interviews", tags=["Interviews"])


@router.post(
    "/presign",
    response_model=PresignUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def presign_interview_upload(
    payload: PresignUploadRequest,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> PresignUploadResponse:
    """Create a pending interview record and issue a presigned S3 PUT URL."""
    ip_address = request.client.host if request.client else None
    interview, upload_url, upload_headers, expires_in = await InterviewService(
        session, storage=storage
    ).create_presigned_upload(
        payload=payload,
        actor=current_user,
        ip_address=ip_address,
    )
    return PresignUploadResponse(
        session_id=interview.session_id,
        interview_id=interview.id,
        upload_url=upload_url,
        upload_headers=upload_headers,
        s3_key=interview.s3_key,
        expires_in=expires_in,
        status=interview.status,
    )


@router.post("/upload", response_model=UploadCompleteResponse)
async def upload_interview(
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> JSONResponse:
    """Confirm a presigned S3 upload (JSON) or stream a multipart upload (form-data)."""
    ip_address = request.client.host if request.client else None
    content_type = (request.headers.get("content-type") or "").lower()
    service = InterviewService(session, storage=storage)

    if content_type.startswith("application/json"):
        raw_body = await request.json()
        try:
            confirm_payload = UploadConfirmRequest.model_validate(raw_body)
        except PydanticValidationError as exc:
            raise BadRequestError(
                "Invalid upload confirmation payload.",
                code="VALIDATION_ERROR",
                details=exc.errors(),
            ) from exc

        interview = await service.confirm_presigned_upload(
            session_id=confirm_payload.session_id,
            actor=current_user,
            ip_address=ip_address,
        )
        body = UploadCompleteResponse(
            session_id=interview.session_id,
            interview_id=interview.id,
            filename=interview.original_filename,
            file_path=f"s3://{interview.s3_bucket}/{interview.s3_key}",
            s3_key=interview.s3_key,
            file_size_bytes=interview.file_size_bytes,
            status=interview.status,
            message="Upload verified and ready for analysis.",
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=body.model_dump(mode="json"))

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        file_obj = form.get("file")
        if not isinstance(file_obj, StarletteUploadFile):
            raise BadRequestError(
                "Multipart upload requires a 'file' field.",
                code="MISSING_UPLOAD_FILE",
            )

        job_role = str(form.get("job_role") or "Software Engineer")
        experience_level = str(form.get("experience_level") or "mid")
        cand_name_raw = form.get("candidate_name")
        cand_email_raw = form.get("candidate_email")

        interview = await service.upload_multipart(
            file=file_obj,
            actor=current_user,
            job_role=job_role,
            experience_level=experience_level,
            candidate_name=str(cand_name_raw) if cand_name_raw else None,
            candidate_email=str(cand_email_raw) if cand_email_raw else None,
            ip_address=ip_address,
        )
        body = UploadCompleteResponse(
            session_id=interview.session_id,
            interview_id=interview.id,
            filename=interview.original_filename,
            file_path=f"s3://{interview.s3_bucket}/{interview.s3_key}",
            s3_key=interview.s3_key,
            file_size_bytes=interview.file_size_bytes,
            status=interview.status,
            message="File uploaded successfully. Use session_id to trigger analysis.",
        )
        return JSONResponse(
            status_code=status.HTTP_201_CREATED, content=body.model_dump(mode="json")
        )

    raise BadRequestError(
        "Unsupported Content-Type. Use multipart/form-data or application/json.",
        code="UNSUPPORTED_CONTENT_TYPE",
    )


@router.post(
    "/{session_id}/analyze",
    response_model=AnalyzeAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def analyze_interview(
    session_id: uuid.UUID,
    request: Request,
    payload: AnalyzeInterviewRequest | None = None,
    actor: User = Depends(require_roles("admin", "interviewer")),
    session: AsyncSession = Depends(get_db_session),
) -> AnalyzeAcceptedResponse:
    """Queue asynchronous interview analysis atomically via transactional outbox."""
    ip_address = request.client.host if request.client else None
    req_payload = payload or AnalyzeInterviewRequest()
    task, _ = await TaskService(session).submit_interview_analysis(
        session_id=session_id,
        payload=req_payload,
        actor=actor,
        ip_address=ip_address,
    )
    return AnalyzeAcceptedResponse(
        task_id=task.id,
        session_id=session_id,
        status=task.status,
        progress=task.progress_pct,
        message=f"Analysis queued. Poll /api/v1/tasks/{task.id}.",
    )


@router.get("", response_model=InterviewListResponse)
async def list_interviews(
    status_filter: str | None = Query(default=None, alias="status"),
    job_role: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewListResponse:
    """List interviews scoped to the authenticated user's role and assignments."""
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


@router.get("/{session_id}", response_model=InterviewDetailResponse)
async def get_interview(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewDetailResponse:
    """Fetch an interview session after enforcing resource-level RBAC."""
    ip_address = request.client.host if request.client else None
    interview = await InterviewService(session).get_interview(
        session_id=session_id,
        actor=current_user,
        ip_address=ip_address,
    )
    return InterviewDetailResponse.model_validate(interview)


@router.get("/{session_id}/media", response_model=MediaDownloadResponse)
async def get_interview_media_url(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> MediaDownloadResponse:
    """Issue a short-lived presigned GET URL for authorized private media retrieval."""
    ip_address = request.client.host if request.client else None
    interview, download_url, expires_in = await InterviewService(
        session, storage=storage
    ).get_authorized_media_download_url(
        session_id=session_id,
        actor=current_user,
        ip_address=ip_address,
    )
    return MediaDownloadResponse(
        session_id=interview.session_id,
        download_url=download_url,
        expires_in=expires_in,
        filename=interview.original_filename,
        content_type=interview.content_type,
    )


@router.delete("/{session_id}")
async def delete_interview(
    session_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
    storage: S3StorageService = Depends(get_storage_service),
) -> dict[str, str]:
    """Soft-delete an interview session and remove its S3 object (Admin only)."""
    ip_address = request.client.host if request.client else None
    await InterviewService(session, storage=storage).delete_interview(
        session_id=session_id,
        actor=admin_user,
        ip_address=ip_address,
    )
    return {"message": f"Session {session_id} deleted successfully."}


@router.post(
    "/{session_id}/assignments",
    response_model=AssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def assign_interviewer(
    session_id: uuid.UUID,
    payload: AssignmentCreateRequest,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> AssignmentResponse:
    """Assign an interviewer to an interview session (Admin only)."""
    ip_address = request.client.host if request.client else None
    assignment = await InterviewService(session).assign_interviewer(
        session_id=session_id,
        user_id=payload.user_id,
        assignment_role=payload.assignment_role,
        actor=admin_user,
        ip_address=ip_address,
    )
    return AssignmentResponse.model_validate(assignment)


@router.delete(
    "/{session_id}/assignments/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_assignment(
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Revoke an interviewer's assignment from an interview session (Admin only)."""
    ip_address = request.client.host if request.client else None
    await InterviewService(session).revoke_assignment(
        session_id=session_id,
        user_id=user_id,
        actor=admin_user,
        ip_address=ip_address,
    )
