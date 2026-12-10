import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.base_model import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.modules.ai_pipeline.models import Metric, Report, Transcript
    from app.modules.resumes.models import Resume
    from app.modules.tasks.models import Task
    from app.modules.users.models import User


class Interview(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Core interview session and S3 media reference."""

    __tablename__ = "interviews"
    __table_args__ = (
        CheckConstraint(
            "experience_level IN ('junior', 'mid', 'senior', 'lead')",
            name="interviews_experience_level_valid",
        ),
        CheckConstraint(
            "media_type IN ('audio', 'video')",
            name="interviews_media_type_valid",
        ),
        CheckConstraint("file_size_bytes > 0", name="interviews_file_size_positive"),
        CheckConstraint(
            "status IN ('pending_upload', 'uploaded', 'queued', "
            "'processing', 'completed', 'failed', 'deleted')",
            name="interviews_status_valid",
        ),
        Index("ix_interviews_owner_status_created", "owner_id", "status", "created_at"),
        Index(
            "ix_interviews_candidate_active",
            "candidate_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    candidate_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    candidate_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    job_role: Mapped[str] = mapped_column(String(150), nullable=False, default="Software Engineer")
    experience_level: Mapped[str] = mapped_column(String(32), nullable=False, default="mid")
    media_type: Mapped[str] = mapped_column(String(16), nullable=False)
    s3_bucket: Mapped[str] = mapped_column(String(128), nullable=False)
    s3_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_upload")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    owner: Mapped["User"] = relationship(
        back_populates="owned_interviews", foreign_keys=[owner_id]
    )
    candidate: Mapped["User | None"] = relationship(
        back_populates="candidate_interviews", foreign_keys=[candidate_id]
    )
    assignments: Mapped[list["InterviewAssignment"]] = relationship(
        back_populates="interview", cascade="all, delete-orphan"
    )
    transcript: Mapped["Transcript | None"] = relationship(
        back_populates="interview", uselist=False, cascade="all, delete-orphan"
    )
    metric: Mapped["Metric | None"] = relationship(
        back_populates="interview", uselist=False, cascade="all, delete-orphan"
    )
    reports: Mapped[list["Report"]] = relationship(
        back_populates="interview", cascade="all, delete-orphan"
    )
    resumes: Mapped[list["Resume"]] = relationship(back_populates="interview")
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="interview", cascade="all, delete-orphan"
    )


class InterviewAssignment(UUIDPrimaryKeyMixin, Base):
    """Maps interviewers/reviewers to specific interviews for RBAC scoping."""

    __tablename__ = "interview_assignments"
    __table_args__ = (
        UniqueConstraint("interview_id", "user_id", name="uq_interview_assignments_interview_user"),
        CheckConstraint(
            "assignment_role IN ('lead_interviewer', 'panelist', 'reviewer')",
            name="interview_assignments_role_valid",
        ),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assignment_role: Mapped[str] = mapped_column(String(32), nullable=False)
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    interview: Mapped["Interview"] = relationship(back_populates="assignments")
    user: Mapped["User"] = relationship(
        back_populates="assignments", foreign_keys=[user_id]
    )
    assigner: Mapped["User | None"] = relationship(foreign_keys=[assigned_by])
