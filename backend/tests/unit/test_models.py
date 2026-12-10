import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.modules.ai_pipeline.models import Metric, Report, Transcript
from app.modules.audit.models import AuditLog
from app.modules.auth.models import RefreshToken
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.resumes.models import Resume
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.users.models import User
from app.shared.base_model import Base
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

EXPECTED_TABLES = {
    "users",
    "interviews",
    "transcripts",
    "metrics",
    "reports",
    "resumes",
    "tasks",
    "refresh_tokens",
    "interview_assignments",
    "audit_logs",
    "outbox_events",
}


def test_all_11_tables_registered_in_metadata() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES


async def test_full_relational_graph_and_cascade(async_db_session: AsyncSession) -> None:
    recruiter = User(
        email="recruiter@example.com",
        password_hash="$argon2id$v=19$m=65536,t=3,p=2$salt$hash",
        full_name="Recruiter One",
        role="recruiter",
    )
    interviewer = User(
        email="interviewer@example.com",
        password_hash="$argon2id$v=19$m=65536,t=3,p=2$salt$hash",
        full_name="Interviewer One",
        role="interviewer",
    )
    candidate = User(
        email="candidate@example.com",
        password_hash="$argon2id$v=19$m=65536,t=3,p=2$salt$hash",
        full_name="Candidate One",
        role="candidate",
    )
    async_db_session.add_all([recruiter, interviewer, candidate])
    await async_db_session.flush()

    token = RefreshToken(
        user_id=recruiter.id,
        family_id=uuid.uuid4(),
        token_hash="a" * 64,
        expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    interview = Interview(
        owner_id=recruiter.id,
        candidate_id=candidate.id,
        candidate_name="Candidate One",
        candidate_email="candidate@example.com",
        job_role="Backend Engineer",
        experience_level="senior",
        media_type="video",
        s3_bucket="iars-dev-media",
        s3_key=f"interviews/2026/12/{uuid.uuid4()}/raw/video.mp4",
        original_filename="video.mp4",
        content_type="video/mp4",
        file_size_bytes=1024000,
        status="uploaded",
    )
    async_db_session.add_all([token, interview])
    await async_db_session.flush()

    assignment = InterviewAssignment(
        interview_id=interview.id,
        user_id=interviewer.id,
        assignment_role="lead_interviewer",
        assigned_by=recruiter.id,
    )
    transcript = Transcript(
        interview_id=interview.id,
        full_text="Hello world interview response.",
        segments_json=[{"start": 0.0, "end": 2.5, "text": "Hello world interview response."}],
        word_count=4,
        duration_seconds=2.5,
    )
    metric = Metric(
        interview_id=interview.id,
        speech_pace_wpm=130.0,
        filler_rate_pct=1.5,
        total_filler_words=1,
        pause_count=0,
        total_pause_seconds=0.0,
        vocabulary_ttr=0.95,
    )
    report = Report(
        interview_id=interview.id,
        version=1,
        overall_score=85,
        recommended_for_role=True,
        model_name="gemini-2.5-flash",
        summary_text="Strong backend fundamentals.",
        dimension_scores_json={"technical_knowledge": 9},
        strengths_json=["Clear architecture"],
        weaknesses_json=["Minor pacing rush"],
        improvement_tips_json=["Pause between sections"],
        full_payload_json={"overall_score": 85},
    )
    resume = Resume(
        interview_id=interview.id,
        uploaded_by=recruiter.id,
        s3_bucket="iars-dev-media",
        s3_key="resumes/2026/12/resume.pdf",
        original_filename="resume.pdf",
        job_role="Backend Engineer",
        match_score=88.5,
        matched_skills_json=["Python", "PostgreSQL"],
        missing_skills_json=["Kubernetes"],
        recommendations_json=["Highlight distributed systems"],
        evaluation_json={"match_score": 88.5},
    )
    task = Task(
        interview_id=interview.id,
        triggered_by=recruiter.id,
        task_type="interview_analysis",
        status="queued",
        current_stage="queued",
        progress_pct=0,
    )
    outbox = OutboxEvent(
        aggregate_type="task",
        aggregate_id=uuid.uuid4(),
        event_type="interview.analysis.requested",
        queue_name="ai",
        payload_json={"session_id": str(interview.session_id)},
    )
    audit = AuditLog(
        actor_id=recruiter.id,
        actor_role="recruiter",
        action="interview.upload",
        resource_type="interview",
        resource_id=interview.id,
        status="success",
    )
    async_db_session.add_all(
        [assignment, transcript, metric, report, resume, task, outbox, audit]
    )
    await async_db_session.commit()

    # Verify cascade delete on interview removes dependent transcript/metric/report/task
    # and sets resume.interview_id to NULL
    await async_db_session.delete(interview)
    await async_db_session.commit()

    assert (await async_db_session.scalars(select(Transcript))).all() == []
    assert (await async_db_session.scalars(select(Metric))).all() == []
    assert (await async_db_session.scalars(select(Report))).all() == []
    assert (await async_db_session.scalars(select(Task))).all() == []
    remaining_resumes = (await async_db_session.scalars(select(Resume))).all()
    assert len(remaining_resumes) == 1
    assert remaining_resumes[0].interview_id is None


async def test_role_check_constraint_enforced(async_db_session: AsyncSession) -> None:
    bad_user = User(
        email="bad@example.com",
        password_hash="hash",
        full_name="Bad Role",
        role="superuser",
    )
    async_db_session.add(bad_user)
    with pytest.raises(IntegrityError):
        await async_db_session.commit()
    await async_db_session.rollback()
