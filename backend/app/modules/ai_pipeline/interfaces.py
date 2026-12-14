"""Phase 5 AI pipeline boundary ports and workflow orchestrator for Celery workers."""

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


class StaleWorkerError(PermanentTaskError):
    """Raised when a worker lost its lease before writing persistent results."""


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
    media_version: str = ""
    whisper_model: str = "whisper-large-v3"
    metrics_algorithm_version: str = "v1.0"
    gemini_model: str = "gemini-2.5-flash"
    prompt_version: str = "v1.0"
    rubric_version: str = "rubric-v1.0"


@dataclass(slots=True)
class PipelineExecutionResult:
    transcript_text: str
    duration_seconds: float
    metrics: dict[str, Any] = field(default_factory=dict)
    scores: dict[str, Any] = field(default_factory=dict)
    overall_score: int = 0
    report_id: uuid.UUID | None = None


@dataclass(slots=True)
class PipelineCheckpoint:
    """Compatible intermediate results eligible for safe reuse across task retries."""

    transcript_text: str | None = None
    segments: list[dict[str, Any]] = field(default_factory=list)
    duration_seconds: float = 0.0
    metrics: dict[str, Any] | None = None
    transcript_compatible: bool = False
    metrics_compatible: bool = False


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
    """Coordinates staged analysis execution, checkpoint reuse, and progress reporting."""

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

        persistence_port = self._ports.report_persistence
        load_ckpt_fn = getattr(persistence_port, "load_checkpoint", None)
        ckpt: PipelineCheckpoint | None = (
            load_ckpt_fn(payload=payload) if callable(load_ckpt_fn) else None
        )

        audio_path = ""
        if ckpt is not None and ckpt.transcript_compatible and ckpt.transcript_text is not None:
            transcript_text = ckpt.transcript_text
            segments = list(ckpt.segments)
            duration_seconds = float(ckpt.duration_seconds)
            _report("media_downloaded", 10)
            _report("audio_extraction", 20)
            _report("transcription", 50)
        else:
            storage_port = self._require_port(self._ports.media_storage, "media_retrieval")
            local_media_path = storage_port.download_media(
                s3_bucket=payload.s3_bucket,
                s3_key=payload.s3_key,
                dest_path=f"{payload.work_dir}/source_media",
            )
            _report("media_downloaded", 10)

            extractor_port = self._require_port(self._ports.audio_extractor, "audio_extraction")
            audio_path = extractor_port.extract_audio(
                media_path=local_media_path,
                work_dir=payload.work_dir,
            )
            _report("audio_extraction", 20)

            transcription_port = self._require_port(self._ports.transcription, "transcription")
            transcript_text, segments, duration_seconds = transcription_port.transcribe(
                audio_path=audio_path
            )
            save_transcript_fn = getattr(persistence_port, "persist_transcript_checkpoint", None)
            if callable(save_transcript_fn):
                save_transcript_fn(
                    payload=payload,
                    transcript_text=transcript_text,
                    segments=segments,
                    duration_seconds=duration_seconds,
                    transcription_result=getattr(transcription_port, "last_result", None),
                )
            _report("transcription", 50)

        if ckpt is not None and ckpt.metrics_compatible and ckpt.metrics is not None:
            metrics = dict(ckpt.metrics)
            _report("communication_metrics", 65)
        else:
            metrics_port = self._require_port(
                self._ports.metrics_calculator, "communication_metrics"
            )
            metrics = metrics_port.compute_metrics(
                audio_path=audio_path,
                transcript=transcript_text,
                segments=segments,
                duration_seconds=duration_seconds,
            )
            save_metrics_fn = getattr(persistence_port, "persist_metrics_checkpoint", None)
            if callable(save_metrics_fn):
                save_metrics_fn(payload=payload, metrics=metrics)
            _report("communication_metrics", 65)

        scorer_port = self._require_port(self._ports.scorer, "ai_scoring")
        ai_scores = scorer_port.score_interview(
            transcript=transcript_text,
            job_role=payload.job_role,
            experience_level=payload.experience_level,
            metrics=metrics,
        )
        _report("ai_scoring", 85)

        persistence = self._require_port(self._ports.report_persistence, "report_persistence")
        _report("report_generation", 95)
        report_id = persistence.persist_results(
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
