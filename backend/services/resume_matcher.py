"""Legacy prototype wrapper upgraded from deprecated google-generativeai to google-genai."""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.modules.resumes.extractor import extract_resume_text
from app.modules.resumes.matcher import GeminiResumeMatcher


def parse_resume_bytes(file_bytes: bytes, filename: str) -> str:
    """Extract text cleanly from validated `.pdf`, `.docx`, or `.txt` bytes."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    cfg = get_settings()
    return extract_resume_text(
        file_bytes,
        ext,
        max_pages=cfg.resume_max_pages,
        max_chars=cfg.resume_max_input_chars,
    )


def match_resume_with_job(
    resume_text: str,
    job_role: str,
    job_description: str,
) -> dict[str, Any]:
    """Run Gemini ATS resume matching using the unified google-genai matcher."""
    matcher = GeminiResumeMatcher(get_settings())
    result = matcher.match_resume_sync(
        resume_text=resume_text,
        job_role=job_role,
        job_description=job_description,
    )
    return result.output.model_dump()


def match_resume_with_interview(
    resume_text: str,
    transcript_text: str,
    job_role: str,
) -> dict[str, Any]:
    """Run Gemini resume-to-interview alignment using the unified google-genai matcher."""
    matcher = GeminiResumeMatcher(get_settings())
    result = matcher.match_with_interview_sync(
        resume_text=resume_text,
        transcript_text=transcript_text,
        job_role=job_role,
    )
    return result.output.model_dump()
