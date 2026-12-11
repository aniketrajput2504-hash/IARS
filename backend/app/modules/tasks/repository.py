import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, joinedload

from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.state_machine import ACTIVE_TASK_STATUSES


class TaskRepository:
    """Async data-access layer for Task and OutboxEvent records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add_task(self, task: Task) -> Task:
        self._session.add(task)
        return task

    def add_outbox_event(self, event: OutboxEvent) -> OutboxEvent:
        self._session.add(event)
        return event

    async def get_by_id(self, task_id: uuid.UUID) -> Task | None:
        stmt = (
            select(Task)
            .options(joinedload(Task.interview))
            .where(Task.id == task_id)
        )
        return await self._session.scalar(stmt)

    async def get_by_idempotency_key(self, idempotency_key: str) -> Task | None:
        stmt = (
            select(Task)
            .options(joinedload(Task.interview))
            .where(Task.idempotency_key == idempotency_key)
        )
        return await self._session.scalar(stmt)

    async def get_active_task_for_interview(
        self, interview_id: uuid.UUID, task_type: str = "interview_analysis"
    ) -> Task | None:
        stmt = select(Task).where(
            Task.interview_id == interview_id,
            Task.task_type == task_type,
            Task.status.in_(ACTIVE_TASK_STATUSES),
        )
        return await self._session.scalar(stmt)


class SyncTaskRepository:
    """Sync data-access layer used by Celery workers and the outbox relay."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, task_id: uuid.UUID) -> Task | None:
        stmt = (
            select(Task)
            .options(joinedload(Task.interview))
            .where(Task.id == task_id)
        )
        return self._session.scalar(stmt)

    def fetch_pending_outbox_ids(
        self, *, now: datetime, batch_size: int, dialect_name: str
    ) -> list[uuid.UUID]:
        stmt = (
            select(OutboxEvent.id)
            .where(
                (
                    (OutboxEvent.status == "pending")
                    & (OutboxEvent.available_at <= now)
                )
                | (
                    (OutboxEvent.status == "claimed")
                    & (OutboxEvent.claim_expires_at <= now)
                )
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
        )
        if dialect_name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        return list(self._session.scalars(stmt).all())
