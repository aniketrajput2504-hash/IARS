from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError
from app.modules.audit.service import AuditService
from app.modules.interviews.models import Interview
from app.modules.interviews.repository import InterviewRepository
from app.modules.users.models import User


class InterviewAccessChecker:
    """Enforces resource-level RBAC and records security audit logs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = InterviewRepository(session)
        self._audit = AuditService(session)

    async def ensure_can_read(
        self,
        *,
        interview: Interview,
        actor: User,
        ip_address: str | None = None,
    ) -> None:
        if actor.role == "admin":
            return

        if actor.role == "interviewer":
            assigned = await self._repo.is_user_assigned(interview.id, actor.id)
            if assigned:
                return
        elif actor.role == "candidate" and (
            interview.candidate_id == actor.id or interview.owner_id == actor.id
        ):
            return

        await self._audit.record_and_commit(
            action="authz.resource_denied",
            resource_type="interview",
            resource_id=interview.id,
            status="denied",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"session_id": str(interview.session_id), "outcome": "denied"},
        )
        raise ForbiddenError(
            "You do not have permission to access this interview.",
            code="RESOURCE_ACCESS_DENIED",
        )

    async def ensure_can_access_internal_artifacts(
        self,
        *,
        interview: Interview,
        actor: User,
        access_reason: str | None = None,
        action_name: str = "interview.report.exported",
        resource_type: str = "report",
        ip_address: str | None = None,
    ) -> None:
        """Enforce explicit RBAC on sensitive internal transcripts and exports.

        - `interviewer`: must hold an explicit `InterviewAssignment` row.
        - `admin`: admin status alone is insufficient; requires explicit assignment or
          a documented `access_reason` (>= 5 chars) recorded in audit logs.
        """
        clean_reason = (access_reason or "").strip()

        if actor.role == "interviewer":
            assigned = await self._repo.is_user_assigned(interview.id, actor.id)
            if assigned:
                return

        if actor.role == "admin":
            assigned = await self._repo.is_user_assigned(interview.id, actor.id)
            if assigned or len(clean_reason) >= 5:
                return

            await self._audit.record_and_commit(
                action=action_name,
                resource_type=resource_type,
                resource_id=interview.id,
                status="denied",
                actor_id=actor.id,
                actor_role=actor.role,
                ip_address=ip_address,
                details={
                    "session_id": str(interview.session_id),
                    "interview_id": str(interview.id),
                    "outcome": "denied",
                    "denial_reason": "explicit_access_reason_required",
                },
            )
            raise ForbiddenError(
                "Administrator access to sensitive transcripts/exports requires an explicit "
                "access reason (>= 5 characters) or an interview assignment.",
                code="EXPLICIT_ACCESS_REASON_REQUIRED",
            )

        await self._audit.record_and_commit(
            action=action_name,
            resource_type=resource_type,
            resource_id=interview.id,
            status="denied",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(interview.session_id),
                "interview_id": str(interview.id),
                "outcome": "denied",
            },
        )
        raise ForbiddenError(
            "You do not have permission to access interview transcripts or exports.",
            code="RESOURCE_ACCESS_DENIED",
        )

    async def ensure_can_manage_release(
        self,
        *,
        interview: Interview,
        actor: User,
        action_name: str = "interview.report.release_denied",
        ip_address: str | None = None,
    ) -> None:
        """Allow only `admin` or an explicitly assigned `interviewer` to release/revoke reports."""
        if actor.role == "admin":
            return
        if actor.role == "interviewer":
            assigned = await self._repo.is_user_assigned(interview.id, actor.id)
            if assigned:
                return

        await self._audit.record_and_commit(
            action=action_name,
            resource_type="report",
            resource_id=interview.id,
            status="denied",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={
                "session_id": str(interview.session_id),
                "interview_id": str(interview.id),
                "outcome": "denied",
            },
        )
        raise ForbiddenError(
            "Only administrators or assigned interviewers may manage report releases.",
            code="RESOURCE_ACCESS_DENIED",
        )
