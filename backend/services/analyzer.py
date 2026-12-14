"""Restored interview transcript analyzer (`P5-T4`).

Replaces the defective Anthropic resume-matching code that previously overwrote
this module, delegating directly to the Phase 5 `GeminiInterviewScorer` (`google-genai`,
configurable `GEMINI_MODEL=gemini-2.5-flash`). Resume matching remains scheduled
for Phase 6 inside `app/modules/resumes/`.
"""

import asyncio
from typing import Any

from app.modules.ai_pipeline.scorer import GeminiInterviewScorer


async def analyze_transcript(
    transcript: str,
    job_role: str = "Software Engineer",
    experience_level: str = "mid",
    audio_metrics: dict[str, Any] | None = None,
    job_requirements: str | None = None,
) -> dict[str, Any]:
    """Asynchronously evaluate an interview transcript using Google Gemini."""
    scorer = GeminiInterviewScorer()
    return await asyncio.to_thread(
        scorer.analyze,
        transcript=transcript,
        job_role=job_role,
        experience_level=experience_level,
        metrics=audio_metrics,
        job_requirements=job_requirements,
    )
