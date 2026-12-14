import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

ExperienceLevel = Literal["junior", "mid", "senior", "lead"]


class PresignUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=3, max_length=128)
    file_size_bytes: int = Field(gt=0)
    job_role: str = Field(default="Software Engineer", min_length=1, max_length=150)
    experience_level: ExperienceLevel = "mid"
    candidate_name: str | None = Field(default=None, max_length=150)
    candidate_email: EmailStr | None = None
    candidate_consent: bool = False


class PresignUploadResponse(BaseModel):
    session_id: uuid.UUID
    interview_id: uuid.UUID
    upload_url: str
    upload_headers: dict[str, str]
    s3_key: str
    expires_in: int
    status: str = "pending_upload"


class UploadConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: uuid.UUID


class UploadCompleteResponse(BaseModel):
    session_id: uuid.UUID
    interview_id: uuid.UUID
    filename: str
    file_path: str
    s3_key: str
    file_size_bytes: int
    status: str
    message: str


class LegacyUploadResponse(BaseModel):
    session_id: str
    filename: str
    file_path: str
    message: str


class InterviewSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    owner_id: uuid.UUID
    candidate_id: uuid.UUID | None
    candidate_name: str | None
    job_role: str
    experience_level: str
    media_type: str
    original_filename: str
    file_size_bytes: int
    status: str
    created_at: datetime
    updated_at: datetime


class InterviewDetailResponse(InterviewSummary):
    candidate_email: str | None
    s3_bucket: str
    s3_key: str
    content_type: str
    file_sha256: str | None
    latest_overall_score: int | None = None
    latest_report: dict[str, Any] | None = None


class CandidateCommunicationMetricsSchema(BaseModel):
    """Explicitly allowlisted candidate-safe communication metrics."""

    model_config = ConfigDict(extra="forbid")

    speech_pace_wpm: float | None = None
    speaking_pace_wpm: float | None = None
    filler_rate_pct: float | None = None
    total_filler_words: int | None = None
    total_recording_duration_seconds: float | None = None
    speaking_duration_seconds: float | None = None
    pause_count: int | None = None
    avg_pause_duration_seconds: float | None = None
    vocabulary_ttr: float | None = None


class CandidateReleasedFeedbackSchema(BaseModel):
    """Strict allowlisted candidate-facing feedback when explicitly released.

    Excludes transcript summaries, raw transcript quotes, unreleased rubric details,
    internal interviewer notes, AI prompts/model debug metadata, and internal S3 paths.
    """

    model_config = ConfigDict(extra="forbid")

    report_id: uuid.UUID
    version: int
    generated_at: str
    released_at: str | None = None
    overall_score: int | None = None
    recommended_for_role: bool | None = None
    scores: dict[str, int | float] | None = None
    communication_metrics: CandidateCommunicationMetricsSchema
    strengths: list[str]
    areas_for_improvement: list[str]
    recommendations: list[str]
    assessment_limitations: list[str]
    advisory_notice: str
    requires_human_review: bool = True


class ReportReleaseRequest(BaseModel):
    """Request payload for approving candidate feedback release."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=300)
    include_scores: bool = True
    approved_areas_for_improvement: list[str] | None = None
    approved_recommendations: list[str] | None = None


class ReportRevokeRequest(BaseModel):
    """Request payload for revoking candidate access to a previously released report."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=300)


class ReportReleaseResponse(BaseModel):
    """Response envelope for report release and revocation endpoints."""

    session_id: uuid.UUID
    report_id: uuid.UUID
    version: int
    release_status: Literal["pending", "released", "revoked"]
    released_at: datetime | None = None
    released_by: uuid.UUID | None = None
    revoked_at: datetime | None = None
    revoked_by: uuid.UUID | None = None
    idempotent: bool = False
    candidate_feedback: CandidateReleasedFeedbackSchema | None = None
    note: str | None = None


class CandidateInterviewDetailResponse(BaseModel):
    """Strict allowlisted interview detail schema returned when actor role is candidate."""

    model_config = ConfigDict(extra="forbid")

    session_id: uuid.UUID
    interview_id: uuid.UUID
    job_role: str
    experience_level: str
    media_type: str
    original_filename: str
    file_size_bytes: int
    status: str
    created_at: datetime
    updated_at: datetime
    report_released: bool = False
    candidate_feedback: CandidateReleasedFeedbackSchema | None = None


class CandidateDashboardReportSchema(BaseModel):
    """Strict allowlisted legacy dashboard payload for candidate callers."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    generated_at: str
    job_role: str
    experience_level: str
    media_type: str
    original_filename: str
    file_size_bytes: int
    status: str
    report_released: bool = False
    candidate_feedback: CandidateReleasedFeedbackSchema | None = None


class CandidateDashboardDetailResponse(BaseModel):
    """Legacy dashboard detail envelope scoped strictly for candidate callers."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    report: CandidateDashboardReportSchema


class TranscriptResponse(BaseModel):
    session_id: uuid.UUID
    interview_id: uuid.UUID
    language: str
    provider: str
    model_name: str
    word_count: int
    duration_seconds: float
    is_silent: bool
    full_text: str
    segments: list[dict[str, Any]]
    created_at: datetime


class ReportExportPdfUrlResponse(BaseModel):
    session_id: uuid.UUID
    report_id: uuid.UUID
    version: int
    format: Literal["pdf"] = "pdf"
    filename: str
    download_url: str
    expires_in: int


class InterviewListResponse(BaseModel):
    sessions: list[InterviewSummary]
    count: int
    total: int
    page: int
    page_size: int


class MediaDownloadResponse(BaseModel):
    session_id: uuid.UUID
    download_url: str
    expires_in: int
    filename: str
    content_type: str


class LegacyDashboardDetailResponse(BaseModel):
    session_id: str
    report: dict[str, Any]


class AssignmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    assignment_role: str = "panelist"


class AssignmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    interview_id: uuid.UUID
    user_id: uuid.UUID
    assignment_role: str
    assigned_by: uuid.UUID | None
