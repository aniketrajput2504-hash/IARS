"""Pydantic request and response schemas for asynchronous email notification delivery."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class SendEmailRequest(BaseModel):
    """Request payload for POST /api/v1/email/send and legacy POST /api/email/send."""

    model_config = ConfigDict(extra="forbid")

    session_id: uuid.UUID
    to_email: EmailStr
    candidate_name: str | None = Field(default=None, min_length=1, max_length=255)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class SendEmailAcceptedResponse(BaseModel):
    """HTTP 202 response envelope for queued interview feedback emails."""

    success: bool = True
    task_id: uuid.UUID
    session_id: uuid.UUID
    status: str = "queued"
    message: str
