"""FastAPI router for asynchronous interview feedback email delivery."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.auth.dependencies import require_roles
from app.modules.notifications.schemas import SendEmailAcceptedResponse, SendEmailRequest
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User

router = APIRouter(prefix="/email", tags=["Notifications"])


@router.post(
    "/send",
    response_model=SendEmailAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_feedback_email(
    payload: SendEmailRequest,
    request: Request,
    actor: User = Depends(require_roles("admin", "interviewer")),
    session: AsyncSession = Depends(get_db_session),
) -> SendEmailAcceptedResponse:
    """Queue candidate-facing feedback email delivery via transactional outbox + Celery."""
    ip_address = request.client.host if request.client else None
    task, created = await NotificationService(session).queue_feedback_email(
        payload=payload,
        actor=actor,
        ip_address=ip_address,
    )
    msg = (
        f"Email delivery queued for {payload.to_email}"
        if created
        else f"Existing queued email task {task.id} returned idempotently"
    )
    return SendEmailAcceptedResponse(
        success=True,
        task_id=task.id,
        session_id=payload.session_id,
        status=task.status,
        message=msg,
    )
