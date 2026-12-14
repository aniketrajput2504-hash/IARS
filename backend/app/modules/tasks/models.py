import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.base_model import Base, JSONBType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.modules.interviews.models import Interview
    from app.modules.users.models import User


class Task(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tracks asynchronous Celery job lifecycle, stage progress, heartbeats, and retries."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "task_type IN ('interview_analysis', 'resume_match', 'email_report', 's3_purge')",
            name="tasks_type_valid",
        ),
        CheckConstraint(
            "status IN ('queued', 'processing', 'retrying', 'completed', "
            "'failed', 'dead_lettered', 'cancelled')",
            name="tasks_status_valid",
        ),
        CheckConstraint(
            "progress_pct BETWEEN 0 AND 100",
            name="tasks_progress_range",
        ),
        Index("ix_tasks_interview_created", "interview_id", "created_at"),
        Index("ix_tasks_status_updated", "status", "updated_at"),
        Index(
            "ix_tasks_processing_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'processing'"),
            sqlite_where=text("status = 'processing'"),
        ),
        Index(
            "uq_tasks_active_interview_type",
            "interview_id",
            "task_type",
            unique=True,
            postgresql_where=text(
                "interview_id IS NOT NULL AND status IN ('queued', 'processing', 'retrying')"
            ),
            sqlite_where=text(
                "interview_id IS NOT NULL AND status IN ('queued', 'processing', 'retrying')"
            ),
        ),
    )

    interview_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("interviews.id", ondelete="CASCADE"), nullable=True
    )
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    task_type: Mapped[str] = mapped_column(String(48), nullable=False)
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    current_stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    interview: Mapped["Interview | None"] = relationship(back_populates="tasks")
    trigger_user: Mapped["User | None"] = relationship(back_populates="triggered_tasks")


class OutboxEvent(UUIDPrimaryKeyMixin, Base):
    """Transactional outbox ensuring atomic PostgreSQL writes and leased Celery dispatch."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'claimed', 'dispatched', 'failed')",
            name="outbox_events_status_valid",
        ),
        Index(
            "ix_outbox_events_pending",
            "available_at",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "ix_outbox_events_claimed_expires",
            "claim_expires_at",
            postgresql_where=text("status = 'claimed'"),
        ),
    )

    aggregate_type: Mapped[str] = mapped_column(String(48), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    queue_name: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
