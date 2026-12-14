"""Async PostgreSQL repository for persisted resumes and ATS evaluation outputs."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.resumes.models import Resume


class ResumeRepository:
    """Data-access layer restricted strictly to the `resumes` table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, resume: Resume) -> Resume:
        self._session.add(resume)
        return resume

    async def get_by_id(self, resume_id: uuid.UUID) -> Resume | None:
        return await self._session.get(Resume, resume_id)

    async def list_by_interview(self, interview_id: uuid.UUID) -> list[Resume]:
        stmt = (
            select(Resume)
            .where(Resume.interview_id == interview_id)
            .order_by(Resume.created_at.desc())
        )
        res = await self._session.scalars(stmt)
        return list(res.all())
