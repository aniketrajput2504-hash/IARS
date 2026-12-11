import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.interviews.schemas import (
    AssignmentCreateRequest,
    AssignmentResponse,
    InterviewListResponse,
    InterviewSummary,
)
from app.modules.interviews.service import InterviewService
from app.modules.users.models import User

router = APIRouter(prefix="/interviews", tags=["Interviews"])


@router.get("", response_model=InterviewListResponse)
async def list_interviews(
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewListResponse:
    """List interviews scoped to the authenticated user's role and assignments."""
    items = await InterviewService(session).list_interviews(actor=current_user)
    return InterviewListResponse(
        sessions=[InterviewSummary.model_validate(item) for item in items],
        count=len(items),
    )


@router.get("/{session_id}", response_model=InterviewSummary)
async def get_interview(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> InterviewSummary:
    """Fetch an interview session after enforcing resource-level RBAC."""
    ip_address = request.client.host if request.client else None
    interview = await InterviewService(session).get_interview(
        session_id=session_id,
        actor=current_user,
        ip_address=ip_address,
    )
    return InterviewSummary.model_validate(interview)


@router.delete("/{session_id}")
async def delete_interview(
    session_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    """Soft-delete an interview session (Admin only)."""
    ip_address = request.client.host if request.client else None
    await InterviewService(session).delete_interview(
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
