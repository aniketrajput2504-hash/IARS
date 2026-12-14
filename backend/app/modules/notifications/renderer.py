"""Autoescaped Jinja2 email rendering strictly from released candidate-facing feedback."""

from __future__ import annotations

import re
from dataclasses import dataclass

from jinja2 import Environment, select_autoescape

from app.modules.interviews.schemas import CandidateReleasedFeedbackSchema

_JINJA_ENV = Environment(autoescape=select_autoescape(["html", "xml"]))

_FEEDBACK_HTML_TEMPLATE = _JINJA_ENV.from_string(
    """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{{ subject }}</title>
</head>
<body style="font-family: Arial, sans-serif; color: #1f2937; line-height: 1.5; max-width: 680px;">
  <h2 style="color: #111827; margin-bottom: 8px;">Interview Feedback Summary</h2>
  <p>Hello {{ candidate_name }},</p>
  <p>
    Your interview feedback for <strong>{{ job_role }}</strong> has been released for your review.
  </p>

  {% if feedback.overall_score is not none %}
  <p><strong>Overall Advisory Score:</strong> {{ feedback.overall_score }}/100</p>
  {% endif %}

  {% if feedback.strengths %}
  <h3>Strengths</h3>
  <ul>
    {% for item in feedback.strengths %}
    <li>{{ item }}</li>
    {% endfor %}
  </ul>
  {% endif %}

  {% if feedback.areas_for_improvement %}
  <h3>Areas for Improvement</h3>
  <ul>
    {% for item in feedback.areas_for_improvement %}
    <li>{{ item }}</li>
    {% endfor %}
  </ul>
  {% endif %}

  {% if feedback.recommendations %}
  <h3>Actionable Recommendations</h3>
  <ul>
    {% for item in feedback.recommendations %}
    <li>{{ item }}</li>
    {% endfor %}
  </ul>
  {% endif %}

  {% if metrics_items %}
  <h3>Communication Highlights</h3>
  <ul>
    {% for key, val in metrics_items.items() %}
    <li><strong>{{ key }}:</strong> {{ val }}</li>
    {% endfor %}
  </ul>
  {% endif %}

  {% if feedback.assessment_limitations %}
  <h3>Assessment Limitations</h3>
  <ul>
    {% for item in feedback.assessment_limitations %}
    <li>{{ item }}</li>
    {% endfor %}
  </ul>
  {% endif %}

  <hr style="border: none; border-top: 1px solid #e5e7eb; margin: 20px 0;" />
  <p style="font-size: 12px; color: #6b7280;">{{ feedback.advisory_notice }}</p>
</body>
</html>
"""
)


@dataclass(slots=True)
class RenderedEmail:
    """Rendered email subject, autoescaped HTML body, and plain-text body."""

    subject: str
    html_body: str
    text_body: str


def sanitize_header_text(value: str, *, max_len: int = 200) -> str:
    """Strip CR/LF and control bytes to prevent SMTP/MIME header injection."""
    cleaned = re.sub(r"[\r\n\x00-\x1f\x7f]+", " ", value or "").strip()
    return cleaned[:max_len]


def render_candidate_feedback_email(
    *,
    feedback: CandidateReleasedFeedbackSchema,
    candidate_name: str,
    job_role: str,
) -> RenderedEmail:
    """Render candidate email strictly from allowlisted `CandidateReleasedFeedbackSchema`."""
    safe_name = sanitize_header_text(candidate_name or "Candidate", max_len=120) or "Candidate"
    safe_role = sanitize_header_text(job_role or "Interview", max_len=120) or "Interview"
    subject = sanitize_header_text(f"Your Interview Feedback — {safe_role}", max_len=200)

    metrics_items = feedback.communication_metrics.model_dump(exclude_none=True)
    html_body = _FEEDBACK_HTML_TEMPLATE.render(
        subject=subject,
        candidate_name=safe_name,
        job_role=safe_role,
        feedback=feedback,
        metrics_items=metrics_items,
    )

    lines = [
        f"Hello {safe_name},",
        "",
        f"Your interview feedback for {safe_role} has been released for your review.",
    ]
    if feedback.overall_score is not None:
        lines.extend(["", f"Overall Advisory Score: {feedback.overall_score}/100"])
    if feedback.strengths:
        lines.extend(["", "Strengths:"])
        lines.extend(f"- {item}" for item in feedback.strengths)
    if feedback.areas_for_improvement:
        lines.extend(["", "Areas for Improvement:"])
        lines.extend(f"- {item}" for item in feedback.areas_for_improvement)
    if feedback.recommendations:
        lines.extend(["", "Actionable Recommendations:"])
        lines.extend(f"- {item}" for item in feedback.recommendations)
    if feedback.assessment_limitations:
        lines.extend(["", "Assessment Limitations:"])
        lines.extend(f"- {item}" for item in feedback.assessment_limitations)
    lines.extend(["", feedback.advisory_notice])

    return RenderedEmail(
        subject=subject,
        html_body=html_body,
        text_body="\n".join(lines),
    )
