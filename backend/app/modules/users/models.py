from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.base_model import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.audit.models import AuditLog
    from app.modules.auth.models import RefreshToken
    from app.modules.interviews.models import Interview, InterviewAssignment
    from app.modules.resumes.models import Resume
    from app.modules.tasks.models import Task


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Platform user account and global RBAC role."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'recruiter', 'interviewer', 'candidate')",
            name="users_role_valid",
        ),
        Index("ix_users_role_active", "role", "is_active"),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="candidate")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    owned_interviews: Mapped[list["Interview"]] = relationship(
        back_populates="owner",
        foreign_keys="Interview.owner_id",
    )
    candidate_interviews: Mapped[list["Interview"]] = relationship(
        back_populates="candidate",
        foreign_keys="Interview.candidate_id",
    )
    assignments: Mapped[list["InterviewAssignment"]] = relationship(
        back_populates="user",
        foreign_keys="InterviewAssignment.user_id",
        cascade="all, delete-orphan",
    )
    uploaded_resumes: Mapped[list["Resume"]] = relationship(back_populates="uploader")
    triggered_tasks: Mapped[list["Task"]] = relationship(back_populates="trigger_user")
    audit_logs: Mapped[list["AuditLog"]] = relationship(back_populates="actor")
