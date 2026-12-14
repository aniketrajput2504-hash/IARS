"""Application service for resume ingestion, S3 persistence, and ATS/session matching."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.modules.ai_pipeline.models import Transcript
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.repository import InterviewRepository
from app.modules.resumes.extractor import extract_resume_text_async
from app.modules.resumes.matcher import GeminiResumeMatcher
from app.modules.resumes.models import Resume
from app.modules.resumes.repository import ResumeRepository
from app.modules.resumes.schemas import (
    ResumeMatchWithSessionResponse,
    ResumeUploadMatchResponse,
)
from app.modules.resumes.validation import (
    build_resume_s3_key,
    sanitize_resume_filename,
    validate_resume_content_type,
    validate_resume_magic_bytes,
)
from app.modules.users.models import User
from app.shared.storage.s3_client import S3StorageService

logger = get_logger(__name__)

_READ_CHUNK_BYTES = 64 * 1024


class ResumeService:
    """Orchestrates validated resume uploads, private S3 storage, Gemini matching, and DB writes."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: S3StorageService,
        matcher: GeminiResumeMatcher | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._storage = storage
        self._settings = settings or get_settings()
        self._matcher = matcher or GeminiResumeMatcher(self._settings)
        self._repo = ResumeRepository(session)
        self._interview_repo = InterviewRepository(session)
        self._access = InterviewAccessChecker(session)
        self._audit = AuditService(session)

    async def _read_bounded_upload(self, file: UploadFile, ext: str) -> bytes:
        """Stream multipart upload up to `max_resume_upload_bytes` without unbounded buffering."""
        max_bytes = self._settings.max_resume_upload_bytes
        buf = bytearray()
        checked_magic = False

        while True:
            chunk = await file.read(_READ_CHUNK_BYTES)
            if not chunk:
                break
            if not checked_magic:
                validate_resume_magic_bytes(chunk[:64], ext)
                checked_magic = True
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise BadRequestError(
                    f"Resume size exceeds maximum limit of {max_bytes} bytes.",
                    code="FILE_TOO_LARGE",
                )

        if not buf:
            raise BadRequestError("Uploaded resume file is empty.", code="EMPTY_FILE")
        return bytes(buf)

    async def _upload_bytes_to_s3(
        self, *, key: str, data: bytes, content_type: str
    ) -> None:
        offset = 0

        async def _next_chunk(chunk_size: int) -> bytes:
            nonlocal offset
            if offset >= len(data):
                return b""
            step = chunk_size if chunk_size > 0 else _READ_CHUNK_BYTES
            piece = data[offset : offset + step]
            offset += step
            return piece

        await self._storage.upload_stream(
            key=key,
            read_chunk=_next_chunk,
            content_type=content_type,
            max_bytes=self._settings.max_resume_upload_bytes,
        )

    async def _compensate_s3_delete(self, key: str) -> None:
        try:
            await self._storage.delete_object(key)
        except Exception as exc:  # pragma: no cover - best-effort cleanup
            logger.warning("resume_s3_compensating_delete_failed", s3_key=key, error=str(exc))

    async def upload_and_match(
        self,
        *,
        file: UploadFile,
        job_role: str,
        job_description: str,
        actor: User,
        ip_address: str | None = None,
    ) -> ResumeUploadMatchResponse:
        """Validate, parse, privately store, evaluate, and persist a standalone resume match."""
        clean_role = (job_role or "").strip()
        if not clean_role:
            raise BadRequestError("job_role is required.", code="INVALID_JOB_ROLE")

        clean_name, ext = sanitize_resume_filename(file.filename)
        content_type = validate_resume_content_type(file.content_type, ext)
        raw_bytes = await self._read_bounded_upload(file, ext)

        extracted_text = await extract_resume_text_async(
            raw_bytes,
            ext,
            max_pages=self._settings.resume_max_pages,
            max_chars=self._settings.resume_max_input_chars,
        )

        resume_id = uuid.uuid4()
        s3_key = build_resume_s3_key(actor.id, resume_id, ext)
        await self._upload_bytes_to_s3(key=s3_key, data=raw_bytes, content_type=content_type)

        try:
            match_result = await self._matcher.match_resume(
                resume_text=extracted_text,
                job_role=clean_role,
                job_description=job_description or "",
            )
            out = match_result.output
            evaluation_meta: dict[str, Any] = {
                "experience_fit": out.experience_fit,
                "summary": out.summary,
                "model_name": match_result.model_name,
                "prompt_version": match_result.prompt_version,
                "latency_ms": match_result.latency_ms,
                "advisory_only": True,
            }
            resume_row = Resume(
                id=resume_id,
                interview_id=None,
                uploaded_by=actor.id,
                s3_bucket=self._storage.bucket,
                s3_key=s3_key,
                original_filename=clean_name,
                job_role=clean_role,
                job_description=(job_description or "").strip()[
                    : self._settings.resume_max_input_chars
                ],
                extracted_text=extracted_text,
                match_score=float(out.match_score),
                matched_skills_json=list(out.matched_skills),
                missing_skills_json=list(out.missing_skills),
                recommendations_json=list(out.recommendations),
                evaluation_json=evaluation_meta,
            )
            self._repo.add(resume_row)
            self._audit.stage_event(
                action="resume.uploaded_and_matched",
                resource_type="resume",
                resource_id=resume_id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "resume_id": str(resume_id),
                    "job_role": clean_role,
                    "extension": ext,
                    "model_name": match_result.model_name,
                    "prompt_version": match_result.prompt_version,
                    "outcome": "matched",
                },
            )
            await self._session.commit()
            await self._session.refresh(resume_row)
        except Exception:
            await self._session.rollback()
            await self._compensate_s3_delete(s3_key)
            raise

        return ResumeUploadMatchResponse(
            resume_id=resume_row.id,
            job_role=resume_row.job_role,
            match_score=resume_row.match_score or 0.0,
            matched_skills=list(resume_row.matched_skills_json or []),
            missing_skills=list(resume_row.missing_skills_json or []),
            recommendations=list(resume_row.recommendations_json or []),
            experience_fit=out.experience_fit,
            summary=out.summary,
            s3_key=resume_row.s3_key,
            original_filename=resume_row.original_filename,
            created_at=resume_row.created_at,
        )

    async def match_with_session(
        self,
        *,
        file: UploadFile,
        session_id: uuid.UUID,
        job_role: str | None,
        actor: User,
        ip_address: str | None = None,
    ) -> ResumeMatchWithSessionResponse:
        """Align a candidate's uploaded resume with an existing interview session's transcript."""
        interview = await self._interview_repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        await self._access.ensure_can_read(
            interview=interview, actor=actor, ip_address=ip_address
        )

        transcript = await self._session.scalar(
            select(Transcript).where(Transcript.interview_id == interview.id)
        )
        if transcript is None or not (transcript.full_text or "").strip():
            raise ConflictError(
                "Interview transcript is not ready yet for resume alignment.",
                code="TRANSCRIPT_NOT_READY",
            )

        effective_role = (job_role or interview.job_role or "").strip()
        if not effective_role:
            raise BadRequestError("job_role is required.", code="INVALID_JOB_ROLE")

        clean_name, ext = sanitize_resume_filename(file.filename)
        content_type = validate_resume_content_type(file.content_type, ext)
        raw_bytes = await self._read_bounded_upload(file, ext)

        extracted_text = await extract_resume_text_async(
            raw_bytes,
            ext,
            max_pages=self._settings.resume_max_pages,
            max_chars=self._settings.resume_max_input_chars,
        )

        resume_id = uuid.uuid4()
        s3_key = build_resume_s3_key(actor.id, resume_id, ext)
        await self._upload_bytes_to_s3(key=s3_key, data=raw_bytes, content_type=content_type)

        try:
            align_result = await self._matcher.match_with_interview(
                resume_text=extracted_text,
                transcript_text=transcript.full_text,
                job_role=effective_role,
            )
            out = align_result.output
            alignment_payload: dict[str, Any] = {
                "alignment_score": out.alignment_score,
                "strengths_confirmed": list(out.strengths_confirmed),
                "gaps_or_discrepancies": list(out.gaps_or_discrepancies),
                "follow_up_questions": list(out.follow_up_questions),
                "summary": out.summary,
                "assessment_limitations": list(out.assessment_limitations),
                "model_name": align_result.model_name,
                "prompt_version": align_result.prompt_version,
                "latency_ms": align_result.latency_ms,
                "advisory_only": True,
            }
            resume_row = Resume(
                id=resume_id,
                interview_id=interview.id,
                uploaded_by=actor.id,
                s3_bucket=self._storage.bucket,
                s3_key=s3_key,
                original_filename=clean_name,
                job_role=effective_role,
                job_description=None,
                extracted_text=extracted_text,
                match_score=float(out.alignment_score),
                matched_skills_json=list(out.strengths_confirmed),
                missing_skills_json=list(out.gaps_or_discrepancies),
                recommendations_json=list(out.follow_up_questions),
                evaluation_json=alignment_payload,
            )
            self._repo.add(resume_row)
            self._audit.stage_event(
                action="resume.session_aligned",
                resource_type="resume",
                resource_id=resume_id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "resume_id": str(resume_id),
                    "session_id": str(interview.session_id),
                    "interview_id": str(interview.id),
                    "job_role": effective_role,
                    "extension": ext,
                    "model_name": align_result.model_name,
                    "prompt_version": align_result.prompt_version,
                    "outcome": "aligned",
                },
            )
            await self._session.commit()
            await self._session.refresh(resume_row)
        except Exception:
            await self._session.rollback()
            await self._compensate_s3_delete(s3_key)
            raise

        return ResumeMatchWithSessionResponse(
            session_id=interview.session_id,
            resume_id=resume_row.id,
            job_role=resume_row.job_role,
            resume_interview_alignment=alignment_payload,
            s3_key=resume_row.s3_key,
            created_at=resume_row.created_at,
        )
