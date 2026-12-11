import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.repository import InterviewRepository
from app.modules.tasks.celery_app import QUEUE_AI, TASK_ANALYZE_INTERVIEW
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.schemas import AnalyzeInterviewRequest
from app.modules.tasks.state_machine import (
    TERMINAL_RETRYABLE_STATUSES,
    validate_task_transition,
)
from app.modules.users.models import User


class TaskService:
    """Handles atomic task submission, status retrieval, and controlled manual retries."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._repo = TaskRepository(session)
        self._interview_repo = InterviewRepository(session)
        self._access = InterviewAccessChecker(session)
        self._audit = AuditService(session)
        self._settings = settings or get_settings()

    async def submit_interview_analysis(
        self,
        *,
        session_id: uuid.UUID,
        payload: AnalyzeInterviewRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Task, bool]:
        """Atomically create Task + OutboxEvent for an uploaded interview.

        Returns (task, created_new).
        """
        interview = await self._interview_repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        await self._access.ensure_can_read(
            interview=interview, actor=actor, ip_address=ip_address
        )

        if interview.status == "pending_upload":
            raise BadRequestError(
                "Interview media upload has not been verified yet.",
                code="MEDIA_NOT_UPLOADED",
            )

        if payload.idempotency_key:
            existing_idem = await self._repo.get_by_idempotency_key(payload.idempotency_key)
            if existing_idem is not None:
                if existing_idem.interview_id != interview.id:
                    raise ConflictError(
                        "Idempotency key is already bound to a different interview.",
                        code="IDEMPOTENCY_KEY_CONFLICT",
                    )
                return existing_idem, False

        active_task = await self._repo.get_active_task_for_interview(
            interview.id, "interview_analysis"
        )
        if active_task is not None:
            raise ConflictError(
                "Analysis is already queued or in progress for this interview.",
                code="ANALYSIS_ALREADY_IN_PROGRESS",
            )

        job_role = (payload.job_role or interview.job_role).strip()
        experience_level = payload.experience_level or interview.experience_level

        task_id = uuid.uuid4()
        task = Task(
            id=task_id,
            interview_id=interview.id,
            triggered_by=actor.id,
            task_type="interview_analysis",
            idempotency_key=payload.idempotency_key,
            status="queued",
            current_stage="queued",
            progress_pct=0,
            attempt_count=0,
            max_attempts=self._settings.celery_task_max_retries,
            metadata_json={
                "session_id": str(interview.session_id),
                "job_role": job_role,
                "experience_level": experience_level,
            },
        )
        outbox_event = OutboxEvent(
            aggregate_type="task",
            aggregate_id=task_id,
            event_type=TASK_ANALYZE_INTERVIEW,
            queue_name=QUEUE_AI,
            payload_json={
                "task_id": str(task_id),
                "interview_id": str(interview.id),
                "session_id": str(interview.session_id),
                "job_role": job_role,
                "experience_level": experience_level,
            },
            status="pending",
        )

        interview.job_role = job_role
        interview.experience_level = experience_level
        interview.status = "queued"

        self._repo.add_task(task)
        self._repo.add_outbox_event(outbox_event)
        self._audit.stage_event(
            action="interview.analysis.queued",
            resource_type="task",
            resource_id=task_id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "interview_id": str(interview.id),
                "session_id": str(interview.session_id),
            },
        )

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "Analysis is already queued or in progress for this interview.",
                code="ANALYSIS_ALREADY_IN_PROGRESS",
            ) from exc

        await self._session.refresh(task)
        return task, True

    async def get_task_status(
        self,
        *,
        task_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> Task:
        task = await self._repo.get_by_id(task_id)
        if task is None:
            raise NotFoundError("Task not found.", code="TASK_NOT_FOUND")

        if actor.role == "admin":
            return task

        if task.interview is not None:
            if task.interview.deleted_at is not None:
                raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")
            await self._access.ensure_can_read(
                interview=task.interview, actor=actor, ip_address=ip_address
            )
            return task

        if task.triggered_by == actor.id:
            return task

        await self._audit.record_and_commit(
            action="authz.resource_denied",
            resource_type="task",
            resource_id=task.id,
            status="denied",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
        )
        raise ForbiddenError(
            "You do not have permission to access this task.",
            code="RESOURCE_ACCESS_DENIED",
        )

    async def retry_task(
        self,
        *,
        task_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> Task:
        task = await self._repo.get_by_id(task_id)
        if task is None:
            raise NotFoundError("Task not found.", code="TASK_NOT_FOUND")

        if actor.role != "admin":
            if task.interview is None:
                if task.triggered_by != actor.id:
                    await self._audit.record_and_commit(
                        action="authz.resource_denied",
                        resource_type="task",
                        resource_id=task.id,
                        status="denied",
                        actor_id=actor.id,
                        actor_role=actor.role,
                        ip_address=ip_address,
                    )
                    raise ForbiddenError(
                        "You do not have permission to retry this task.",
                        code="RESOURCE_ACCESS_DENIED",
                    )
            else:
                await self._access.ensure_can_read(
                    interview=task.interview, actor=actor, ip_address=ip_address
                )

        if task.interview is not None and task.interview.deleted_at is not None:
            raise BadRequestError(
                "Cannot retry task for a deleted interview.",
                code="INTERVIEW_DELETED",
            )

        if task.status not in TERMINAL_RETRYABLE_STATUSES:
            validate_task_transition(task.status, "queued")

        validate_task_transition(task.status, "queued")

        if task.interview is not None:
            active_task = await self._repo.get_active_task_for_interview(
                task.interview.id, task.task_type
            )
            if active_task is not None and active_task.id != task.id:
                raise ConflictError(
                    "Another active task is already running for this interview.",
                    code="ANALYSIS_ALREADY_IN_PROGRESS",
                )
            task.interview.status = "queued"

        task.status = "queued"
        task.current_stage = "queued"
        task.progress_pct = 0
        task.attempt_count = 0
        task.error_message = None
        task.worker_id = None
        task.heartbeat_at = None
        task.lease_expires_at = None
        task.started_at = None
        task.completed_at = None
        task.celery_task_id = None

        event_type = (
            TASK_ANALYZE_INTERVIEW
            if task.task_type == "interview_analysis"
            else str(task.task_type)
        )
        payload_json = dict(task.metadata_json or {})
        payload_json["task_id"] = str(task.id)
        if task.interview is not None:
            payload_json["interview_id"] = str(task.interview.id)
            payload_json["session_id"] = str(task.interview.session_id)

        outbox_event = OutboxEvent(
            aggregate_type="task",
            aggregate_id=task.id,
            event_type=event_type,
            queue_name=QUEUE_AI,
            payload_json=payload_json,
            status="pending",
        )
        self._repo.add_outbox_event(outbox_event)
        self._audit.stage_event(
            action="task.retried",
            resource_type="task",
            resource_id=task.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
        )
        await self._session.commit()
        await self._session.refresh(task)
        return task
