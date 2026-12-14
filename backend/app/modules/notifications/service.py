"""Application service queueing authorized, released feedback emails via transactional outbox."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.ai_pipeline.models import Report
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.repository import InterviewRepository
from app.modules.notifications.policy import (
    extract_released_candidate_feedback,
    is_recipient_authorized,
    normalize_email,
)
from app.modules.notifications.renderer import sanitize_header_text
from app.modules.notifications.schemas import SendEmailRequest
from app.modules.tasks.celery_app import QUEUE_NOTIFICATIONS, TASK_SEND_NOTIFICATION
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.repository import TaskRepository
from app.modules.users.models import User
from app.modules.users.repository import UserRepository


class NotificationService:
    """Enforces release + recipient authorization and stages atomic outbox email tasks."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._settings = settings or get_settings()
        self._interview_repo = InterviewRepository(session)
        self._user_repo = UserRepository(session)
        self._task_repo = TaskRepository(session)
        self._access = InterviewAccessChecker(session)
        self._audit = AuditService(session)

    async def queue_feedback_email(
        self,
        *,
        payload: SendEmailRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Task, bool]:
        """Validate policies and atomically enqueue an email delivery task via OutboxEvent."""
        interview = await self._interview_repo.get_active_by_session_id(payload.session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        await self._access.ensure_can_read(
            interview=interview, actor=actor, ip_address=ip_address
        )

        report = await self._session.scalar(
            select(Report)
            .where(Report.interview_id == interview.id)
            .order_by(Report.version.desc())
            .limit(1)
        )
        if report is None:
            raise NotFoundError(
                "No analysis report exists for this interview session.",
                code="REPORT_NOT_FOUND",
            )

        released_feedback = extract_released_candidate_feedback(report)
        if released_feedback is None:
            await self._audit.record_and_commit(
                action="email.send_denied",
                resource_type="report",
                resource_id=report.id,
                status="denied",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(interview.session_id),
                    "interview_id": str(interview.id),
                    "release_status": report.release_status,
                    "reason": "report_not_released",
                    "outcome": "denied",
                },
            )
            raise ConflictError(
                "Candidate feedback must be explicitly released before emailing the candidate.",
                code="REPORT_NOT_RELEASED",
            )

        candidate_user_email: str | None = None
        if interview.candidate_id is not None:
            cand_user = await self._user_repo.get_by_id(interview.candidate_id)
            if cand_user is not None:
                candidate_user_email = cand_user.email

        normalized_to = normalize_email(str(payload.to_email))
        if not is_recipient_authorized(
            to_email=normalized_to,
            interview=interview,
            candidate_user_email=candidate_user_email,
        ):
            await self._audit.record_and_commit(
                action="email.recipient_denied",
                resource_type="interview",
                resource_id=interview.id,
                status="denied",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(interview.session_id),
                    "interview_id": str(interview.id),
                    "recipient_domain": normalized_to.rsplit("@", 1)[-1],
                    "reason": "recipient_mismatch_or_unrecorded",
                    "outcome": "denied",
                },
            )
            raise ForbiddenError(
                "Recipient email is not authorized for this interview candidate.",
                code="RECIPIENT_NOT_AUTHORIZED",
            )

        if (
            self._settings.environment == "production"
            and (self._settings.email_provider or "").strip().lower() == "mock"
        ):
            raise BadRequestError(
                "Mock email delivery cannot be queued in production.",
                code="EMAIL_PROVIDER_INVALID",
            )

        if payload.idempotency_key:
            existing = await self._task_repo.get_by_idempotency_key(payload.idempotency_key)
            if existing is not None:
                if existing.interview_id != interview.id or existing.task_type != "email_report":
                    raise ConflictError(
                        "Idempotency key is already bound to a different task.",
                        code="IDEMPOTENCY_KEY_CONFLICT",
                    )
                return existing, False

        active_task = await self._task_repo.get_active_task_for_interview(
            interview.id, "email_report"
        )
        if active_task is not None:
            raise ConflictError(
                "An email delivery task is already queued or in progress for this interview.",
                code="EMAIL_ALREADY_IN_PROGRESS",
            )

        display_name = sanitize_header_text(
            payload.candidate_name or interview.candidate_name or "Candidate",
            max_len=120,
        ) or "Candidate"

        task_id = uuid.uuid4()
        task = Task(
            id=task_id,
            interview_id=interview.id,
            triggered_by=actor.id,
            task_type="email_report",
            idempotency_key=payload.idempotency_key,
            status="queued",
            current_stage="queued",
            progress_pct=0,
            attempt_count=0,
            max_attempts=3,
            metadata_json={
                "to_email": normalized_to,
                "candidate_name": display_name,
                "report_id": str(report.id),
                "report_version": report.version,
            },
        )
        outbox = OutboxEvent(
            aggregate_type="task",
            aggregate_id=task_id,
            event_type=TASK_SEND_NOTIFICATION,
            queue_name=QUEUE_NOTIFICATIONS,
            payload_json={
                "task_id": str(task_id),
                "interview_id": str(interview.id),
                "session_id": str(interview.session_id),
                "report_id": str(report.id),
                "to_email": normalized_to,
            },
            status="pending",
        )
        self._task_repo.add_task(task)
        self._task_repo.add_outbox_event(outbox)
        self._audit.stage_event(
            action="email.send_queued",
            resource_type="task",
            resource_id=task_id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "task_id": str(task_id),
                "session_id": str(interview.session_id),
                "interview_id": str(interview.id),
                "report_id": str(report.id),
                "recipient_domain": normalized_to.rsplit("@", 1)[-1],
                "outcome": "queued",
            },
        )
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if payload.idempotency_key:
                existing = await self._task_repo.get_by_idempotency_key(payload.idempotency_key)
                if existing is not None and existing.interview_id == interview.id:
                    return existing, False
            raise ConflictError(
                "Could not enqueue email task due to concurrent conflict.",
                code="EMAIL_ENQUEUE_CONFLICT",
            ) from exc

        await self._session.refresh(task)
        return task, True
