from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError
from app.modules.audit.service import AuditService
from app.modules.interviews.models import Interview
from app.modules.interviews.repository import InterviewRepository
from app.modules.users.models import User


class InterviewAccessChecker:
    """Enforces resource-level RBAC and records denial audit logs."""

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
            details={"session_id": str(interview.session_id)},
        )
        raise ForbiddenError(
            "You do not have permission to access this interview.",
            code="RESOURCE_ACCESS_DENIED",
        )
