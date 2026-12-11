import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.audit.service import AuditService
from app.modules.interviews.authorization import InterviewAccessChecker
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.interviews.repository import InterviewRepository
from app.modules.users.models import User
from app.modules.users.repository import UserRepository

VALID_ASSIGNMENT_ROLES = {"lead_interviewer", "panelist", "reviewer"}


class InterviewService:
    """Interview metadata, authorization scoping, assignments, and deletion."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = InterviewRepository(session)
        self._user_repo = UserRepository(session)
        self._access = InterviewAccessChecker(session)
        self._audit = AuditService(session)

    async def list_interviews(self, *, actor: User) -> list[Interview]:
        return await self._repo.list_scoped(user_id=actor.id, role=actor.role)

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
        await self._repo.soft_delete_interview(interview)
        self._audit.stage_event(
            action="interview.deleted",
            resource_type="interview",
            resource_id=interview.id,
            status="success",
            actor_id=actor.id,
            actor_role=actor.role,
            ip_address=ip_address,
            details={"session_id": str(session_id)},
        )
        await self._session.commit()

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
