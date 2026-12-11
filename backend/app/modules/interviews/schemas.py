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
