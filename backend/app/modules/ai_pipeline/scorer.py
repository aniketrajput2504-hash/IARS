"""P5-T4: Gemini interview analyzer using google-genai, versioned rubrics & Pydantic."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import (
    InterviewScorerPort,
    PermanentTaskError,
    TransientTaskError,
)
from app.modules.ai_pipeline.prompts import (
    ADVISORY_NOTICE,
    RUBRIC_VERSION,
    build_analysis_user_prompt,
    get_prompt_template,
)
from app.modules.tasks.outbox_relay import sanitize_error_message

logger = get_logger(__name__)


class GeminiClientProtocol(Protocol):
    """Minimal protocol satisfied by `google.genai.Client` and unit-test doubles."""

    @property
    def models(self) -> Any: ...


class EvidenceCitation(BaseModel):
    """Grounding citation linking an evaluation claim to observed transcript evidence."""

    claim: str = Field(min_length=1, max_length=500)
    transcript_quote: str = Field(min_length=1, max_length=500)
    metric_reference: str | None = Field(default=None, max_length=120)


class RubricDimensionScores(BaseModel):
    """Eight documented rubric dimensions scored 1–10."""

    communication_clarity: int = Field(ge=1, le=10)
    technical_knowledge: int = Field(ge=1, le=10)
    problem_solving: int = Field(ge=1, le=10)
    confidence: int = Field(ge=1, le=10)
    cultural_fit: int = Field(ge=1, le=10)
    leadership_potential: int = Field(ge=1, le=10)
    conciseness: int = Field(ge=1, le=10)
    relevance_of_answers: int = Field(ge=1, le=10)


class GeminiAnalysisOutput(BaseModel):
    """Strict structured JSON schema validated against Gemini responses."""

    scores: RubricDimensionScores
    overall_score: int = Field(ge=0, le=100)
    recommended_for_role: bool
    summary: str = Field(min_length=1, max_length=3000)
    technical_assessment: str = Field(min_length=1, max_length=3000)
    communication_feedback: str = Field(min_length=1, max_length=3000)
    answer_relevance: str = Field(min_length=1, max_length=2000)
    strengths: list[str] = Field(min_length=1, max_length=12)
    weaknesses: list[str] = Field(min_length=1, max_length=12)
    improvement_tips: list[str] = Field(min_length=1, max_length=12)
    supporting_evidence: list[EvidenceCitation] = Field(min_length=1, max_length=10)
    assessment_limitations: list[str] = Field(min_length=1, max_length=8)


def _strip_json_fences(raw_text: str) -> str:
    stripped = (raw_text or "").strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _parse_and_validate_response(response: Any) -> GeminiAnalysisOutput:
    """Validate Gemini structured output using Pydantic without executing unsafe parsing."""
    parsed = getattr(response, "parsed", None)
    if parsed is not None:
        if isinstance(parsed, GeminiAnalysisOutput):
            return parsed
        return GeminiAnalysisOutput.model_validate(parsed)

    raw_text = getattr(response, "text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Gemini returned an empty response.")

    cleaned = _strip_json_fences(raw_text)
    data = json.loads(cleaned)
    return GeminiAnalysisOutput.model_validate(data)


def _empty_transcript_evaluation(
    *,
    model_name: str,
    prompt_version: str,
    latency_ms: int,
) -> dict[str, Any]:
    """Return a deterministic non-fabricated advisory result when transcript has no speech."""
    return {
        "scores": {},
        "overall_score": 0,
        "recommended_for_role": False,
        "summary": (
            "No spoken responses were detected in this interview recording; automated assessment "
            "cannot evaluate candidate competencies."
        ),
        "technical_assessment": "Insufficient transcript evidence to evaluate technical depth.",
        "communication_feedback": (
            "No speech segments were detected for communication clarity or pacing review."
        ),
        "answer_relevance": "Unable to assess answer relevance due to empty transcript.",
        "strengths": ["No strengths could be identified from an empty or silent recording."],
        "weaknesses": ["No spoken responses were captured in the recording."],
        "improvement_tips": [
            "Verify microphone permissions and re-record the interview response."
        ],
        "supporting_evidence": [],
        "assessment_limitations": [
            "Recording contained no recognizable speech transcript.",
            "Human review or re-recording is required before making any hiring decision.",
        ],
        "model_name": model_name,
        "prompt_version": prompt_version,
        "rubric_version": RUBRIC_VERSION,
        "latency_ms": latency_ms,
        "requires_human_review": True,
        "advisory_notice": ADVISORY_NOTICE,
    }


class GeminiInterviewScorer(InterviewScorerPort):
    """Restored and hardened interview analyzer using `google-genai` (`gemini-2.5-flash`)."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: GeminiClientProtocol | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._sleep = sleep_fn

    def _get_client(self) -> GeminiClientProtocol:
        if self._client is not None:
            return self._client
        if not self._settings.gemini_api_key.strip():
            raise PermanentTaskError("GEMINI_API_KEY is required for interview analysis.")
        self._client = genai.Client(api_key=self._settings.gemini_api_key)
        return self._client

    def verify_model_available(self) -> bool:
        """Confirm configured Gemini model is accessible for this API key."""
        client = self._get_client()
        try:
            client.models.get(model=self._settings.gemini_model)
            return True
        except genai_errors.APIError as exc:
            code = int(getattr(exc, "code", 0) or 0)
            if code in {429, 500, 502, 503, 504}:
                raise TransientTaskError("Temporary Gemini error verifying model.") from exc
            raise PermanentTaskError(
                f"Configured Gemini model '{self._settings.gemini_model}' is unavailable."
            ) from exc

    def analyze(
        self,
        *,
        transcript: str,
        job_role: str,
        experience_level: str,
        metrics: dict[str, Any] | None = None,
        job_requirements: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate interview transcript against versioned rubric with bounded retries."""
        started = time.perf_counter()
        prompt_version = self._settings.gemini_prompt_version
        template = get_prompt_template(prompt_version)

        clean_transcript = (transcript or "").strip()
        if not clean_transcript:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return _empty_transcript_evaluation(
                model_name=self._settings.gemini_model,
                prompt_version=template.version,
                latency_ms=latency_ms,
            )

        user_prompt = build_analysis_user_prompt(
            transcript=clean_transcript,
            job_role=job_role,
            experience_level=experience_level,
            metrics=metrics,
            job_requirements=job_requirements,
            max_input_chars=self._settings.gemini_max_input_chars,
            template_version=template.version,
        )

        config = genai_types.GenerateContentConfig(
            system_instruction=template.system_instruction,
            temperature=0.2,
            max_output_tokens=self._settings.gemini_max_output_tokens,
            response_mime_type="application/json",
            response_schema=GeminiAnalysisOutput,
            http_options=genai_types.HttpOptions(
                timeout=max(self._settings.gemini_timeout_seconds, 1) * 1000
            ),
        )

        client = self._get_client()
        max_attempts = max(self._settings.gemini_max_retries, 0) + 1
        last_exc: Exception | None = None

        for attempt in range(max_attempts):
            try:
                response = client.models.generate_content(
                    model=self._settings.gemini_model,
                    contents=user_prompt,
                    config=config,
                )
                validated = _parse_and_validate_response(response)
                latency_ms = int((time.perf_counter() - started) * 1000)
                payload = {
                    "scores": validated.scores.model_dump(),
                    "overall_score": validated.overall_score,
                    "recommended_for_role": validated.recommended_for_role,
                    "summary": validated.summary,
                    "technical_assessment": validated.technical_assessment,
                    "communication_feedback": validated.communication_feedback,
                    "answer_relevance": validated.answer_relevance,
                    "strengths": validated.strengths,
                    "weaknesses": validated.weaknesses,
                    "improvement_tips": validated.improvement_tips,
                    "supporting_evidence": [
                        c.model_dump() for c in validated.supporting_evidence
                    ],
                    "assessment_limitations": validated.assessment_limitations,
                    "model_name": self._settings.gemini_model,
                    "prompt_version": template.version,
                    "rubric_version": template.rubric_version,
                    "latency_ms": latency_ms,
                    "requires_human_review": True,
                    "advisory_notice": ADVISORY_NOTICE,
                }
                logger.info(
                    "gemini_analysis_completed",
                    model_name=self._settings.gemini_model,
                    prompt_version=template.version,
                    rubric_version=template.rubric_version,
                    overall_score=validated.overall_score,
                    latency_ms=latency_ms,
                )
                return payload
            except TimeoutError as exc:
                last_exc = exc
            except genai_errors.APIError as exc:
                code = int(getattr(exc, "code", 0) or 0)
                if code in {429, 408, 500, 502, 503, 504}:
                    last_exc = exc
                else:
                    raise PermanentTaskError(
                        f"Gemini API rejected request: {sanitize_error_message(exc)}"
                    ) from exc
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_exc = exc

            if attempt < max_attempts - 1:
                backoff = min(2.0**attempt, 30.0) + random.uniform(0.0, 0.25)
                self._sleep(backoff)

        raise TransientTaskError(
            f"Gemini analysis failed after {max_attempts} attempts: "
            f"{sanitize_error_message(last_exc or RuntimeError('unknown'))}"
        ) from last_exc

    def score_interview(
        self,
        *,
        transcript: str,
        job_role: str,
        experience_level: str,
        metrics: dict[str, Any],
    ) -> dict[str, Any]:
        """InterviewScorerPort implementation delegating to `analyze`."""
        return self.analyze(
            transcript=transcript,
            job_role=job_role,
            experience_level=experience_level,
            metrics=metrics,
        )
