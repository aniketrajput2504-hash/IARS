import uuid

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.interviews.repository import InterviewRepository
from app.modules.interviews.schemas import PresignUploadRequest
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

        interview_id = uuid.uuid4()
        session_id = uuid.uuid4()
        s3_key = build_interview_s3_key(interview_id, session_id, ext)

        interview = Interview(
            id=interview_id,
            session_id=session_id,
            owner_id=actor.id,
            candidate_id=actor.id if actor.role == "candidate" else None,
            candidate_name=payload.candidate_name,
            candidate_email=(
                payload.candidate_email.lower() if payload.candidate_email else None
            ),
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
        ip_address: str | None = None,
    ) -> Interview:
        if experience_level not in VALID_EXPERIENCE_LEVELS:
            raise BadRequestError(
                f"Invalid experience_level '{experience_level}'.",
                code="INVALID_EXPERIENCE_LEVEL",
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
            candidate_id=actor.id if actor.role == "candidate" else None,
            candidate_name=candidate_name,
            candidate_email=candidate_email.strip().lower() if candidate_email else None,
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
