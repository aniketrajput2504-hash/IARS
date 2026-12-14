import asyncio
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    StorageObjectNotFoundError,
)
from app.core.logging import get_logger
from app.modules.ai_pipeline.models import Report, Transcript
from app.modules.ai_pipeline.report_builder import (
    build_pdf_export_s3_key,
    generate_report_pdf_bytes,
)
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.interviews.repository import InterviewRepository
from app.modules.interviews.schemas import (
    CandidateCommunicationMetricsSchema,
    CandidateDashboardDetailResponse,
    CandidateDashboardReportSchema,
    CandidateInterviewDetailResponse,
    CandidateReleasedFeedbackSchema,
    PresignUploadRequest,
    ReportReleaseRequest,
    ReportReleaseResponse,
    ReportRevokeRequest,
)
from app.modules.interviews.validation import (
    build_interview_s3_key,
    sanitize_upload_filename,
    validate_content_type,
    validate_file_size,
    validate_magic_bytes,
)
from app.modules.tasks.celery_app import QUEUE_MAINTENANCE, TASK_S3_PURGE
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.state_machine import ACTIVE_TASK_STATUSES
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.shared.base_model import utcnow
from app.shared.storage.s3_client import S3StorageService

logger = get_logger(__name__)

VALID_ASSIGNMENT_ROLES = {"lead_interviewer", "panelist", "reviewer"}
VALID_EXPERIENCE_LEVELS = {"junior", "mid", "senior", "lead"}


class InterviewService:
    """Interview ingestion, S3 lifecycle, authorization scoping, and assignments."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: S3StorageService | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._repo = InterviewRepository(session)
        self._user_repo = UserRepository(session)
        self._access = InterviewAccessChecker(session)
        self._audit = AuditService(session)
        self._settings = settings or get_settings()
        self._storage = storage or S3StorageService(settings=self._settings)

    async def _prepare_upload_subject(
        self,
        *,
        actor: User,
        candidate_name: str | None,
        candidate_email: str | None,
        candidate_consent: bool,
    ) -> tuple[uuid.UUID | None, str | None, str | None]:
        """Validate upload permission, candidate identity/consent, and link registered candidate."""
        if not actor.is_active or actor.role not in {"admin", "interviewer", "candidate"}:
            raise ForbiddenError(
                "Current user role is not permitted to upload interviews.",
                code="INSUFFICIENT_ROLE",
            )

        clean_name = candidate_name.strip() if candidate_name else None
        clean_email = candidate_email.strip().lower() if candidate_email else None

        if actor.role == "candidate":
            return actor.id, clean_name or actor.full_name, clean_email or actor.email.lower()

        if actor.role == "interviewer":
            if not clean_name or not clean_email or "@" not in clean_email:
                raise BadRequestError(
                    "Uploading on behalf of a candidate requires valid candidate_name "
                    "and candidate_email.",
                    code="CANDIDATE_IDENTITY_REQUIRED",
                )
            if not candidate_consent:
                raise BadRequestError(
                    "Explicit candidate_consent confirmation is required when an interviewer "
                    "uploads a candidate recording.",
                    code="CANDIDATE_CONSENT_REQUIRED",
                )

        candidate_id: uuid.UUID | None = None
        if clean_email:
            matched = await self._user_repo.get_by_email(clean_email)
            if matched is not None and matched.role == "candidate" and matched.is_active:
                candidate_id = matched.id
        return candidate_id, clean_name, clean_email

    def _stage_auto_interviewer_assignment(
        self,
        *,
        interview: Interview,
        actor: User,
        ip_address: str | None,
    ) -> None:
        if actor.role != "interviewer":
            return
        assignment = InterviewAssignment(
            interview_id=interview.id,
            user_id=actor.id,
            assignment_role="lead_interviewer",
            assigned_by=actor.id,
        )
        self._repo.add_assignment(assignment)
        self._audit.stage_event(
            action="interview.assignment.auto_created",
            resource_type="interview_assignment",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(interview.session_id),
                "interview_id": str(interview.id),
                "assignee_id": str(actor.id),
                "assignment_role": "lead_interviewer",
                "outcome": "granted",
            },
        )

    async def create_presigned_upload(
        self,
        *,
        payload: PresignUploadRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Interview, str, dict[str, str], int]:
        clean_name, ext, media_type = sanitize_upload_filename(payload.filename)
        content_type = validate_content_type(payload.content_type, ext)
        validate_file_size(
            payload.file_size_bytes, self._settings.max_interview_upload_bytes
        )
        candidate_id, cand_name, cand_email = await self._prepare_upload_subject(
            actor=actor,
            candidate_name=payload.candidate_name,
            candidate_email=str(payload.candidate_email) if payload.candidate_email else None,
            candidate_consent=payload.candidate_consent,
        )

        interview_id = uuid.uuid4()
        session_id = uuid.uuid4()
        s3_key = build_interview_s3_key(interview_id, session_id, ext)

        interview = Interview(
            id=interview_id,
            session_id=session_id,
            owner_id=actor.id,
            candidate_id=candidate_id,
            candidate_name=cand_name,
            candidate_email=cand_email,
            job_role=payload.job_role.strip(),
            experience_level=payload.experience_level,
            media_type=media_type,
            s3_bucket=self._storage.bucket,
            s3_key=s3_key,
            original_filename=clean_name,
            content_type=content_type,
            file_size_bytes=payload.file_size_bytes,
            status="pending_upload",
        )
        self._repo.add(interview)
        await self._session.flush()
        self._stage_auto_interviewer_assignment(
            interview=interview, actor=actor, ip_address=ip_address
        )

        # Generate presigned PUT URL before committing so S3 errors roll back the DB row.
        upload_url, upload_headers, expires_in = (
            await self._storage.generate_presigned_put_url(
                key=s3_key,
                content_type=content_type,
                content_length=payload.file_size_bytes,
            )
        )

        self._audit.stage_event(
            action="interview.presign.created",
            resource_type="interview",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"session_id": str(session_id), "media_type": media_type},
        )
        await self._session.commit()
        await self._session.refresh(interview)
        return interview, upload_url, upload_headers, expires_in

    async def confirm_presigned_upload(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> Interview:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        if actor.role != "admin" and interview.owner_id != actor.id:
            await self._audit.record_and_commit(
                action="authz.resource_denied",
                resource_type="interview",
                resource_id=interview.id,
                status="denied",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={"session_id": str(session_id), "operation": "confirm_upload"},
            )
            raise ForbiddenError(
                "You do not have permission to confirm this upload.",
                code="RESOURCE_ACCESS_DENIED",
            )

        if interview.status != "pending_upload":
            raise ConflictError(
                f"Upload cannot be confirmed in status '{interview.status}'.",
                code="UPLOAD_ALREADY_CONFIRMED",
            )

        metadata = await self._storage.head_object(interview.s3_key)
        validate_file_size(
            metadata.content_length, self._settings.max_interview_upload_bytes
        )
        if metadata.content_length != interview.file_size_bytes:
            raise BadRequestError(
                "Stored object size does not match declared upload size.",
                code="FILE_SIZE_MISMATCH",
            )

        _, ext, _ = sanitize_upload_filename(interview.original_filename)
        header_bytes = await self._storage.read_object_range(
            interview.s3_key, start_byte=0, end_byte=63
        )
        try:
            validate_magic_bytes(header_bytes, ext)
        except BadRequestError:
            await self._compensating_delete_s3(interview.s3_key)
            await self._repo.soft_delete_interview(interview)
            await self._audit.record_and_commit(
                action="interview.upload.invalid_media",
                resource_type="interview",
                resource_id=interview.id,
                status="failure",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={"session_id": str(session_id)},
            )
            raise

        interview.status = "uploaded"
        self._audit.stage_event(
            action="interview.upload.confirmed",
            resource_type="interview",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(session_id),
                "size_bytes": metadata.content_length,
            },
        )
        await self._session.commit()
        await self._session.refresh(interview)
        return interview

    async def upload_multipart(
        self,
        *,
        file: StarletteUploadFile,
        actor: User,
        job_role: str = "Software Engineer",
        experience_level: str = "mid",
        candidate_name: str | None = None,
        candidate_email: str | None = None,
        candidate_consent: bool = False,
        ip_address: str | None = None,
    ) -> Interview:
        if experience_level not in VALID_EXPERIENCE_LEVELS:
            raise BadRequestError(
                f"Invalid experience_level '{experience_level}'.",
                code="INVALID_EXPERIENCE_LEVEL",
            )

        candidate_id, cand_name, cand_email = await self._prepare_upload_subject(
            actor=actor,
            candidate_name=candidate_name,
            candidate_email=candidate_email,
            candidate_consent=candidate_consent,
        )
        clean_name, ext, media_type = sanitize_upload_filename(file.filename)
        content_type = validate_content_type(file.content_type, ext)

        interview_id = uuid.uuid4()
        session_id = uuid.uuid4()
        s3_key = build_interview_s3_key(interview_id, session_id, ext)

        upload_result = await self._storage.upload_stream(
            key=s3_key,
            read_chunk=file.read,
            content_type=content_type,
            max_bytes=self._settings.max_interview_upload_bytes,
            on_first_chunk=lambda header: validate_magic_bytes(header, ext),
        )

        interview = Interview(
            id=interview_id,
            session_id=session_id,
            owner_id=actor.id,
            candidate_id=candidate_id,
            candidate_name=cand_name,
            candidate_email=cand_email,
            job_role=job_role.strip() or "Software Engineer",
            experience_level=experience_level,
            media_type=media_type,
            s3_bucket=upload_result.bucket,
            s3_key=upload_result.key,
            original_filename=clean_name,
            content_type=content_type,
            file_size_bytes=upload_result.size_bytes,
            file_sha256=upload_result.sha256_hex,
            status="uploaded",
        )
        try:
            self._repo.add(interview)
            await self._session.flush()
            self._stage_auto_interviewer_assignment(
                interview=interview, actor=actor, ip_address=ip_address
            )
            self._audit.stage_event(
                action="interview.upload.completed",
                resource_type="interview",
                resource_id=interview.id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(session_id),
                    "size_bytes": upload_result.size_bytes,
                    "media_type": media_type,
                },
            )
            await self._session.commit()
            await self._session.refresh(interview)
            return interview
        except Exception:
            await self._session.rollback()
            await self._compensating_delete_s3(s3_key)
            raise

    async def list_interviews(
        self,
        *,
        actor: User,
        status: str | None = None,
        job_role: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Interview], int]:
        return await self._repo.list_scoped(
            user_id=actor.id,
            role=actor.role,
            status=status,
            job_role=job_role,
            search=search,
            page=page,
            page_size=page_size,
        )

    async def get_interview(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> Interview:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")
        await self._access.ensure_can_read(
            interview=interview, actor=actor, ip_address=ip_address
        )
        return interview

    @staticmethod
    def sanitize_report_payload(report: Report) -> dict[str, Any]:
        """Return persisted report payload stripped of internal checkpoint markers."""
        payload = {
            k: v for k, v in dict(report.full_payload_json or {}).items() if k != "_checkpoint"
        }
        if "overall_score" not in payload:
            payload["overall_score"] = report.overall_score
        if "recommended_for_role" not in payload:
            payload["recommended_for_role"] = report.recommended_for_role
        payload.setdefault("report_id", str(report.id))
        payload.setdefault("version", report.version)
        payload.setdefault("model_name", report.model_name)
        payload.setdefault("prompt_version", report.prompt_version)
        return payload

    async def get_latest_report(self, interview_id: uuid.UUID) -> Report | None:
        stmt = (
            select(Report)
            .where(Report.interview_id == interview_id)
            .order_by(desc(Report.version))
            .limit(1)
        )
        return await self._session.scalar(stmt)

    async def get_interview_with_latest_report(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Interview, dict[str, Any] | None]:
        interview = await self.get_interview(
            session_id=session_id, actor=actor, ip_address=ip_address
        )
        report = await self.get_latest_report(interview.id)
        if report is None:
            return interview, None
        return interview, self.sanitize_report_payload(report)

    @staticmethod
    def is_report_released(report: Report | None) -> bool:
        """Fail-closed check determining whether candidate feedback is actively released."""
        if report is None:
            return False
        return (
            report.release_status == "released"
            and report.candidate_feedback_json is not None
        )

    @classmethod
    def build_approved_candidate_feedback(
        cls,
        report: Report,
        *,
        released_at: datetime,
        include_scores: bool = True,
        approved_areas: list[str] | None = None,
        approved_recommendations: list[str] | None = None,
    ) -> CandidateReleasedFeedbackSchema:
        """Construct strictly allowlisted candidate-facing feedback for storage on release."""
        payload = report.full_payload_json or {}
        audio_metrics = payload.get("audio_metrics") or {}
        pauses = audio_metrics.get("pause_analysis") or {}

        cand_metrics = CandidateCommunicationMetricsSchema(
            speech_pace_wpm=audio_metrics.get("speech_pace_wpm"),
            speaking_pace_wpm=audio_metrics.get("speaking_pace_wpm"),
            filler_rate_pct=audio_metrics.get("filler_rate_pct"),
            total_filler_words=audio_metrics.get("total_filler_words"),
            total_recording_duration_seconds=audio_metrics.get(
                "total_recording_duration_seconds"
            ),
            speaking_duration_seconds=audio_metrics.get("speaking_duration_seconds"),
            pause_count=pauses.get("pause_count") if pauses.get("available") else None,
            avg_pause_duration_seconds=(
                pauses.get("avg_pause_duration_seconds") if pauses.get("available") else None
            ),
            vocabulary_ttr=audio_metrics.get("vocabulary_ttr"),
        )

        areas = (
            [str(x) for x in approved_areas]
            if approved_areas is not None
            else [str(x) for x in (report.weaknesses_json or [])]
        )
        recommendations = (
            [str(x) for x in approved_recommendations]
            if approved_recommendations is not None
            else [str(x) for x in (report.improvement_tips_json or [])]
        )

        return CandidateReleasedFeedbackSchema(
            report_id=report.id,
            version=report.version,
            generated_at=str(payload.get("generated_at") or report.created_at.isoformat()),
            released_at=released_at.isoformat(),
            overall_score=report.overall_score if include_scores else None,
            recommended_for_role=report.recommended_for_role if include_scores else None,
            scores=dict(report.dimension_scores_json or {}) if include_scores else None,
            communication_metrics=cand_metrics,
            strengths=[str(x) for x in (report.strengths_json or [])],
            areas_for_improvement=areas,
            recommendations=recommendations,
            assessment_limitations=[
                str(item) for item in (payload.get("assessment_limitations") or [])
            ],
            advisory_notice=str(
                payload.get("advisory_notice")
                or "AI feedback is advisory and intended for developmental guidance."
            ),
            requires_human_review=True,
        )

    @classmethod
    def build_candidate_released_feedback(
        cls, report: Report | None
    ) -> CandidateReleasedFeedbackSchema | None:
        """Return strictly allowlisted released feedback or None if pending/revoked."""
        if not cls.is_report_released(report):
            return None
        assert report is not None and report.candidate_feedback_json is not None
        return CandidateReleasedFeedbackSchema.model_validate(report.candidate_feedback_json)

    async def release_interview_report(
        self,
        *,
        session_id: uuid.UUID,
        payload: ReportReleaseRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> ReportReleaseResponse:
        """Idempotently approve & store allowlisted candidate feedback for latest report."""
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        await self._access.ensure_can_manage_release(
            interview=interview,
            actor=actor,
            action_name="interview.report.release_denied",
            ip_address=ip_address,
        )

        if interview.status != "completed":
            raise ConflictError(
                "Interview analysis must be completed before releasing feedback.",
                code="INTERVIEW_NOT_COMPLETED",
            )

        report = await self.get_latest_report(interview.id)
        if report is None:
            raise NotFoundError(
                "Analysis report has not been generated yet.",
                code="REPORT_NOT_FOUND",
            )

        clean_reason = (payload.reason or "").strip() or None
        if report.release_status == "released":
            self._audit.stage_event(
                action="interview.report.release_idempotent",
                resource_type="report",
                resource_id=report.id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(session_id),
                    "interview_id": str(interview.id),
                    "version": report.version,
                    "outcome": "released_idempotent",
                    "reason": clean_reason,
                },
            )
            await self._session.commit()
            return ReportReleaseResponse(
                session_id=session_id,
                report_id=report.id,
                version=report.version,
                release_status="released",
                released_at=report.released_at,
                released_by=report.released_by,
                revoked_at=report.revoked_at,
                revoked_by=report.revoked_by,
                idempotent=True,
                candidate_feedback=self.build_candidate_released_feedback(report),
                note="Report release already approved.",
            )

        now = utcnow()
        approved = self.build_approved_candidate_feedback(
            report,
            released_at=now,
            include_scores=payload.include_scores,
            approved_areas=payload.approved_areas_for_improvement,
            approved_recommendations=payload.approved_recommendations,
        )
        approved_dict = approved.model_dump(mode="json")

        res = await self._session.execute(
            update(Report)
            .where(
                Report.id == report.id,
                Report.release_status.in_(("pending", "revoked")),
            )
            .values(
                release_status="released",
                released_at=now,
                released_by=actor.id,
                revoked_at=None,
                revoked_by=None,
                candidate_feedback_json=approved_dict,
            )
        )
        if not getattr(res, "rowcount", 0):
            await self._session.rollback()
            latest = await self.get_latest_report(interview.id)
            if latest is not None and latest.release_status == "released":
                return ReportReleaseResponse(
                    session_id=session_id,
                    report_id=latest.id,
                    version=latest.version,
                    release_status="released",
                    released_at=latest.released_at,
                    released_by=latest.released_by,
                    idempotent=True,
                    candidate_feedback=self.build_candidate_released_feedback(latest),
                    note="Report release completed concurrently.",
                )
            raise ConflictError(
                "Report release state changed concurrently.",
                code="RELEASE_STATE_CONFLICT",
            )

        self._audit.stage_event(
            action="interview.report.released",
            resource_type="report",
            resource_id=report.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(session_id),
                "interview_id": str(interview.id),
                "version": report.version,
                "outcome": "released",
                "include_scores": payload.include_scores,
                "reason": clean_reason,
            },
        )
        await self._session.commit()
        refreshed = await self._session.get(Report, report.id)
        assert refreshed is not None
        return ReportReleaseResponse(
            session_id=session_id,
            report_id=refreshed.id,
            version=refreshed.version,
            release_status="released",
            released_at=refreshed.released_at,
            released_by=refreshed.released_by,
            revoked_at=refreshed.revoked_at,
            revoked_by=refreshed.revoked_by,
            idempotent=False,
            candidate_feedback=self.build_candidate_released_feedback(refreshed),
            note="Candidate feedback released.",
        )

    async def revoke_report_release(
        self,
        *,
        session_id: uuid.UUID,
        payload: ReportRevokeRequest,
        actor: User,
        ip_address: str | None = None,
    ) -> ReportReleaseResponse:
        """Revoke candidate access to released feedback immediately and audit."""
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        await self._access.ensure_can_manage_release(
            interview=interview,
            actor=actor,
            action_name="interview.report.release_denied",
            ip_address=ip_address,
        )

        report = await self.get_latest_report(interview.id)
        if report is None:
            raise NotFoundError(
                "Analysis report has not been generated yet.",
                code="REPORT_NOT_FOUND",
            )

        clean_reason = (payload.reason or "").strip() or None
        if report.release_status != "released":
            self._audit.stage_event(
                action="interview.report.revoke_idempotent",
                resource_type="report",
                resource_id=report.id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(session_id),
                    "interview_id": str(interview.id),
                    "version": report.version,
                    "outcome": f"{report.release_status}_idempotent",
                    "reason": clean_reason,
                },
            )
            await self._session.commit()
            return ReportReleaseResponse(
                session_id=session_id,
                report_id=report.id,
                version=report.version,
                release_status=report.release_status,  # type: ignore[arg-type]
                released_at=report.released_at,
                released_by=report.released_by,
                revoked_at=report.revoked_at,
                revoked_by=report.revoked_by,
                idempotent=True,
                candidate_feedback=None,
                note=(
                    "Report is not currently released; note that previously downloaded copies "
                    "cannot be recalled."
                ),
            )

        now = utcnow()
        res = await self._session.execute(
            update(Report)
            .where(Report.id == report.id, Report.release_status == "released")
            .values(
                release_status="revoked",
                revoked_at=now,
                revoked_by=actor.id,
                candidate_feedback_json=None,
            )
        )
        if not getattr(res, "rowcount", 0):
            await self._session.rollback()
            latest = await self.get_latest_report(interview.id)
            if latest is not None and latest.release_status == "revoked":
                return ReportReleaseResponse(
                    session_id=session_id,
                    report_id=latest.id,
                    version=latest.version,
                    release_status="revoked",
                    released_at=latest.released_at,
                    released_by=latest.released_by,
                    revoked_at=latest.revoked_at,
                    revoked_by=latest.revoked_by,
                    idempotent=True,
                    candidate_feedback=None,
                    note="Previously downloaded copies cannot be recalled.",
                )
            raise ConflictError(
                "Report release state changed concurrently.",
                code="RELEASE_STATE_CONFLICT",
            )

        self._audit.stage_event(
            action="interview.report.release_revoked",
            resource_type="report",
            resource_id=report.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(session_id),
                "interview_id": str(interview.id),
                "version": report.version,
                "outcome": "revoked",
                "reason": clean_reason,
            },
        )
        await self._session.commit()
        refreshed = await self._session.get(Report, report.id)
        assert refreshed is not None
        return ReportReleaseResponse(
            session_id=session_id,
            report_id=refreshed.id,
            version=refreshed.version,
            release_status="revoked",
            released_at=refreshed.released_at,
            released_by=refreshed.released_by,
            revoked_at=refreshed.revoked_at,
            revoked_by=refreshed.revoked_by,
            idempotent=False,
            candidate_feedback=None,
            note=(
                "Candidate feedback release revoked immediately. Previously downloaded copies "
                "cannot be recalled."
            ),
        )

    @classmethod
    def build_candidate_interview_detail(
        cls, interview: Interview, report: Report | None
    ) -> CandidateInterviewDetailResponse:
        feedback = cls.build_candidate_released_feedback(report)
        return CandidateInterviewDetailResponse(
            session_id=interview.session_id,
            interview_id=interview.id,
            job_role=interview.job_role,
            experience_level=interview.experience_level,
            media_type=interview.media_type,
            original_filename=interview.original_filename,
            file_size_bytes=interview.file_size_bytes,
            status=interview.status,
            created_at=interview.created_at,
            updated_at=interview.updated_at,
            report_released=feedback is not None,
            candidate_feedback=feedback,
        )

    @classmethod
    def build_candidate_dashboard_detail(
        cls, interview: Interview, report: Report | None
    ) -> CandidateDashboardDetailResponse:
        feedback = cls.build_candidate_released_feedback(report)
        return CandidateDashboardDetailResponse(
            session_id=str(interview.session_id),
            report=CandidateDashboardReportSchema(
                session_id=str(interview.session_id),
                generated_at=interview.updated_at.isoformat(),
                job_role=interview.job_role,
                experience_level=interview.experience_level,
                media_type=interview.media_type,
                original_filename=interview.original_filename,
                file_size_bytes=interview.file_size_bytes,
                status=interview.status,
                report_released=feedback is not None,
                candidate_feedback=feedback,
            ),
        )

    async def get_interview_detail_for_actor(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Interview, Report | None]:
        interview = await self.get_interview(
            session_id=session_id, actor=actor, ip_address=ip_address
        )
        report = await self.get_latest_report(interview.id)
        return interview, report

    async def get_interview_transcript(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        access_reason: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[Interview, Transcript]:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")
        await self._access.ensure_can_access_internal_artifacts(
            interview=interview,
            actor=actor,
            access_reason=access_reason,
            action_name="interview.transcript.viewed",
            resource_type="transcript",
            ip_address=ip_address,
        )
        transcript = await self._session.scalar(
            select(Transcript).where(Transcript.interview_id == interview.id)
        )
        if transcript is None:
            raise NotFoundError(
                "Interview transcript has not been generated yet.",
                code="TRANSCRIPT_NOT_FOUND",
            )
        clean_reason = (access_reason or "").strip() or None
        self._audit.stage_event(
            action="interview.transcript.viewed",
            resource_type="transcript",
            resource_id=transcript.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(session_id),
                "interview_id": str(interview.id),
                "outcome": "granted",
                "access_reason": clean_reason,
            },
        )
        await self._session.commit()
        return interview, transcript

    async def export_interview_report(
        self,
        *,
        session_id: uuid.UUID,
        export_format: str,
        actor: User,
        access_reason: str | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")
        await self._access.ensure_can_access_internal_artifacts(
            interview=interview,
            actor=actor,
            access_reason=access_reason,
            action_name="interview.report.exported",
            resource_type="report",
            ip_address=ip_address,
        )

        report = await self.get_latest_report(interview.id)
        if report is None:
            raise NotFoundError(
                "Analysis report has not been generated yet.",
                code="REPORT_NOT_FOUND",
            )

        clean_reason = (access_reason or "").strip() or None
        sanitized = self.sanitize_report_payload(report)
        if export_format == "json":
            self._audit.stage_event(
                action="interview.report.exported",
                resource_type="report",
                resource_id=report.id,
                status="success",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(session_id),
                    "interview_id": str(interview.id),
                    "format": "json",
                    "version": report.version,
                    "outcome": "granted",
                    "access_reason": clean_reason,
                },
            )
            await self._session.commit()
            return {"format": "json", "payload": sanitized}

        pdf_s3_key = str(
            sanitized.get("pdf_s3_key")
            or build_pdf_export_s3_key(
                raw_s3_key=interview.s3_key,
                interview_id=interview.id,
                version=report.version,
            )
        )
        try:
            await self._storage.head_object(pdf_s3_key)
        except StorageObjectNotFoundError:
            pdf_bytes = await asyncio.to_thread(generate_report_pdf_bytes, sanitized)
            await asyncio.to_thread(
                self._storage.upload_bytes_sync,
                key=pdf_s3_key,
                data=pdf_bytes,
                content_type="application/pdf",
                bucket=interview.s3_bucket,
            )

        filename = f"interview_report_{session_id}_v{report.version}.pdf"
        download_url, expires_in = await self._storage.generate_presigned_get_url(
            key=pdf_s3_key,
            filename=filename,
        )
        self._audit.stage_event(
            action="interview.report.exported",
            resource_type="report",
            resource_id=report.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(session_id),
                "interview_id": str(interview.id),
                "format": "pdf",
                "version": report.version,
                "outcome": "granted",
                "access_reason": clean_reason,
            },
        )
        await self._session.commit()
        return {
            "format": "pdf",
            "session_id": session_id,
            "report_id": report.id,
            "version": report.version,
            "filename": filename,
            "download_url": download_url,
            "expires_in": expires_in,
        }

    async def get_authorized_media_download_url(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> tuple[Interview, str, int]:
        interview = await self.get_interview(
            session_id=session_id, actor=actor, ip_address=ip_address
        )
        if interview.status == "pending_upload":
            raise BadRequestError(
                "Interview media upload has not been completed yet.",
                code="MEDIA_NOT_UPLOADED",
            )

        await self._storage.head_object(interview.s3_key)
        url, expires_in = await self._storage.generate_presigned_get_url(
            key=interview.s3_key,
            filename=interview.original_filename,
        )
        self._audit.stage_event(
            action="interview.media.url_issued",
            resource_type="interview",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"session_id": str(session_id)},
        )
        await self._session.commit()
        return interview, url, expires_in

    async def delete_interview(
        self,
        *,
        session_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> None:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        s3_key = interview.s3_key
        s3_bucket = interview.s3_bucket
        interview_prefix = s3_key.rsplit("/raw/", 1)[0] + "/"
        existing_reports = list(
            (
                await self._session.scalars(
                    select(Report).where(Report.interview_id == interview.id)
                )
            ).all()
        )
        export_keys = [
            str((r.full_payload_json or {}).get("pdf_s3_key"))
            for r in existing_reports
            if (r.full_payload_json or {}).get("pdf_s3_key")
        ]
        await self._repo.soft_delete_interview(interview)

        # Cancel any queued tasks for this interview so they don't start after deletion.
        from sqlalchemy import update

        await self._session.execute(
            update(Task)
            .where(
                Task.interview_id == interview.id,
                Task.status.in_(ACTIVE_TASK_STATUSES),
            )
            .values(status="cancelled", current_stage="cancelled")
        )

        purge_task_id = uuid.uuid4()
        purge_task = Task(
            id=purge_task_id,
            interview_id=interview.id,
            triggered_by=actor.id,
            task_type="s3_purge",
            status="queued",
            current_stage="queued",
            progress_pct=0,
            max_attempts=self._settings.celery_task_max_retries,
            metadata_json={
                "s3_bucket": s3_bucket,
                "s3_key": s3_key,
                "prefix": interview_prefix,
            },
        )
        purge_event = OutboxEvent(
            aggregate_type="task",
            aggregate_id=purge_task_id,
            event_type=TASK_S3_PURGE,
            queue_name=QUEUE_MAINTENANCE,
            payload_json={
                "task_id": str(purge_task_id),
                "interview_id": str(interview.id),
                "session_id": str(session_id),
                "s3_bucket": s3_bucket,
                "s3_key": s3_key,
                "prefix": interview_prefix,
            },
            status="pending",
        )
        self._session.add(purge_task)
        self._session.add(purge_event)

        self._audit.stage_event(
            action="interview.deleted",
            resource_type="interview",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"session_id": str(session_id), "purge_task_id": str(purge_task_id)},
        )
        await self._session.commit()

        # Best-effort immediate S3 delete; Phase 4 `s3_purge` maintenance worker guarantees
        # idempotent cleanup of derived artifacts and transient failures via the outbox.
        await self._compensating_delete_s3(s3_key)
        for exp_key in export_keys:
            await self._compensating_delete_s3(exp_key)

    async def assign_interviewer(
        self,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        assignment_role: str,
        actor: User,
        ip_address: str | None = None,
    ) -> InterviewAssignment:
        if assignment_role not in VALID_ASSIGNMENT_ROLES:
            raise BadRequestError(
                f"Invalid assignment_role '{assignment_role}'.",
                code="INVALID_ASSIGNMENT_ROLE",
            )

        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        target_user = await self._user_repo.get_by_id(user_id)
        if target_user is None:
            raise NotFoundError("Target user not found.", code="USER_NOT_FOUND")
        if target_user.role not in {"interviewer", "admin"}:
            raise BadRequestError(
                "Only interviewers or admins can be assigned to review an interview.",
                code="INVALID_ASSIGNEE_ROLE",
            )

        existing = await self._repo.get_assignment(interview.id, user_id)
        if existing is not None:
            raise ConflictError(
                "User is already assigned to this interview.",
                code="ASSIGNMENT_ALREADY_EXISTS",
            )

        assignment = InterviewAssignment(
            interview_id=interview.id,
            user_id=user_id,
            assignment_role=assignment_role,
            assigned_by=actor.id,
        )
        self._repo.add_assignment(assignment)
        await self._session.flush()

        self._audit.stage_event(
            action="interview.assignment.created",
            resource_type="interview_assignment",
            resource_id=assignment.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "interview_id": str(interview.id),
                "assignee_id": str(user_id),
                "assignment_role": assignment_role,
            },
        )
        await self._session.commit()
        await self._session.refresh(assignment)
        return assignment

    async def revoke_assignment(
        self,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        actor: User,
        ip_address: str | None = None,
    ) -> None:
        interview = await self._repo.get_active_by_session_id(session_id)
        if interview is None:
            raise NotFoundError("Interview session not found.", code="INTERVIEW_NOT_FOUND")

        assignment = await self._repo.get_assignment(interview.id, user_id)
        if assignment is None:
            raise NotFoundError("Assignment not found.", code="ASSIGNMENT_NOT_FOUND")

        assignment_id = assignment.id
        await self._repo.delete_assignment(assignment)
        self._audit.stage_event(
            action="interview.assignment.revoked",
            resource_type="interview_assignment",
            resource_id=assignment_id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "interview_id": str(interview.id),
                "assignee_id": str(user_id),
            },
        )
        await self._session.commit()

    async def _compensating_delete_s3(self, s3_key: str) -> None:
        try:
            await self._storage.delete_object(s3_key)
        except Exception as exc:
            logger.warning(
                "s3_compensating_delete_failed",
                s3_key=s3_key,
                error=str(exc),
            )
