import uuid

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.interviews.models import Interview, InterviewAssignment
from app.shared.base_model import utcnow


class InterviewRepository:
    """Data-access layer for interview metadata and assignments."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, interview: Interview) -> Interview:
        self._session.add(interview)
        return interview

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
        status: str | None = None,
        job_role: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Interview], int]:
        filters: list[ColumnElement[bool]] = [Interview.deleted_at.is_(None)]

        if role == "admin":
            pass
        elif role == "interviewer":
            assigned_exists = exists().where(
                InterviewAssignment.interview_id == Interview.id,
                InterviewAssignment.user_id == user_id,
            )
            filters.append(assigned_exists)
        else:
            filters.append(
                or_(Interview.candidate_id == user_id, Interview.owner_id == user_id)
            )

        if status:
            filters.append(Interview.status == status)
        if job_role:
            filters.append(func.lower(Interview.job_role) == job_role.strip().lower())
        if search:
            pattern = f"%{search.strip().lower()}%"
            filters.append(
                or_(
                    func.lower(Interview.job_role).like(pattern),
                    func.lower(Interview.original_filename).like(pattern),
                    func.lower(func.coalesce(Interview.candidate_name, "")).like(pattern),
                    func.lower(func.coalesce(Interview.candidate_email, "")).like(pattern),
                )
            )

        count_stmt = select(func.count(Interview.id)).where(*filters)
        total = int((await self._session.scalar(count_stmt)) or 0)

        stmt = (
            select(Interview)
            .where(*filters)
            .order_by(Interview.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = list((await self._session.scalars(stmt)).all())
        return items, total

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
