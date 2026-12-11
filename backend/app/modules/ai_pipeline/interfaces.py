"""Phase 5 AI pipeline boundary ports and workflow orchestrator for Phase 4 workers.

NOTE: Phase 4 defines these clean integration interfaces and uses controlled test doubles
in tests. Genuine Whisper/Gemini/FFmpeg implementations remain assigned to Phase 5, and
legacy backend/services/analyzer.py remains untouched until P5-T4.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class TransientTaskError(RuntimeError):
    """Retryable infrastructure or upstream AI provider error (e.g. 429/5xx/timeout)."""


class PermanentTaskError(RuntimeError):
    """Non-retryable permanent error (e.g. invalid media, missing pipeline, deleted entity)."""


class PipelineNotImplementedError(PermanentTaskError):
    """Raised when Phase 5 AI pipeline adapters have not been wired yet."""


@dataclass(slots=True)
class AnalysisPipelineInput:
    interview_id: uuid.UUID
    session_id: uuid.UUID
    s3_bucket: str
    s3_key: str
    media_type: str
    job_role: str
    experience_level: str
    work_dir: str


@dataclass(slots=True)
class PipelineExecutionResult:
    transcript_text: str
    duration_seconds: float
    metrics: dict[str, Any] = field(default_factory=dict)
    scores: dict[str, Any] = field(default_factory=dict)
    overall_score: int = 0
    report_id: uuid.UUID | None = None


class MediaStoragePort(Protocol):
    def download_media(self, *, s3_bucket: str, s3_key: str, dest_path: str) -> str: ...


class AudioExtractorPort(Protocol):
    def extract_audio(self, *, media_path: str, work_dir: str) -> str: ...


class TranscriptionPort(Protocol):
    def transcribe(self, *, audio_path: str) -> tuple[str, list[dict[str, Any]], float]: ...


class MetricsCalculatorPort(Protocol):
    def compute_metrics(
        self,
        *,
        audio_path: str,
        transcript: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
    ) -> dict[str, Any]: ...


class InterviewScorerPort(Protocol):
    def score_interview(
        self,
        *,
        transcript: str,
        job_role: str,
        experience_level: str,
        metrics: dict[str, Any],
    ) -> dict[str, Any]: ...


class ReportPersistencePort(Protocol):
    def persist_results(
        self,
        *,
        interview_id: uuid.UUID,
        transcript_text: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
        metrics: dict[str, Any],
        ai_scores: dict[str, Any],
    ) -> uuid.UUID: ...


@dataclass(slots=True)
class PipelinePorts:
    """Container of Phase 5 pipeline ports; unset ports fail fast without fake reports."""

    media_storage: MediaStoragePort | None = None
    audio_extractor: AudioExtractorPort | None = None
    transcription: TranscriptionPort | None = None
    metrics_calculator: MetricsCalculatorPort | None = None
    scorer: InterviewScorerPort | None = None
    report_persistence: ReportPersistencePort | None = None


ProgressCallback = Callable[[str, int], None]


class AnalysisWorkflowOrchestrator:
    """Coordinates staged analysis execution and progress reporting via injected ports."""

    def __init__(self, ports: PipelinePorts | None = None) -> None:
        self._ports = ports or PipelinePorts()

    def _require_port(self, port: Any, stage_name: str) -> Any:
        if port is None:
            raise PipelineNotImplementedError(
                f"AI pipeline stage '{stage_name}' is reserved for Phase 5 implementation."
            )
        return port

    def run(
        self,
        payload: AnalysisPipelineInput,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> PipelineExecutionResult:
        def _report(stage: str, pct: int) -> None:
            if on_progress is not None:
                on_progress(stage, pct)

        _report("media_retrieval", 10)
        storage_port = self._require_port(self._ports.media_storage, "media_retrieval")
        local_media_path = storage_port.download_media(
            s3_bucket=payload.s3_bucket,
            s3_key=payload.s3_key,
            dest_path=f"{payload.work_dir}/source_media",
        )

        _report("audio_extraction", 25)
        extractor_port = self._require_port(self._ports.audio_extractor, "audio_extraction")
        audio_path = extractor_port.extract_audio(
            media_path=local_media_path,
            work_dir=payload.work_dir,
        )

        _report("transcription", 45)
        transcription_port = self._require_port(self._ports.transcription, "transcription")
        transcript_text, segments, duration_seconds = transcription_port.transcribe(
            audio_path=audio_path
        )

        _report("communication_metrics", 65)
        metrics_port = self._require_port(
            self._ports.metrics_calculator, "communication_metrics"
        )
        metrics = metrics_port.compute_metrics(
            audio_path=audio_path,
            transcript=transcript_text,
            segments=segments,
            duration_seconds=duration_seconds,
        )

        _report("ai_scoring", 85)
        scorer_port = self._require_port(self._ports.scorer, "ai_scoring")
        ai_scores = scorer_port.score_interview(
            transcript=transcript_text,
            job_role=payload.job_role,
            experience_level=payload.experience_level,
            metrics=metrics,
        )

        _report("report_persistence", 95)
        persistence_port = self._require_port(
            self._ports.report_persistence, "report_persistence"
        )
        report_id = persistence_port.persist_results(
            interview_id=payload.interview_id,
            transcript_text=transcript_text,
            segments=segments,
            duration_seconds=duration_seconds,
            metrics=metrics,
            ai_scores=ai_scores,
        )

        return PipelineExecutionResult(
            transcript_text=transcript_text,
            duration_seconds=duration_seconds,
            metrics=metrics,
            scores=ai_scores,
            overall_score=int(ai_scores.get("overall_score", 0)),
            report_id=report_id,
        )
