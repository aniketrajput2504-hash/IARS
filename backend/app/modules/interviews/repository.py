import uuid

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.interviews.models import Interview, InterviewAssignment
from app.shared.base_model import utcnow


class InterviewRepository:
    """Data-access layer for interview metadata and assignments."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_by_session_id(self, session_id: uuid.UUID) -> Interview | None:
        stmt = select(Interview).where(
            Interview.session_id == session_id,
            Interview.deleted_at.is_(None),
        )
        return await self._session.scalar(stmt)

    async def is_user_assigned(self, interview_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        stmt = select(
            exists().where(
                InterviewAssignment.interview_id == interview_id,
                InterviewAssignment.user_id == user_id,
            )
        )
        return bool(await self._session.scalar(stmt))

    async def list_scoped(
        self,
        *,
        user_id: uuid.UUID,
        role: str,
    ) -> list[Interview]:
        stmt = select(Interview).where(Interview.deleted_at.is_(None))
        if role == "admin":
            pass
        elif role == "interviewer":
            assigned_exists = exists().where(
                InterviewAssignment.interview_id == Interview.id,
                InterviewAssignment.user_id == user_id,
            )
            stmt = stmt.where(assigned_exists)
        else:
            # Candidate sees only own records
            stmt = stmt.where(
                or_(Interview.candidate_id == user_id, Interview.owner_id == user_id)
            )
        stmt = stmt.order_by(Interview.created_at.desc())
        return list((await self._session.scalars(stmt)).all())

    async def get_assignment(
        self, interview_id: uuid.UUID, user_id: uuid.UUID
    ) -> InterviewAssignment | None:
        stmt = select(InterviewAssignment).where(
            InterviewAssignment.interview_id == interview_id,
            InterviewAssignment.user_id == user_id,
        )
        return await self._session.scalar(stmt)

    def add_assignment(self, assignment: InterviewAssignment) -> InterviewAssignment:
        self._session.add(assignment)
        return assignment

    async def delete_assignment(self, assignment: InterviewAssignment) -> None:
        await self._session.delete(assignment)

    async def soft_delete_interview(self, interview: Interview) -> None:
        interview.deleted_at = utcnow()
        interview.status = "deleted"
