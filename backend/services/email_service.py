"""Legacy prototype wrapper upgraded to autoescaped feedback rendering + real SMTP/SES."""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.modules.interviews.schemas import CandidateReleasedFeedbackSchema
from app.modules.notifications.renderer import render_candidate_feedback_email
from app.modules.notifications.sender import build_email_sender


def send_feedback_email_sync(
    *,
    to_email: str,
    candidate_name: str,
    job_role: str,
    candidate_feedback: dict[str, Any],
) -> dict[str, Any]:
    """Render strictly allowlisted candidate feedback and dispatch via configured sender."""
    feedback = CandidateReleasedFeedbackSchema.model_validate(candidate_feedback)
    rendered = render_candidate_feedback_email(
        feedback=feedback,
        candidate_name=candidate_name,
        job_role=job_role,
    )
    sender = build_email_sender(get_settings())
    result = sender.send_email(
        to_email=to_email,
        subject=rendered.subject,
        html_body=rendered.html_body,
        text_body=rendered.text_body,
    )
    return {
        "success": True,
        "provider": result.provider,
        "message_id": result.message_id,
    }
