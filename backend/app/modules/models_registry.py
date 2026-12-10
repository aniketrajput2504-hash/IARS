"""Imports all SQLAlchemy ORM models so Base.metadata is fully populated for Alembic."""

from app.modules.ai_pipeline.models import Metric, Report, Transcript
from app.modules.audit.models import AuditLog
from app.modules.auth.models import RefreshToken
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.resumes.models import Resume
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.users.models import User

__all__ = [
    "AuditLog",
    "Interview",
    "InterviewAssignment",
    "Metric",
    "OutboxEvent",
    "RefreshToken",
    "Report",
    "Resume",
    "Task",
    "Transcript",
    "User",
]
