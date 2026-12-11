import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExperienceLevel = Literal["junior", "mid", "senior", "lead"]


class AnalyzeInterviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_role: str | None = Field(default=None, min_length=1, max_length=150)
    experience_level: ExperienceLevel | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class AnalyzeAcceptedResponse(BaseModel):
    task_id: uuid.UUID
    session_id: uuid.UUID
    status: str = "queued"
    progress: int = 0
    message: str


class TaskStatusResponse(BaseModel):
    task_id: uuid.UUID
    interview_id: uuid.UUID | None
    session_id: uuid.UUID | None
    task_type: str
    status: str
    current_stage: str | None
    progress: int
    progress_pct: int
    attempt_count: int
    max_attempts: int
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskRetryResponse(BaseModel):
    task_id: uuid.UUID
    session_id: uuid.UUID | None
    status: str = "queued"
    progress: int = 0
    attempt_count: int = 0
    message: str


class LegacyAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: uuid.UUID
    job_role: str = Field(default="Software Engineer", min_length=1, max_length=150)
    experience_level: ExperienceLevel = "mid"
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
