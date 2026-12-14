import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.base_model import Base, JSONBType, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.modules.interviews.models import Interview


class Transcript(UUIDPrimaryKeyMixin, Base):
    """Speech-to-text transcript and Whisper segment timestamps for an interview."""

    __tablename__ = "transcripts"

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("interviews.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    full_text: Mapped[str] = mapped_column(Text, nullable=False)
    segments_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONBType, nullable=False, default=list
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="groq")
    model_name: Mapped[str] = mapped_column(String(64), nullable=False, default="whisper-large-v3")
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    interview: Mapped["Interview"] = relationship(back_populates="transcript")


class Metric(UUIDPrimaryKeyMixin, Base):
    """Deterministic linguistic, acoustic, and emotional signals for an interview."""

    __tablename__ = "metrics"
    __table_args__ = (Index("ix_metrics_speech_pace_wpm", "speech_pace_wpm"),)

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("interviews.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    speech_pace_wpm: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    filler_rate_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_filler_words: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pause_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_pause_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    vocabulary_ttr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    primary_emotion: Mapped[str] = mapped_column(String(64), nullable=False, default="neutral")
    confidence_signal: Mapped[str] = mapped_column(String(32), nullable=False, default="medium")
    filler_breakdown_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    audio_metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    emotion_profile_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    interview: Mapped["Interview"] = relationship(back_populates="metric")


class Report(UUIDPrimaryKeyMixin, Base):
    """Versioned LLM evaluation output and presentation report."""

    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("interview_id", "version", name="uq_reports_interview_version"),
        CheckConstraint(
            "overall_score BETWEEN 0 AND 100",
            name="reports_overall_score_range",
        ),
        CheckConstraint(
            "release_status IN ('pending', 'released', 'revoked')",
            name="reports_release_status_valid",
        ),
        Index("ix_reports_overall_score", "overall_score"),
        Index("ix_reports_interview_release_status", "interview_id", "release_status"),
        Index(
            "ix_reports_dimension_scores_gin",
            "dimension_scores_json",
            postgresql_using="gin",
        ),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("interviews.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    overall_score: Mapped[int] = mapped_column(Integer, nullable=False)
    recommended_for_role: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    dimension_scores_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    strengths_json: Mapped[list[str]] = mapped_column(JSONBType, nullable=False, default=list)
    weaknesses_json: Mapped[list[str]] = mapped_column(JSONBType, nullable=False, default=list)
    improvement_tips_json: Mapped[list[str]] = mapped_column(
        JSONBType, nullable=False, default=list
    )
    full_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, nullable=False, default=dict
    )
    release_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    candidate_feedback_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONBType, nullable=True, default=None
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    interview: Mapped["Interview"] = relationship(back_populates="reports")
