import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import get_current_active_user, require_roles
from app.modules.tasks.schemas import TaskRetryResponse, TaskStatusResponse
from app.modules.tasks.service import TaskService
from app.modules.users.models import User

router = APIRouter(prefix="/tasks", tags=["Tasks"])


@router.get("/{task_id}", response_model=TaskStatusResponse)
async def get_task_status(
    task_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
) -> TaskStatusResponse:
    """Retrieve persistent task status, stage, progress, and sanitized error state."""
    ip_address = request.client.host if request.client else None
    task = await TaskService(session).get_task_status(
        task_id=task_id,
        actor=current_user,
        ip_address=ip_address,
    )
    session_id = task.interview.session_id if task.interview is not None else None
    return TaskStatusResponse(
        task_id=task.id,
        interview_id=task.interview_id,
        session_id=session_id,
        task_type=task.task_type,
        status=task.status,
        current_stage=task.current_stage,
        progress=task.progress_pct,
        progress_pct=task.progress_pct,
        attempt_count=task.attempt_count,
        max_attempts=task.max_attempts,
        error_message=task.error_message,
        started_at=task.started_at,
        completed_at=task.completed_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.post(
    "/{task_id}/retry",
    response_model=TaskRetryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_task(
    task_id: uuid.UUID,
    request: Request,
    actor: User = Depends(require_roles("admin", "interviewer")),
    session: AsyncSession = Depends(get_db_session),
) -> TaskRetryResponse:
    """Re-queue a failed or dead-lettered task atomically via the transactional outbox."""
    ip_address = request.client.host if request.client else None
    task = await TaskService(session).retry_task(
        task_id=task_id,
        actor=actor,
        ip_address=ip_address,
    )
    session_id = task.interview.session_id if task.interview is not None else None
    return TaskRetryResponse(
        task_id=task.id,
        session_id=session_id,
        status=task.status,
        progress=task.progress_pct,
        attempt_count=task.attempt_count,
        message=f"Task {task.id} re-queued for execution.",
    )
