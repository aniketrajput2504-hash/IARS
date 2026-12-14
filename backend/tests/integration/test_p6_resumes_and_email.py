"""Preliminary SQLite/FakeS3/mocked-AI integration tests for Phase 6 (P6-T1 & P6-T2)."""

from __future__ import annotations

import io
import uuid
from unittest.mock import MagicMock

import docx
import pytest
from app.core.database import db_manager
from app.core.exceptions import IARSError
from app.modules.ai_pipeline.models import Report, Transcript
from app.modules.audit.models import AuditLog
from app.modules.interviews.models import Interview
from app.modules.notifications.sender import (
    EmailSendResult,
    PermanentNotificationError,
    TransientNotificationError,
)
from app.modules.notifications.worker import execute_send_notification_job
from app.modules.resumes.matcher import (
    ResumeAlignmentResult,
    ResumeMatchResult,
)
from app.modules.resumes.models import Resume
from app.modules.resumes.router import get_resume_matcher
from app.modules.resumes.schemas import ResumeMatchOutput, ResumeSessionAlignmentOutput
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.users.models import User
from httpx import AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker


class _FakeMatcher:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def match_resume(self, **_kw) -> ResumeMatchResult:
        if self.fail:
            raise IARSError("Gemini unavailable", code="AI_PROVIDER_UNAVAILABLE", status_code=502)
        return ResumeMatchResult(
            output=ResumeMatchOutput(
                match_score=86.0,
                matched_skills=["Python", "PostgreSQL"],
                missing_skills=["Terraform"],
                recommendations=["Add cloud infra examples"],
                experience_fit="strong",
                summary="Good backend match.",
            ),
            model_name="gemini-2.5-flash",
            prompt_version="resume-v1.0",
            latency_ms=42,
        )

    async def match_with_interview(self, **_kw) -> ResumeAlignmentResult:
        if self.fail:
            raise IARSError("Gemini unavailable", code="AI_PROVIDER_UNAVAILABLE", status_code=502)
        return ResumeAlignmentResult(
            output=ResumeSessionAlignmentOutput(
                alignment_score=82.0,
                strengths_confirmed=["FastAPI architecture"],
                gaps_or_discrepancies=["Resume mentions Kafka; not detailed in answers"],
                follow_up_questions=["Walk through a Kafka consumer group rebalance."],
                summary="Consistent technical depth.",
                assessment_limitations=["Single session snapshot."],
            ),
            model_name="gemini-2.5-flash",
            prompt_version="resume-v1.0",
            latency_ms=55,
        )


def _docx_bytes(text: str = "Python developer experienced with FastAPI and Redis") -> bytes:
    d = docx.Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def _create_user_and_token(
    client: AsyncClient, *, email: str, role: str
) -> tuple[uuid.UUID, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword!123", "full_name": role.title()},
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["id"])

    if role != "candidate":
        assert db_manager.async_session_factory is not None
        async with db_manager.async_session_factory() as session:
            user = await session.get(User, user_id)
            assert user is not None
            user.role = role
            await session.commit()

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    assert login.status_code == 200
    return user_id, login.json()["access_token"]


async def _seed_completed_interview_with_report(
    *,
    owner_id: uuid.UUID,
    candidate_id: uuid.UUID | None,
    candidate_email: str | None,
    candidate_name: str = "Alice Candidate",
    with_transcript: bool = True,
    release_status: str = "pending",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    assert db_manager.async_session_factory is not None
    interview_id = uuid.uuid4()
    session_id = uuid.uuid4()
    report_id = uuid.uuid4()
    async with db_manager.async_session_factory() as session:
        interview = Interview(
            id=interview_id,
            session_id=session_id,
            owner_id=owner_id,
            candidate_id=candidate_id,
            candidate_name=candidate_name,
            candidate_email=candidate_email,
            job_role="Backend Engineer",
            experience_level="mid",
            media_type="audio",
            s3_bucket="iars-test-media",
            s3_key=f"interviews/2026/12/{interview_id}/raw/{session_id}.wav",
            original_filename="interview.wav",
            content_type="audio/wav",
            file_size_bytes=4096,
            status="completed",
        )
        session.add(interview)
        if with_transcript:
            session.add(
                Transcript(
                    interview_id=interview_id,
                    full_text="We designed an async FastAPI and PostgreSQL outbox relay.",
                    language="en",
                    provider="groq",
                    model_name="whisper-large-v3",
                    word_count=9,
                    duration_seconds=12.0,
                    segments_json=[{"start": 0.0, "end": 5.0, "text": "We designed..."}],
                )
            )
        cand_feedback = (
            {
                "report_id": str(report_id),
                "version": 1,
                "generated_at": "2026-12-13T20:00:00Z",
                "released_at": "2026-12-13T20:05:00Z",
                "overall_score": 88,
                "recommended_for_role": True,
                "scores": {"communication_clarity": 9, "technical_knowledge": 9},
                "communication_metrics": {"speech_pace_wpm": 138.0},
                "strengths": ["Clear PostgreSQL transaction design"],
                "areas_for_improvement": ["Expand observability examples"],
                "recommendations": ["Practice load calculation"],
                "assessment_limitations": ["Single technical screen"],
                "advisory_notice": "Advisory AI feedback requiring human review.",
                "requires_human_review": True,
            }
            if release_status == "released"
            else None
        )
        report = Report(
            id=report_id,
            interview_id=interview_id,
            version=1,
            overall_score=88,
            recommended_for_role=True,
            summary_text="Strong async architecture.",
            dimension_scores_json={"communication_clarity": 9, "technical_knowledge": 9},
            strengths_json=["Clear PostgreSQL transaction design"],
            weaknesses_json=["Expand observability examples"],
            improvement_tips_json=["Practice load calculation"],
            full_payload_json={
                "internal_notes": "SECRET_INTERNAL_RUBRIC_NOTE_DO_NOT_EMAIL",
                "raw_transcript_quotes": ["PRIVATE_VERBATIM_QUOTE"],
                "strengths": ["Clear PostgreSQL transaction design"],
                "weaknesses": ["Expand observability examples"],
                "improvement_tips": ["Practice load calculation"],
                "communication_metrics": {"speech_pace_wpm": 138.0},
                "assessment_limitations": ["Single technical screen"],
            },
            model_name="gemini-2.5-flash",
            prompt_version="v1.0",
            release_status=release_status,
            candidate_feedback_json=cand_feedback,
        )
        session.add(report)
        await session.commit()
    return interview_id, session_id, report_id


def _sync_factory_for_app_db():
    assert db_manager.async_engine is not None
    sync_url = str(db_manager.async_engine.url).replace("+aiosqlite", "")
    engine = create_engine(sync_url)
    return sessionmaker(bind=engine, expire_on_commit=False), engine


async def test_resume_upload_and_match_versioned_legacy_and_compensating_cleanup(
    app_client: tuple[AsyncClient, object],
) -> None:
    client, _ = app_client
    app = client._transport.app  # type: ignore[attr-defined]
    fake_s3 = app.state.fake_s3_client

    matcher = _FakeMatcher()
    app.dependency_overrides[get_resume_matcher] = lambda: matcher

    cand_id, cand_tok = await _create_user_and_token(
        client, email="rescand@example.com", role="candidate"
    )

    # 1. Valid DOCX upload on versioned endpoint -> 200 OK, private S3 + DB + audit
    resp = await client.post(
        "/api/v1/resumes/upload-and-match",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={
            "file": (
                "alice_cv.docx",
                _docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"job_role": "Backend Engineer", "job_description": "Python, PostgreSQL"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["match_score"] == 86.0
    assert body["s3_key"].startswith("resumes/")
    assert ("iars-test-media", body["s3_key"]) in fake_s3.objects

    # 2. Valid TXT upload on legacy endpoint -> 200 OK parity
    leg = await client.post(
        "/api/resume/upload-and-match",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("cv.txt", b"Senior Python and FastAPI engineer.", "text/plain")},
        data={"job_role": "API Engineer", "job_description": "FastAPI"},
    )
    assert leg.status_code == 200
    assert leg.json()["match_score"] == 86.0

    # 3. Spoofed PDF signature rejected cleanly without touching S3
    s3_count_before = len(fake_s3.objects)
    spoof = await client.post(
        "/api/v1/resumes/upload-and-match",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("evil.pdf", b"MZ_FAKE_EXECUTABLE", "application/pdf")},
        data={"job_role": "SWE"},
    )
    assert spoof.status_code == 400
    assert spoof.json()["error"]["code"] == "INVALID_RESUME_SIGNATURE"
    assert len(fake_s3.objects) == s3_count_before

    # 4. Oversized TXT (> max_resume_upload_bytes) rejected cleanly
    huge_txt = b"A" * (10 * 1024 * 1024 + 32)
    oversize = await client.post(
        "/api/v1/resumes/upload-and-match",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("huge.txt", huge_txt, "text/plain")},
        data={"job_role": "SWE"},
    )
    assert oversize.status_code == 400
    assert oversize.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert len(fake_s3.objects) == s3_count_before

    # 5. If Gemini fails after S3 upload, compensating S3 delete cleans up object and DB rolls back
    app.dependency_overrides[get_resume_matcher] = lambda: _FakeMatcher(fail=True)
    fail_resp = await client.post(
        "/api/v1/resumes/upload-and-match",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("retry.txt", b"Python developer", "text/plain")},
        data={"job_role": "SWE"},
    )
    assert fail_resp.status_code == 502
    assert len(fake_s3.objects) == s3_count_before

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        resumes = list((await session.scalars(select(Resume))).all())
        assert len(resumes) == 2
        assert all(r.uploaded_by == cand_id for r in resumes)
        audits = list(
            (
                await session.scalars(
                    select(AuditLog).where(AuditLog.action == "resume.uploaded_and_matched")
                )
            ).all()
        )
        assert len(audits) == 2


async def test_resume_match_with_session_rbac_and_legacy_parity(
    app_client: tuple[AsyncClient, object],
) -> None:
    client, _ = app_client
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_resume_matcher] = lambda: _FakeMatcher()

    admin_id, admin_tok = await _create_user_and_token(
        client, email="rmadmin@example.com", role="admin"
    )
    _, int_tok = await _create_user_and_token(
        client, email="rminterviewer@example.com", role="interviewer"
    )
    cand_id, cand_tok = await _create_user_and_token(
        client, email="rmcand@example.com", role="candidate"
    )

    interview_id, session_id, _ = await _seed_completed_interview_with_report(
        owner_id=admin_id,
        candidate_id=cand_id,
        candidate_email="rmcand@example.com",
        with_transcript=True,
        release_status="released",
    )

    # Candidate -> 403
    cand_resp = await client.post(
        "/api/v1/resumes/match-with-session",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"resume_file": ("cv.txt", b"FastAPI developer", "text/plain")},
        data={"session_id": str(session_id)},
    )
    assert cand_resp.status_code == 403

    # Unassigned interviewer -> 403
    unassigned_resp = await client.post(
        "/api/v1/resumes/match-with-session",
        headers={"Authorization": f"Bearer {int_tok}"},
        files={"resume_file": ("cv.txt", b"FastAPI developer", "text/plain")},
        data={"session_id": str(session_id)},
    )
    assert unassigned_resp.status_code == 403
    assert unassigned_resp.json()["error"]["code"] == "RESOURCE_ACCESS_DENIED"

    # Admin -> 200 on versioned & legacy endpoints
    ok_v1 = await client.post(
        "/api/v1/resumes/match-with-session",
        headers={"Authorization": f"Bearer {admin_tok}"},
        files={"resume_file": ("cv.txt", b"FastAPI and PostgreSQL", "text/plain")},
        data={"session_id": str(session_id), "job_role": "Backend Engineer"},
    )
    assert ok_v1.status_code == 200
    assert ok_v1.json()["session_id"] == str(session_id)
    assert ok_v1.json()["resume_interview_alignment"]["alignment_score"] == 82.0

    ok_leg = await client.post(
        "/api/resume/match-with-session",
        headers={"Authorization": f"Bearer {admin_tok}"},
        files={"resume_file": ("cv2.txt", b"FastAPI and PostgreSQL", "text/plain")},
        data={"session_id": str(session_id), "job_role": "Backend Engineer"},
    )
    assert ok_leg.status_code == 200
    assert ok_leg.json()["resume_interview_alignment"]["alignment_score"] == 82.0

    # Interview missing transcript -> 409
    _, no_tx_sid, _ = await _seed_completed_interview_with_report(
        owner_id=admin_id,
        candidate_id=cand_id,
        candidate_email="rmcand@example.com",
        with_transcript=False,
    )
    missing_tx = await client.post(
        "/api/v1/resumes/match-with-session",
        headers={"Authorization": f"Bearer {admin_tok}"},
        files={"resume_file": ("cv.txt", b"FastAPI", "text/plain")},
        data={"session_id": str(no_tx_sid)},
    )
    assert missing_tx.status_code == 409
    assert missing_tx.json()["error"]["code"] == "TRANSCRIPT_NOT_READY"

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        linked = list(
            (await session.scalars(select(Resume).where(Resume.interview_id == interview_id))).all()
        )
        assert len(linked) == 2


async def test_email_send_enforces_release_recipient_policy_and_worker_execution(
    app_client: tuple[AsyncClient, object],
) -> None:
    client, _ = app_client
    admin_id, admin_tok = await _create_user_and_token(
        client, email="emadmin@example.com", role="admin"
    )
    _, int_tok = await _create_user_and_token(
        client, email="eminterviewer@example.com", role="interviewer"
    )
    cand_id, cand_tok = await _create_user_and_token(
        client, email="emcand@example.com", role="candidate"
    )

    _, unreleased_sid, _ = await _seed_completed_interview_with_report(
        owner_id=admin_id,
        candidate_id=cand_id,
        candidate_email="emcand@example.com",
        release_status="pending",
    )

    # 1. Unreleased report -> 409 REPORT_NOT_RELEASED
    unreleased_resp = await client.post(
        "/api/v1/email/send",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"session_id": str(unreleased_sid), "to_email": "emcand@example.com"},
    )
    assert unreleased_resp.status_code == 409
    assert unreleased_resp.json()["error"]["code"] == "REPORT_NOT_RELEASED"

    # Seed released interview for subsequent checks
    _, released_sid, _ = await _seed_completed_interview_with_report(
        owner_id=admin_id,
        candidate_id=cand_id,
        candidate_email="emcand@example.com",
        release_status="released",
    )

    # 2. Candidate cannot queue emails (403); unassigned interviewer cannot (403)
    assert (
        await client.post(
            "/api/v1/email/send",
            headers={"Authorization": f"Bearer {cand_tok}"},
            json={"session_id": str(released_sid), "to_email": "emcand@example.com"},
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/email/send",
            headers={"Authorization": f"Bearer {int_tok}"},
            json={"session_id": str(released_sid), "to_email": "emcand@example.com"},
        )
    ).status_code == 403

    # 3. Third-party recipient blocked even for admin -> 403 RECIPIENT_NOT_AUTHORIZED
    wrong_recipient = await client.post(
        "/api/v1/email/send",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"session_id": str(released_sid), "to_email": "attacker@evil.example.com"},
    )
    assert wrong_recipient.status_code == 403
    assert wrong_recipient.json()["error"]["code"] == "RECIPIENT_NOT_AUTHORIZED"

    # 4. Authorized submission on versioned + legacy routes returns 202 and stages Task+Outbox
    queued_v1 = await client.post(
        "/api/v1/email/send",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "session_id": str(released_sid),
            "to_email": "emcand@example.com",
            "candidate_name": "Alice",
            "idempotency_key": "email-idem-1",
        },
    )
    assert queued_v1.status_code == 202
    v1_body = queued_v1.json()
    assert v1_body["success"] is True
    assert v1_body["status"] == "queued"
    task_id = uuid.UUID(v1_body["task_id"])

    # Idempotent replay returns same task_id
    replay = await client.post(
        "/api/v1/email/send",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "session_id": str(released_sid),
            "to_email": "emcand@example.com",
            "idempotency_key": "email-idem-1",
        },
    )
    assert replay.status_code == 202
    assert replay.json()["task_id"] == str(task_id)

    # Legacy POST /api/email/send parity -> HTTP 202 (using second released interview)
    _, released_sid_leg, _ = await _seed_completed_interview_with_report(
        owner_id=admin_id,
        candidate_id=cand_id,
        candidate_email="emcand@example.com",
        release_status="released",
    )
    queued_leg = await client.post(
        "/api/email/send",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"session_id": str(released_sid_leg), "to_email": "emcand@example.com"},
    )
    assert queued_leg.status_code == 202
    task_id_leg = uuid.UUID(queued_leg.json()["task_id"])

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        outbox_rows = list(
            (
                await session.scalars(
                    select(OutboxEvent).where(OutboxEvent.queue_name == "notifications")
                )
            ).all()
        )
        assert len(outbox_rows) == 2

    # 5. Worker executes cleanly using allowlisted feedback only, and is idempotent on replay
    sync_factory, sync_engine = _sync_factory_for_app_db()
    try:
        sent_messages: list[dict[str, str]] = []

        class _FakeSender:
            def send_email(
                self, *, to_email: str, subject: str, html_body: str, text_body: str
            ) -> EmailSendResult:
                sent_messages.append(
                    {
                        "to_email": to_email,
                        "subject": subject,
                        "html_body": html_body,
                        "text_body": text_body,
                    }
                )
                return EmailSendResult(provider="smtp", message_id="msg-1")

        res1 = execute_send_notification_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="notif-worker-1",
            sender=_FakeSender(),
        )
        assert res1["status"] == "completed"
        assert len(sent_messages) == 1
        assert "Clear PostgreSQL transaction design" in sent_messages[0]["html_body"]
        assert "SECRET_INTERNAL_RUBRIC_NOTE_DO_NOT_EMAIL" not in sent_messages[0]["html_body"]
        assert "PRIVATE_VERBATIM_QUOTE" not in sent_messages[0]["html_body"]

        # Duplicate redelivery skips safely without resending
        res_dup = execute_send_notification_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="notif-worker-2",
            sender=_FakeSender(),
        )
        assert res_dup == {"status": "skipped", "reason": "not_claimable"}
        assert len(sent_messages) == 1

        # 6. Mid-flight release revocation cancels queued task at worker execution time!
        revoke_resp = await client.post(
            f"/api/v1/interviews/{released_sid_leg}/revoke-release",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"reason": "Revoked before worker delivery"},
        )
        assert revoke_resp.status_code == 200

        res_revoked = execute_send_notification_job(
            session_factory=sync_factory,
            task_id=task_id_leg,
            worker_id="notif-worker-1",
            sender=_FakeSender(),
        )
        assert res_revoked == {"status": "cancelled", "reason": "report_not_released"}
        assert len(sent_messages) == 1

        # 7. Worker retries transient failure up to max_attempts and then dead-letters
        dlq_calls: list[dict] = []
        retry_submit = await client.post(
            "/api/v1/email/send",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"session_id": str(released_sid), "to_email": "emcand@example.com"},
        )
        assert retry_submit.status_code == 202
        retry_tid = uuid.UUID(retry_submit.json()["task_id"])

        flaky_sender = MagicMock()
        flaky_sender.send_email.side_effect = TransientNotificationError("SMTP timeout")

        with pytest.raises(TransientNotificationError):
            execute_send_notification_job(
                session_factory=sync_factory,
                task_id=retry_tid,
                worker_id="notif-w1",
                sender=flaky_sender,
                dlq_publisher=dlq_calls.append,
            )
        # Re-queue as Celery retry handler does, then exhaust
        for attempt_idx in (2, 3):
            with sync_factory() as s:
                row = s.get(Task, retry_tid)
                assert row is not None
                row.status = "queued"
                s.commit()
            if attempt_idx < 3:
                with pytest.raises(TransientNotificationError):
                    execute_send_notification_job(
                        session_factory=sync_factory,
                        task_id=retry_tid,
                        worker_id=f"notif-w{attempt_idx}",
                        sender=flaky_sender,
                        dlq_publisher=dlq_calls.append,
                    )
            else:
                final_res = execute_send_notification_job(
                    session_factory=sync_factory,
                    task_id=retry_tid,
                    worker_id=f"notif-w{attempt_idx}",
                    sender=flaky_sender,
                    dlq_publisher=dlq_calls.append,
                )
                assert final_res["status"] == "dead_lettered"
        assert len(dlq_calls) == 1

        # Permanent failure moves immediately to failed + DLQ
        perm_submit = await client.post(
            "/api/v1/email/send",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"session_id": str(released_sid), "to_email": "emcand@example.com"},
        )
        perm_tid = uuid.UUID(perm_submit.json()["task_id"])
        perm_sender = MagicMock()
        perm_sender.send_email.side_effect = PermanentNotificationError("550 User unknown")
        perm_res = execute_send_notification_job(
            session_factory=sync_factory,
            task_id=perm_tid,
            worker_id="notif-perm",
            sender=perm_sender,
            dlq_publisher=dlq_calls.append,
        )
        assert perm_res["status"] == "failed"
        assert len(dlq_calls) == 2
    finally:
        sync_engine.dispose()
