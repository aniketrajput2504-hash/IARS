"""Canonical JSON report assembly and XML-escaped ReportLab PDF generator."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.modules.ai_pipeline.prompts import ADVISORY_NOTICE


def build_pdf_export_s3_key(*, raw_s3_key: str, interview_id: uuid.UUID, version: int) -> str:
    """Derive a private S3 key under the interview's prefix so S3 purge covers exports too."""
    parts = [p for p in (raw_s3_key or "").split("/") if p]
    if len(parts) >= 4 and parts[0] == "interviews":
        prefix = "/".join(parts[:4])
        return f"{prefix}/exports/report_v{version}.pdf"
    now = datetime.now(UTC)
    return f"interviews/{now:%Y}/{now:%m}/{interview_id}/exports/report_v{version}.pdf"


def build_canonical_report_payload(
    *,
    session_id: uuid.UUID,
    interview_id: uuid.UUID,
    job_role: str,
    experience_level: str,
    media_type: str,
    original_filename: str,
    duration_seconds: float,
    transcript_text: str,
    transcript_language: str,
    word_count: int,
    whisper_provider: str,
    whisper_model: str,
    metrics: dict[str, Any],
    ai_scores: dict[str, Any],
    version: int,
    pdf_s3_key: str,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the unified persistent report payload stored in PostgreSQL and exported as JSON/PDF."""
    ts = (generated_at or datetime.now(UTC)).isoformat()
    overall_score = int(ai_scores.get("overall_score", 0))
    recommended = bool(ai_scores.get("recommended_for_role", False))
    excerpt = (transcript_text or "")[:1200].strip()

    pause_info = metrics.get("pause_analysis") or {}
    emotion_profile = metrics.get("emotion_profile") or {
        "enabled": False,
        "primary_emotion": "disabled",
        "confidence_signal": "not_evaluated",
        "contributes_to_score": False,
    }

    summary = {
        "overall_score": overall_score,
        "job_role": job_role,
        "recommended": recommended,
        "primary_emotion": emotion_profile.get("primary_emotion", "disabled"),
        "speech_pace_wpm": metrics.get("speech_pace_wpm", 0.0),
        "speaking_pace_wpm": metrics.get("speaking_pace_wpm"),
        "filler_rate_pct": metrics.get("filler_rate_pct", 0.0),
        "word_count": word_count,
        "duration_seconds": duration_seconds,
        "assessment": ai_scores.get("summary", ""),
    }

    return {
        "session_id": str(session_id),
        "interview_id": str(interview_id),
        "version": version,
        "generated_at": ts,
        "job_role": job_role,
        "experience_level": experience_level,
        "overall_score": overall_score,
        "recommended_for_role": recommended,
        "interview_metadata": {
            "session_id": str(session_id),
            "interview_id": str(interview_id),
            "job_role": job_role,
            "experience_level": experience_level,
            "media_type": media_type,
            "original_filename": original_filename,
            "duration_seconds": duration_seconds,
        },
        "transcript_summary": {
            "word_count": word_count,
            "language": transcript_language,
            "provider": whisper_provider,
            "model_name": whisper_model,
            "excerpt": excerpt,
            "is_silent": word_count == 0,
        },
        "summary": summary,
        "scores": ai_scores.get("scores", {}),
        "technical_feedback": {
            "technical_assessment": ai_scores.get("technical_assessment", ""),
            "communication_feedback": ai_scores.get("communication_feedback", ""),
            "answer_relevance": ai_scores.get("answer_relevance", ""),
        },
        "strengths": list(ai_scores.get("strengths", [])),
        "weaknesses": list(ai_scores.get("weaknesses", [])),
        "improvement_tips": list(ai_scores.get("improvement_tips", [])),
        "supporting_evidence": list(ai_scores.get("supporting_evidence", [])),
        "assessment_limitations": list(ai_scores.get("assessment_limitations", [])),
        "audio_metrics": metrics,
        "audio": {
            "pace_wpm": metrics.get("speech_pace_wpm"),
            "speaking_pace_wpm": metrics.get("speaking_pace_wpm"),
            "filler_words": metrics.get("filler_word_analysis", {}),
            "pause_analysis": pause_info,
            "duration_sec": duration_seconds,
            "speaking_duration_sec": metrics.get("speaking_duration_seconds"),
        },
        "emotion_profile": emotion_profile,
        "model_metadata": {
            "gemini_model": ai_scores.get("model_name", ""),
            "prompt_version": ai_scores.get("prompt_version", ""),
            "rubric_version": ai_scores.get("rubric_version", ""),
            "metrics_algorithm_version": metrics.get("algorithm_version", "v1.0"),
            "whisper_provider": whisper_provider,
            "whisper_model": whisper_model,
            "latency_ms": ai_scores.get("latency_ms"),
        },
        "requires_human_review": True,
        "advisory_notice": ai_scores.get("advisory_notice", ADVISORY_NOTICE),
        "pdf_s3_key": pdf_s3_key,
    }


def _safe_text(value: Any, max_len: int = 2500) -> str:
    """Escape XML entities strictly so ReportLab Paragraph cannot execute markup tags."""
    raw = str(value if value is not None else "Unavailable")
    if len(raw) > max_len:
        raw = raw[:max_len] + "..."
    return escape(raw)


def generate_report_pdf_bytes(report_payload: dict[str, Any]) -> bytes:
    """Render an escaped, printable PDF evaluation report into bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        leftMargin=48,
        rightMargin=48,
        topMargin=48,
        bottomMargin=48,
        title="Interview Intelligence Advisory Report",
    )

    styles = getSampleStyleSheet()
    heading = styles["Heading2"]
    body = styles["BodyText"]
    small = ParagraphStyle(
        "SmallAdvisory",
        parent=body,
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#333333"),
    )

    elements: list[Any] = []
    elements.append(Paragraph("Interview Intelligence &amp; Analysis Report", styles["Title"]))
    elements.append(Spacer(1, 8))
    elements.append(
        Paragraph(
            f"<b>Advisory Notice:</b> "
            f"{_safe_text(report_payload.get('advisory_notice', ADVISORY_NOTICE))}",
            small,
        )
    )
    elements.append(Spacer(1, 12))

    meta = report_payload.get("interview_metadata", {})
    model_meta = report_payload.get("model_metadata", {})
    role_level = (
        f"{_safe_text(meta.get('job_role'))} ({_safe_text(meta.get('experience_level'))})"
    )
    model_line = (
        f"{_safe_text(model_meta.get('gemini_model'))} | "
        f"{_safe_text(model_meta.get('prompt_version'))} | "
        f"{_safe_text(model_meta.get('rubric_version'))}"
    )
    overview_rows = [
        ["Session ID", _safe_text(report_payload.get("session_id"))],
        ["Job Role / Level", role_level],
        ["Overall Score", f"{_safe_text(report_payload.get('overall_score'))} / 100"],
        ["Recommended (Advisory)", _safe_text(report_payload.get("recommended_for_role"))],
        ["Media Duration (s)", _safe_text(meta.get("duration_seconds"))],
        ["Models / Prompt / Rubric", model_line],
        ["Generated At (UTC)", _safe_text(report_payload.get("generated_at"))],
    ]
    overview_tbl = Table(overview_rows, colWidths=[150, 360])
    overview_tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    elements.append(overview_tbl)
    elements.append(Spacer(1, 14))

    tech = report_payload.get("technical_feedback", {})
    elements.append(Paragraph("Executive Summary &amp; Feedback", heading))
    summary_text = (report_payload.get("summary") or {}).get("assessment", "")
    for label, text_val in [
        ("Summary", summary_text),
        ("Technical Assessment", tech.get("technical_assessment", "")),
        ("Communication Feedback", tech.get("communication_feedback", "")),
        ("Answer Relevance", tech.get("answer_relevance", "")),
    ]:
        if text_val:
            elements.append(Paragraph(f"<b>{_safe_text(label)}:</b> {_safe_text(text_val)}", body))
            elements.append(Spacer(1, 4))

    scores = report_payload.get("scores") or {}
    if scores:
        elements.append(Spacer(1, 8))
        elements.append(Paragraph("Rubric Dimension Scores (1-10)", heading))
        score_rows = [["Dimension", "Score"]] + [
            [_safe_text(k), _safe_text(v)] for k, v in scores.items()
        ]
        score_tbl = Table(score_rows, colWidths=[260, 80])
        score_tbl.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                ]
            )
        )
        elements.append(score_tbl)

    audio = report_payload.get("audio") or {}
    pauses = audio.get("pause_analysis") or {}
    elements.append(Spacer(1, 10))
    elements.append(Paragraph("Communication Metrics", heading))
    filler_count = (audio.get("filler_words") or {}).get("total_filler_words", 0)
    pause_display = (
        pauses.get("pause_count") if pauses.get("available") else "Unavailable"
    )
    metric_rows = [
        ["Total Recording Duration (s)", _safe_text(audio.get("duration_sec"))],
        ["Speaking Duration (s)", _safe_text(audio.get("speaking_duration_sec") or "Unavailable")],
        ["Overall Speech Pace (WPM)", _safe_text(audio.get("pace_wpm"))],
        ["Speaking Pace (WPM)", _safe_text(audio.get("speaking_pace_wpm") or "Unavailable")],
        ["Total Filler Words", _safe_text(filler_count)],
        ["Pause Count", _safe_text(pause_display)],
    ]
    metric_tbl = Table(metric_rows, colWidths=[220, 290])
    metric_tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
            ]
        )
    )
    elements.append(metric_tbl)
    elements.append(Spacer(1, 10))

    for title_label, key in [
        ("Strengths", "strengths"),
        ("Areas for Improvement", "weaknesses"),
        ("Actionable Recommendations", "improvement_tips"),
        ("Assessment Limitations", "assessment_limitations"),
    ]:
        items = report_payload.get(key) or []
        if items:
            elements.append(Paragraph(_safe_text(title_label), heading))
            for item in items:
                elements.append(Paragraph(f"- {_safe_text(item)}", body))
            elements.append(Spacer(1, 6))

    evidence = report_payload.get("supporting_evidence") or []
    if evidence:
        elements.append(Paragraph("Supporting Transcript Evidence", heading))
        for cite in evidence:
            claim = _safe_text(cite.get("claim", ""))
            quote = _safe_text(cite.get("transcript_quote", ""))
            elements.append(Paragraph(f"- <b>{claim}</b>: &quot;{quote}&quot;", body))
        elements.append(Spacer(1, 6))

    excerpt = (report_payload.get("transcript_summary") or {}).get("excerpt") or ""
    if excerpt:
        elements.append(Paragraph("Transcript Excerpt", heading))
        elements.append(Paragraph(_safe_text(excerpt, max_len=1500), small))

    doc.build(elements)
    return buf.getvalue()
