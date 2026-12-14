"""Pydantic schemas for resume ingestion, ATS matching, and interview alignment."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ResumeMatchOutput(BaseModel):
    """Strict schema validated against Gemini structured JSON for ATS resume matching."""

    model_config = ConfigDict(extra="ignore")

    match_score: float = Field(ge=0.0, le=100.0)
    matched_skills: list[str] = Field(default_factory=list, max_length=30)
    missing_skills: list[str] = Field(default_factory=list, max_length=30)
    recommendations: list[str] = Field(default_factory=list, max_length=20)
    experience_fit: str = Field(default="moderate", min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=2000)


class ResumeSessionAlignmentOutput(BaseModel):
    """Strict schema validated against Gemini JSON for resume vs. interview transcript."""

    model_config = ConfigDict(extra="ignore")

    alignment_score: float = Field(ge=0.0, le=100.0)
    strengths_confirmed: list[str] = Field(default_factory=list, max_length=20)
    gaps_or_discrepancies: list[str] = Field(default_factory=list, max_length=20)
    follow_up_questions: list[str] = Field(default_factory=list, max_length=15)
    summary: str = Field(min_length=1, max_length=2000)
    assessment_limitations: list[str] = Field(default_factory=list, max_length=10)


class ResumeUploadMatchResponse(BaseModel):
    """Response returned by POST /api/v1/resumes/upload-and-match and legacy parity route."""

    resume_id: uuid.UUID
    job_role: str
    match_score: float
    matched_skills: list[str]
    missing_skills: list[str]
    recommendations: list[str]
    experience_fit: str | None = None
    summary: str | None = None
    s3_key: str
    original_filename: str
    created_at: datetime


class ResumeMatchWithSessionResponse(BaseModel):
    """Response returned by POST /api/v1/resumes/match-with-session and legacy parity route."""

    session_id: uuid.UUID
    resume_id: uuid.UUID
    job_role: str
    resume_interview_alignment: dict[str, Any]
    s3_key: str
    created_at: datetime
