import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.base_model import Base, JSONBType, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.modules.interviews.models import Interview
    from app.modules.users.models import User


class Resume(UUIDPrimaryKeyMixin, Base):
    """Uploaded candidate resume and ATS / interview alignment evaluation."""

    __tablename__ = "resumes"
    __table_args__ = (
        CheckConstraint(
            "match_score IS NULL OR (match_score >= 0 AND match_score <= 100)",
            name="resumes_match_score_range",
        ),
        Index("ix_resumes_interview_id", "interview_id"),
        Index("ix_resumes_uploaded_by_created", "uploaded_by", "created_at"),
    )

    interview_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("interviews.id", ondelete="SET NULL"), nullable=True
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    s3_bucket: Mapped[str] = mapped_column(String(128), nullable=False)
    s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    job_role: Mapped[str] = mapped_column(String(150), nullable=False)
    job_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_skills_json: Mapped[list[str]] = mapped_column(
        JSONBType, nullable=False, default=list
    )
    missing_skills_json: Mapped[list[str]] = mapped_column(
        JSONBType, nullable=False, default=list
    )
    recommendations_json: Mapped[list[str]] = mapped_column(
        JSONBType, nullable=False, default=list
    )
    evaluation_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    interview: Mapped["Interview | None"] = relationship(back_populates="resumes")
    uploader: Mapped["User"] = relationship(back_populates="uploaded_resumes")
