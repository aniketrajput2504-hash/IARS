"""P5-T5: Transactional checkpointing, lease-guarded persistence, and pipeline assembly."""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.exceptions import StorageError
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import (
    AnalysisPipelineInput,
    AnalysisWorkflowOrchestrator,
    PermanentTaskError,
    PipelineCheckpoint,
    PipelinePorts,
    ReportPersistencePort,
    StaleWorkerError,
    TransientTaskError,
)
from app.modules.ai_pipeline.media import MediaProcessorService, S3MediaStorageAdapter
from app.modules.ai_pipeline.metrics import DeterministicMetricsService
from app.modules.ai_pipeline.models import Metric, Report, Transcript
from app.modules.ai_pipeline.prompts import RUBRIC_VERSION
from app.modules.ai_pipeline.report_builder import (
    build_canonical_report_payload,
    build_pdf_export_s3_key,
    generate_report_pdf_bytes,
)
from app.modules.ai_pipeline.scorer import GeminiInterviewScorer
from app.modules.ai_pipeline.transcription import (
    GroqWhisperTranscriptionService,
    TranscriptionResult,
)
from app.modules.interviews.models import Interview
from app.modules.tasks.models import Task
from app.shared.base_model import utcnow
from app.shared.storage.s3_client import S3StorageService

logger = get_logger(__name__)


def compute_media_version(interview: Interview) -> str:
    """Stable content/object version identifier for safe checkpoint matching."""
    return f"{interview.s3_key}:{interview.file_size_bytes}:{interview.file_sha256 or 'nohash'}"


def _coerce_utc(dt: Any) -> Any:
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is None:
        return dt.replace(tzinfo=UTC)
    return dt


class SqlAlchemyReportPersistenceAdapter(ReportPersistencePort):
    """Lease-verified, idempotent PostgreSQL + S3 persistence adapter for workers."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        task_id: uuid.UUID,
        worker_id: str,
        storage: S3StorageService | None = None,
        settings: Settings | None = None,
        transcription_meta_provider: Any = None,
    ) -> None:
        self._session_factory = session_factory
        self._task_id = task_id
        self._worker_id = worker_id
        self._settings = settings or get_settings()
        self._storage = storage or S3StorageService(settings=self._settings)
        self._transcription_meta_provider = transcription_meta_provider
        self._active_payload: AnalysisPipelineInput | None = None

    def _assert_active_lease_and_interview(
        self, session: Session, interview_id: uuid.UUID
    ) -> tuple[Task, Interview]:
        task = session.get(Task, self._task_id)
        if task is None:
            raise PermanentTaskError("Analysis task record no longer exists.")
        if task.status != "processing" or task.worker_id != self._worker_id:
            raise StaleWorkerError(
                f"Worker '{self._worker_id}' lost ownership of task {self._task_id}."
            )
        if task.lease_expires_at is not None and _coerce_utc(task.lease_expires_at) <= utcnow():
            raise StaleWorkerError(
                f"Worker '{self._worker_id}' lease expired for task {self._task_id}."
            )

        interview = session.get(Interview, interview_id)
        if interview is None or interview.deleted_at is not None:
            raise PermanentTaskError("Interview was deleted during processing.")

        return task, interview

    def load_checkpoint(self, *, payload: AnalysisPipelineInput) -> PipelineCheckpoint:
        """Inspect persisted artifacts and return only version-compatible checkpoints."""
        self._active_payload = payload
        with self._session_factory() as session:
            interview = session.get(Interview, payload.interview_id)
            if interview is None or interview.deleted_at is not None:
                return PipelineCheckpoint()

            media_ver = payload.media_version or compute_media_version(interview)
            transcript = session.scalar(
                select(Transcript).where(Transcript.interview_id == payload.interview_id)
            )
            metric = session.scalar(
                select(Metric).where(Metric.interview_id == payload.interview_id)
            )

            # Locate saved transcript checkpoint signature across tasks for this interview.
            tasks_for_interview = list(
                session.scalars(
                    select(Task)
                    .where(Task.interview_id == payload.interview_id)
                    .order_by(desc(Task.updated_at))
                ).all()
            )
            saved_t_ckpt: dict[str, Any] = {}
            for t in tasks_for_interview:
                meta = t.metadata_json or {}
                if isinstance(meta.get("transcript_checkpoint"), dict):
                    saved_t_ckpt = meta["transcript_checkpoint"]
                    break

            transcript_ok = bool(
                transcript is not None
                and saved_t_ckpt.get("media_version") == media_ver
                and saved_t_ckpt.get("whisper_provider") == self._settings.whisper_provider
                and saved_t_ckpt.get("whisper_model") == payload.whisper_model
                and transcript.model_name == payload.whisper_model
            )

            metrics_ok = False
            metric_dict: dict[str, Any] | None = None
            if transcript_ok and metric is not None:
                audio_json = dict(metric.audio_metrics_json or {})
                m_ckpt = audio_json.get("_checkpoint") or {}
                if (
                    m_ckpt.get("media_version") == media_ver
                    and m_ckpt.get("whisper_model") == payload.whisper_model
                    and m_ckpt.get("metrics_algorithm_version")
                    == payload.metrics_algorithm_version
                ):
                    metrics_ok = True
                    metric_dict = {k: v for k, v in audio_json.items() if k != "_checkpoint"}

            return PipelineCheckpoint(
                transcript_text=transcript.full_text if transcript_ok and transcript else None,
                segments=list(transcript.segments_json) if transcript_ok and transcript else [],
                duration_seconds=(
                    float(transcript.duration_seconds) if transcript_ok and transcript else 0.0
                ),
                metrics=metric_dict,
                transcript_compatible=transcript_ok,
                metrics_compatible=metrics_ok,
            )

    def _upsert_transcript(
        self,
        *,
        session: Session,
        task: Task,
        interview: Interview,
        transcript_text: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
        whisper_provider: str,
        whisper_model: str,
        language: str,
        media_version: str,
    ) -> Transcript:
        existing = session.scalar(
            select(Transcript).where(Transcript.interview_id == interview.id)
        )
        word_count = len((transcript_text or "").split())
        if existing is None:
            existing = Transcript(
                interview_id=interview.id,
                full_text=transcript_text,
                segments_json=list(segments),
                language=language,
                provider=whisper_provider,
                model_name=whisper_model,
                word_count=word_count,
                duration_seconds=round(float(duration_seconds), 3),
            )
            session.add(existing)
        else:
            existing.full_text = transcript_text
            existing.segments_json = list(segments)
            existing.language = language
            existing.provider = whisper_provider
            existing.model_name = whisper_model
            existing.word_count = word_count
            existing.duration_seconds = round(float(duration_seconds), 3)

        task_meta = dict(task.metadata_json or {})
        task_meta["transcript_checkpoint"] = {
            "media_version": media_version,
            "whisper_provider": whisper_provider,
            "whisper_model": whisper_model,
        }
        task.metadata_json = task_meta
        return existing

    def _upsert_metric(
        self,
        *,
        session: Session,
        interview: Interview,
        metrics: dict[str, Any],
        media_version: str,
        whisper_model: str,
        metrics_algorithm_version: str,
    ) -> Metric:
        existing = session.scalar(select(Metric).where(Metric.interview_id == interview.id))
        pause_info = metrics.get("pause_analysis") or {}
        emotion_profile = metrics.get("emotion_profile") or {
            "enabled": False,
            "primary_emotion": "disabled",
            "confidence_signal": "not_evaluated",
            "contributes_to_score": False,
        }
        audio_payload = dict(metrics)
        audio_payload["_checkpoint"] = {
            "media_version": media_version,
            "whisper_model": whisper_model,
            "metrics_algorithm_version": metrics_algorithm_version,
        }
        filler_json = dict(metrics.get("filler_word_analysis") or {})

        if existing is None:
            existing = Metric(
                interview_id=interview.id,
                speech_pace_wpm=float(metrics.get("speech_pace_wpm") or 0.0),
                filler_rate_pct=float(metrics.get("filler_rate_pct") or 0.0),
                total_filler_words=int(metrics.get("total_filler_words") or 0),
                pause_count=int(pause_info.get("pause_count") or 0),
                total_pause_seconds=float(pause_info.get("total_pause_seconds") or 0.0),
                vocabulary_ttr=float(metrics.get("vocabulary_ttr") or 0.0),
                primary_emotion=str(emotion_profile.get("primary_emotion") or "disabled"),
                confidence_signal=str(
                    emotion_profile.get("confidence_signal") or "not_evaluated"
                ),
                filler_breakdown_json=filler_json,
                audio_metrics_json=audio_payload,
                emotion_profile_json=dict(emotion_profile),
            )
            session.add(existing)
        else:
            existing.speech_pace_wpm = float(metrics.get("speech_pace_wpm") or 0.0)
            existing.filler_rate_pct = float(metrics.get("filler_rate_pct") or 0.0)
            existing.total_filler_words = int(metrics.get("total_filler_words") or 0)
            existing.pause_count = int(pause_info.get("pause_count") or 0)
            existing.total_pause_seconds = float(pause_info.get("total_pause_seconds") or 0.0)
            existing.vocabulary_ttr = float(metrics.get("vocabulary_ttr") or 0.0)
            existing.primary_emotion = str(emotion_profile.get("primary_emotion") or "disabled")
            existing.confidence_signal = str(
                emotion_profile.get("confidence_signal") or "not_evaluated"
            )
            existing.filler_breakdown_json = filler_json
            existing.audio_metrics_json = audio_payload
            existing.emotion_profile_json = dict(emotion_profile)
        return existing

    def persist_transcript_checkpoint(
        self,
        *,
        payload: AnalysisPipelineInput,
        transcript_text: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
        transcription_result: TranscriptionResult | None = None,
    ) -> None:
        """Persist transcript immediately after Whisper stage while holding an active lease."""
        with self._session_factory() as session:
            task, interview = self._assert_active_lease_and_interview(
                session, payload.interview_id
            )
            media_ver = payload.media_version or compute_media_version(interview)
            provider = (
                transcription_result.provider
                if transcription_result is not None
                else self._settings.whisper_provider
            )
            model_name = (
                transcription_result.model_name
                if transcription_result is not None
                else payload.whisper_model
            )
            language = (
                transcription_result.language if transcription_result is not None else "unknown"
            )
            self._upsert_transcript(
                session=session,
                task=task,
                interview=interview,
                transcript_text=transcript_text,
                segments=segments,
                duration_seconds=duration_seconds,
                whisper_provider=provider,
                whisper_model=model_name,
                language=language,
                media_version=media_ver,
            )
            session.commit()

    def persist_metrics_checkpoint(
        self,
        *,
        payload: AnalysisPipelineInput,
        metrics: dict[str, Any],
    ) -> None:
        """Persist deterministic metrics immediately after metrics stage."""
        with self._session_factory() as session:
            _task, interview = self._assert_active_lease_and_interview(
                session, payload.interview_id
            )
            media_ver = payload.media_version or compute_media_version(interview)
            self._upsert_metric(
                session=session,
                interview=interview,
                metrics=metrics,
                media_version=media_ver,
                whisper_model=payload.whisper_model,
                metrics_algorithm_version=payload.metrics_algorithm_version,
            )
            session.commit()

    def persist_results(
        self,
        *,
        interview_id: uuid.UUID,
        transcript_text: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
        metrics: dict[str, Any],
        ai_scores: dict[str, Any],
    ) -> uuid.UUID:
        """Idempotently persist canonical Report + PDF S3 export under lease ownership."""
        last_res = getattr(self._transcription_meta_provider, "last_result", None)
        whisper_provider = (
            last_res.provider
            if last_res is not None
            else self._settings.whisper_provider
        )
        whisper_model = (
            last_res.model_name
            if last_res is not None
            else (
                self._active_payload.whisper_model
                if self._active_payload is not None
                else self._settings.whisper_model
            )
        )
        language = last_res.language if last_res is not None else "unknown"
        metrics_algo = str(
            metrics.get("algorithm_version")
            or (
                self._active_payload.metrics_algorithm_version
                if self._active_payload is not None
                else self._settings.metrics_algorithm_version
            )
        )

        # Phase A: Read context + check idempotency under active lease.
        with self._session_factory() as session:
            task, interview = self._assert_active_lease_and_interview(session, interview_id)
            media_ver = (
                self._active_payload.media_version
                if self._active_payload and self._active_payload.media_version
                else compute_media_version(interview)
            )
            existing_reports = list(
                session.scalars(
                    select(Report)
                    .where(Report.interview_id == interview_id)
                    .order_by(desc(Report.version))
                ).all()
            )
            for existing in existing_reports:
                ckpt = (existing.full_payload_json or {}).get("_checkpoint") or {}
                if ckpt.get("task_id") == str(self._task_id):
                    pdf_key = (existing.full_payload_json or {}).get(
                        "pdf_s3_key"
                    ) or build_pdf_export_s3_key(
                        raw_s3_key=interview.s3_key,
                        interview_id=interview_id,
                        version=existing.version,
                    )
                    pdf_bytes = generate_report_pdf_bytes(existing.full_payload_json or {})
                    try:
                        self._storage.upload_bytes_sync(
                            key=pdf_key,
                            data=pdf_bytes,
                            content_type="application/pdf",
                            bucket=interview.s3_bucket,
                        )
                    except StorageError as exc:
                        raise TransientTaskError(str(exc)) from exc
                    return existing.id

            max_version = (
                session.scalar(
                    select(func.max(Report.version)).where(Report.interview_id == interview_id)
                )
                or 0
            )
            next_version = int(max_version) + 1
            pdf_s3_key = build_pdf_export_s3_key(
                raw_s3_key=interview.s3_key,
                interview_id=interview_id,
                version=next_version,
            )

            existing_t = session.scalar(
                select(Transcript).where(Transcript.interview_id == interview_id)
            )
            if existing_t is not None and language == "unknown":
                language = existing_t.language or "unknown"

            word_count = len((transcript_text or "").split())
            canonical_payload = build_canonical_report_payload(
                session_id=interview.session_id,
                interview_id=interview.id,
                job_role=interview.job_role,
                experience_level=interview.experience_level,
                media_type=interview.media_type,
                original_filename=interview.original_filename,
                duration_seconds=round(float(duration_seconds), 3),
                transcript_text=transcript_text,
                transcript_language=language,
                word_count=word_count,
                whisper_provider=whisper_provider,
                whisper_model=whisper_model,
                metrics=metrics,
                ai_scores=ai_scores,
                version=next_version,
                pdf_s3_key=pdf_s3_key,
            )
            canonical_payload["_checkpoint"] = {
                "task_id": str(self._task_id),
                "media_version": media_ver,
                "whisper_model": whisper_model,
                "metrics_algorithm_version": metrics_algo,
                "gemini_model": str(ai_scores.get("model_name") or self._settings.gemini_model),
                "prompt_version": str(
                    ai_scores.get("prompt_version") or self._settings.gemini_prompt_version
                ),
                "rubric_version": str(ai_scores.get("rubric_version") or RUBRIC_VERSION),
            }

            session_id_val = interview.session_id
            s3_bucket = interview.s3_bucket

        # Phase B: Generate & upload PDF export BEFORE committing canonical DB report.
        pdf_bytes = generate_report_pdf_bytes(canonical_payload)
        try:
            self._storage.upload_bytes_sync(
                key=pdf_s3_key,
                data=pdf_bytes,
                content_type="application/pdf",
                bucket=s3_bucket,
            )
        except StorageError as exc:
            raise TransientTaskError(f"Failed to upload PDF export: {exc}") from exc

        # Phase C: Re-verify lease & non-deleted interview, upsert artifacts & insert Report.
        try:
            with self._session_factory() as session:
                task, interview = self._assert_active_lease_and_interview(session, interview_id)
                self._upsert_transcript(
                    session=session,
                    task=task,
                    interview=interview,
                    transcript_text=transcript_text,
                    segments=segments,
                    duration_seconds=duration_seconds,
                    whisper_provider=whisper_provider,
                    whisper_model=whisper_model,
                    language=language,
                    media_version=media_ver,
                )
                self._upsert_metric(
                    session=session,
                    interview=interview,
                    metrics=metrics,
                    media_version=media_ver,
                    whisper_model=whisper_model,
                    metrics_algorithm_version=metrics_algo,
                )

                report = Report(
                    interview_id=interview.id,
                    version=next_version,
                    overall_score=int(ai_scores.get("overall_score", 0)),
                    recommended_for_role=bool(ai_scores.get("recommended_for_role", False)),
                    model_name=str(ai_scores.get("model_name") or self._settings.gemini_model),
                    prompt_version=str(
                        ai_scores.get("prompt_version") or self._settings.gemini_prompt_version
                    ),
                    summary_text=str(ai_scores.get("summary") or ""),
                    dimension_scores_json=dict(ai_scores.get("scores") or {}),
                    strengths_json=list(ai_scores.get("strengths") or []),
                    weaknesses_json=list(ai_scores.get("weaknesses") or []),
                    improvement_tips_json=list(ai_scores.get("improvement_tips") or []),
                    full_payload_json=canonical_payload,
                    release_status="pending",
                    released_at=None,
                    released_by=None,
                    candidate_feedback_json=None,
                    revoked_at=None,
                    revoked_by=None,
                )
                session.add(report)
                session.flush()
                report_id = report.id
                session.commit()
                logger.info(
                    "report_persisted_with_pdf",
                    interview_id=str(interview_id),
                    session_id=str(session_id_val),
                    report_id=str(report_id),
                    version=next_version,
                    pdf_s3_key=pdf_s3_key,
                )
                return report_id
        except Exception:
            try:
                self._storage.delete_object_sync(pdf_s3_key, bucket=s3_bucket)
            except Exception:
                pass
            raise


def build_default_orchestrator(
    *,
    session_factory: sessionmaker[Session],
    task_id: uuid.UUID,
    worker_id: str,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> AnalysisWorkflowOrchestrator:
    """Wire all six Phase 5 pipeline ports for worker execution."""
    cfg = settings or get_settings()
    s3 = storage or S3StorageService(settings=cfg)
    media_proc = MediaProcessorService(settings=cfg)
    transcriber = GroqWhisperTranscriptionService(settings=cfg, media_processor=media_proc)
    metrics_calc = DeterministicMetricsService(settings=cfg)
    scorer = GeminiInterviewScorer(settings=cfg)
    persistence = SqlAlchemyReportPersistenceAdapter(
        session_factory=session_factory,
        task_id=task_id,
        worker_id=worker_id,
        storage=s3,
        settings=cfg,
        transcription_meta_provider=transcriber,
    )
    return AnalysisWorkflowOrchestrator(
        ports=PipelinePorts(
            media_storage=S3MediaStorageAdapter(storage=s3, settings=cfg),
            audio_extractor=media_proc,
            transcription=transcriber,
            metrics_calculator=metrics_calc,
            scorer=scorer,
            report_persistence=persistence,
        )
    )
