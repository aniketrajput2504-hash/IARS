"""Shared authorization and report-release policy checks for email notifications."""

from __future__ import annotations

from typing import Any

from app.modules.ai_pipeline.models import Report
from app.modules.interviews.models import Interview
from app.modules.interviews.schemas import CandidateReleasedFeedbackSchema


def normalize_email(email: str | None) -> str:
    """Return canonical lowercase trimmed email string."""
    return (email or "").strip().lower()


def resolve_authorized_recipient_emails(
    *,
    interview: Interview,
    candidate_user_email: str | None = None,
) -> set[str]:
    """Return all email addresses belonging to the interview's recorded candidate."""
    allowed: set[str] = set()
    if interview.candidate_email:
        norm = normalize_email(interview.candidate_email)
        if norm:
            allowed.add(norm)
    if candidate_user_email:
        norm = normalize_email(candidate_user_email)
        if norm:
            allowed.add(norm)
    return allowed


def is_recipient_authorized(
    *,
    to_email: str,
    interview: Interview,
    candidate_user_email: str | None = None,
) -> bool:
    """Verify target email matches the recorded candidate identity (fail closed when empty)."""
    normalized_target = normalize_email(to_email)
    if not normalized_target:
        return False
    allowed = resolve_authorized_recipient_emails(
        interview=interview,
        candidate_user_email=candidate_user_email,
    )
    return normalized_target in allowed


def extract_released_candidate_feedback(
    report: Report | None,
) -> CandidateReleasedFeedbackSchema | None:
    """Return validated candidate-facing feedback only when report release is active."""
    if report is None:
        return None
    if report.release_status != "released" or report.candidate_feedback_json is None:
        return None
    payload: dict[str, Any] = dict(report.candidate_feedback_json)
    return CandidateReleasedFeedbackSchema.model_validate(payload)
