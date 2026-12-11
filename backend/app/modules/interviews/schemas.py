import uuid

from pydantic import BaseModel, ConfigDict


class InterviewSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    owner_id: uuid.UUID
    candidate_id: uuid.UUID | None
    job_role: str
    experience_level: str
    media_type: str
    status: str


class InterviewListResponse(BaseModel):
    sessions: list[InterviewSummary]
    count: int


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
