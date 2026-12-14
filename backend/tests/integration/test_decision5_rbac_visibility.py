import json
import uuid
from unittest.mock import AsyncMock

from app.core.database import db_manager
from app.modules.ai_pipeline.models import Metric, Report, Transcript
from app.modules.audit.models import AuditLog
from app.modules.interviews.models import Interview, InterviewAssignment
from app.modules.users.models import User
from httpx import AsyncClient
from sqlalchemy import select, update

VALID_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 128


async def _create_user(
    client: AsyncClient, *, email: str, role: str, full_name: str
) -> tuple[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword!123", "full_name": full_name},
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    if role != "candidate":
        assert db_manager.async_session_factory is not None
        async with db_manager.async_session_factory() as session:
            await session.execute(
                update(User).where(User.id == uuid.UUID(user_id)).values(role=role)
            )
            await session.commit()

    tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "StrongPassword!123"},
        )
    ).json()["access_token"]
    return user_id, tok


async def _seed_interview_report_and_transcript(
    *,
    session_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    assert db_manager.async_session_factory is not None
    secret_transcript = (
        "SECRET_RAW_TRANSCRIPT_Phrase_XYZ should never appear in audit or candidate API."
    )
    async with db_manager.async_session_factory() as session:
        interview = await session.scalar(
            select(Interview).where(Interview.session_id == session_id)
        )
        assert interview is not None

        transcript = Transcript(
            interview_id=interview.id,
            full_text=secret_transcript,
            segments_json=[{"start": 0.0, "end": 4.0, "text": secret_transcript}],
            language="en",
            provider="groq",
            model_name="whisper-large-v3",
            word_count=10,
            duration_seconds=12.0,
        )
        metric = Metric(
            interview_id=interview.id,
            speech_pace_wpm=130.0,
            filler_rate_pct=2.0,
            total_filler_words=1,
            pause_count=1,
            total_pause_seconds=1.2,
            vocabulary_ttr=0.85,
            primary_emotion="disabled",
            confidence_signal="not_evaluated",
            audio_metrics_json={
                "speech_pace_wpm": 130.0,
                "speaking_pace_wpm": 140.0,
                "filler_rate_pct": 2.0,
                "total_filler_words": 1,
                "total_recording_duration_seconds": 12.0,
                "speaking_duration_seconds": 10.5,
                "pause_analysis": {
                    "available": True,
                    "pause_count": 1,
                    "avg_pause_duration_seconds": 1.2,
                },
                "vocabulary_ttr": 0.85,
            },
        )
        report_payload = {
            "session_id": str(interview.session_id),
            "interview_id": str(interview.id),
            "version": 1,
            "generated_at": "2026-12-13T00:00:00+00:00",
            "overall_score": 84,
            "recommended_for_role": True,
            "transcript_summary": {"excerpt": secret_transcript, "word_count": 10},
            "scores": {"communication_clarity": 9, "technical_knowledge": 8},
            "technical_feedback": {
                "technical_assessment": "INTERNAL_RUBRIC_NOTE_DO_NOT_EXPOSE_TO_CANDIDATE"
            },
            "supporting_evidence": [{"claim": "Good", "transcript_quote": secret_transcript}],
            "assessment_limitations": ["Short recording sample"],
            "advisory_notice": "Advisory only.",
            "audio_metrics": {
                "speech_pace_wpm": 130.0,
                "speaking_pace_wpm": 140.0,
                "filler_rate_pct": 2.0,
                "total_filler_words": 1,
                "total_recording_duration_seconds": 12.0,
                "speaking_duration_seconds": 10.5,
                "pause_analysis": {
                    "available": True,
                    "pause_count": 1,
                    "avg_pause_duration_seconds": 1.2,
                },
                "vocabulary_ttr": 0.85,
            },
            "model_metadata": {
                "gemini_model": "gemini-2.5-flash",
                "prompt_version": "v1.0",
                "latency_ms": 115,
            },
        }
        report = Report(
            interview_id=interview.id,
            version=1,
            overall_score=84,
            recommended_for_role=True,
            model_name="gemini-2.5-flash",
            prompt_version="v1.0",
            summary_text="Internal summary",
            dimension_scores_json={"communication_clarity": 9, "technical_knowledge": 8},
            strengths_json=["Structured architecture explanation"],
            weaknesses_json=["Add concrete failure metrics"],
            improvement_tips_json=["Quantify tail latency targets"],
            full_payload_json=report_payload,
        )
        interview.status = "completed"
        session.add_all([transcript, metric, report])
        await session.commit()
        return interview.id, transcript.id, report.id


async def test_interviewer_auto_assignment_consent_and_self_assign_restriction(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    cand_id, cand_tok = await _create_user(
        client, email="d5cand@example.com", role="candidate", full_name="Cand"
    )
    _, cand2_tok = await _create_user(
        client, email="d5cand2@example.com", role="candidate", full_name="Other Cand"
    )
    int1_id, int1_tok = await _create_user(
        client, email="d5int1@example.com", role="interviewer", full_name="Int One"
    )
    _, int2_tok = await _create_user(
        client, email="d5int2@example.com", role="interviewer", full_name="Int Two"
    )

    # Interviewer upload without candidate identity or consent is rejected (400)
    no_ident = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {int1_tok}"},
        files={"file": ("panel.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer"},
    )
    assert no_ident.status_code == 400

    no_consent = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {int1_tok}"},
        files={"file": ("panel.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={
            "job_role": "Backend Engineer",
            "candidate_name": "Cand",
            "candidate_email": "d5cand@example.com",
            "candidate_consent": "false",
        },
    )
    assert no_consent.status_code == 400

    # Valid interviewer upload creates interview, links candidate, auto-assigns uploader & audits
    ok_up = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {int1_tok}"},
        files={"file": ("panel.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={
            "job_role": "Backend Engineer",
            "candidate_name": "Cand",
            "candidate_email": "d5cand@example.com",
            "candidate_consent": "true",
        },
    )
    assert ok_up.status_code == 201
    sid = uuid.UUID(ok_up.json()["session_id"])
    interview_id = uuid.UUID(ok_up.json()["interview_id"])

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        iv = await session.get(Interview, interview_id)
        assert iv is not None
        assert iv.candidate_id == uuid.UUID(cand_id)
        assign = await session.scalar(
            select(InterviewAssignment).where(
                InterviewAssignment.interview_id == interview_id,
                InterviewAssignment.user_id == uuid.UUID(int1_id),
            )
        )
        assert assign is not None and assign.assignment_role == "lead_interviewer"

    # Uploading interviewer immediately has access via auto-assignment; unassigned & cand2 blocked
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}",
            headers={"Authorization": f"Bearer {int1_tok}"},
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}",
            headers={"Authorization": f"Bearer {int2_tok}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}",
            headers={"Authorization": f"Bearer {cand2_tok}"},
        )
    ).status_code == 403
    # Candidate owner can access their own interview metadata
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}",
            headers={"Authorization": f"Bearer {cand_tok}"},
        )
    ).status_code == 200

    # Interviewer 2 cannot self-assign to existing interview
    self_assign = await client.post(
        f"/api/v1/interviews/{sid}/assignments",
        headers={"Authorization": f"Bearer {int2_tok}"},
        json={"user_id": int1_id, "assignment_role": "panelist"},
    )
    assert self_assign.status_code == 403


async def test_candidate_allowlisted_report_visibility_and_admin_transcript_auditing(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    admin_id, admin_tok = await _create_user(
        client, email="d5admin@example.com", role="admin", full_name="Admin"
    )
    _, cand_tok = await _create_user(
        client, email="d5candv@example.com", role="candidate", full_name="Cand V"
    )
    _, cand_other_tok = await _create_user(
        client, email="d5candother@example.com", role="candidate", full_name="Other"
    )
    int_id, int_tok = await _create_user(
        client, email="d5intv@example.com", role="interviewer", full_name="Assigned Int"
    )
    _, int_unassigned_tok = await _create_user(
        client, email="d5intno@example.com", role="interviewer", full_name="Unassigned Int"
    )

    # 1) Unreleased interview uploaded by candidate
    up_unrel = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("unrel.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer"},
    )
    sid_unrel = uuid.UUID(up_unrel.json()["session_id"])
    await _seed_interview_report_and_transcript(session_id=sid_unrel)

    # Assign interviewer
    assert (
        await client.post(
            f"/api/v1/interviews/{sid_unrel}/assignments",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"user_id": int_id, "assignment_role": "lead_interviewer"},
        )
    ).status_code == 201

    # Candidate sees metadata/status ONLY when unreleased (both versioned & legacy dashboard)
    for path in [f"/api/v1/interviews/{sid_unrel}", f"/api/dashboard/{sid_unrel}"]:
        r = await client.get(path, headers={"Authorization": f"Bearer {cand_tok}"})
        assert r.status_code == 200
        dumped = json.dumps(r.json())
        assert "SECRET_RAW_TRANSCRIPT" not in dumped
        assert "INTERNAL_RUBRIC_NOTE" not in dumped
        assert "gemini-2.5-flash" not in dumped
        if path.startswith("/api/v1"):
            assert r.json()["report_released"] is False
            assert r.json()["candidate_feedback"] is None
            assert "s3_key" not in r.json()
        else:
            assert r.json()["report"]["report_released"] is False
            assert r.json()["report"]["candidate_feedback"] is None

    # Another candidate is rejected
    assert (
        await client.get(
            f"/api/v1/interviews/{sid_unrel}",
            headers={"Authorization": f"Bearer {cand_other_tok}"},
        )
    ).status_code == 403

    # 2) Report release workflow: candidate/unassigned denied; assigned interviewer releases;
    #    duplicate release is idempotent; revocation removes access; regeneration resets approval
    up_rel = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("rel.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer"},
    )
    sid_rel = uuid.UUID(up_rel.json()["session_id"])
    iv_rel_id, _, _ = await _seed_interview_report_and_transcript(session_id=sid_rel)

    assert (
        await client.post(
            f"/api/v1/interviews/{sid_rel}/assignments",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"user_id": int_id, "assignment_role": "lead_interviewer"},
        )
    ).status_code == 201

    # Candidate and unassigned interviewer cannot release report
    assert (
        await client.post(
            f"/api/v1/interviews/{sid_rel}/release",
            headers={"Authorization": f"Bearer {cand_tok}"},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/interviews/{sid_rel}/release",
            headers={"Authorization": f"Bearer {int_unassigned_tok}"},
        )
    ).status_code == 403

    # Assigned interviewer releases feedback -> 200; duplicate release is idempotent
    rel_ok = await client.post(
        f"/api/v1/interviews/{sid_rel}/release",
        headers={"Authorization": f"Bearer {int_tok}"},
        json={"reason": "Panel sign-off", "include_scores": True},
    )
    assert rel_ok.status_code == 200
    assert rel_ok.json()["release_status"] == "released"
    assert rel_ok.json()["idempotent"] is False

    rel_dup = await client.post(
        f"/api/v1/interviews/{sid_rel}/release",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"reason": "Duplicate click"},
    )
    assert rel_dup.status_code == 200
    assert rel_dup.json()["release_status"] == "released"
    assert rel_dup.json()["idempotent"] is True

    # Candidate now sees ONLY allowlisted released fields on both versioned & legacy endpoints
    for path in [f"/api/v1/interviews/{sid_rel}", f"/api/dashboard/{sid_rel}"]:
        r = await client.get(path, headers={"Authorization": f"Bearer {cand_tok}"})
        assert r.status_code == 200
        body = r.json()
        dumped = json.dumps(body)
        assert "SECRET_RAW_TRANSCRIPT" not in dumped
        assert "INTERNAL_RUBRIC_NOTE" not in dumped
        assert "gemini-2.5-flash" not in dumped
        assert "prompt_version" not in dumped
        assert "s3_key" not in dumped
        fb = (
            body["candidate_feedback"]
            if path.startswith("/api/v1")
            else body["report"]["candidate_feedback"]
        )
        assert fb["overall_score"] == 84
        assert fb["strengths"] == ["Structured architecture explanation"]
        assert fb["recommendations"] == ["Quantify tail latency targets"]
        assert fb["communication_metrics"]["speech_pace_wpm"] == 130.0

    # Revoking release immediately removes candidate access on both endpoints
    rev_ok = await client.post(
        f"/api/v1/interviews/{sid_rel}/revoke-release",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"reason": "Score recalibration needed"},
    )
    assert rev_ok.status_code == 200
    assert rev_ok.json()["release_status"] == "revoked"
    assert "cannot be recalled" in (rev_ok.json()["note"] or "")

    for path in [f"/api/v1/interviews/{sid_rel}", f"/api/dashboard/{sid_rel}"]:
        r = await client.get(path, headers={"Authorization": f"Bearer {cand_tok}"})
        assert r.status_code == 200
        if path.startswith("/api/v1"):
            assert r.json()["report_released"] is False
            assert r.json()["candidate_feedback"] is None
        else:
            assert r.json()["report"]["report_released"] is False
            assert r.json()["report"]["candidate_feedback"] is None

    # Re-release v1, then regenerate v2 -> fresh release approval required (pending by default)
    assert (
        await client.post(
            f"/api/v1/interviews/{sid_rel}/release",
            headers={"Authorization": f"Bearer {int_tok}"},
        )
    ).status_code == 200

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        session.add(
            Report(
                interview_id=iv_rel_id,
                version=2,
                overall_score=90,
                recommended_for_role=True,
                model_name="gemini-2.5-flash",
                prompt_version="v1.0",
                summary_text="Regenerated v2",
                dimension_scores_json={"communication_clarity": 9},
                strengths_json=["Strong v2"],
                weaknesses_json=["Minor"],
                improvement_tips_json=["Practice"],
                full_payload_json={"overall_score": 90},
            )
        )
        await session.commit()

    cand_after_regen = await client.get(
        f"/api/v1/interviews/{sid_rel}",
        headers={"Authorization": f"Bearer {cand_tok}"},
    )
    assert cand_after_regen.status_code == 200
    assert cand_after_regen.json()["report_released"] is False
    assert cand_after_regen.json()["candidate_feedback"] is None

    # 3) Admin transcript/export requires explicit reason; unassigned interviewer blocked
    assert (
        await client.get(
            f"/api/v1/interviews/{sid_unrel}/transcript",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{sid_unrel}/export?format=json",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{sid_unrel}/transcript",
            headers={"Authorization": f"Bearer {int_unassigned_tok}"},
        )
    ).status_code == 403

    admin_tr = await client.get(
        f"/api/v1/interviews/{sid_unrel}/transcript",
        params={"reason": "Compliance QA ticket #402"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert admin_tr.status_code == 200

    int_tr = await client.get(
        f"/api/v1/interviews/{sid_unrel}/transcript",
        headers={"Authorization": f"Bearer {int_tok}"},
    )
    assert int_tr.status_code == 200

    admin_exp = await client.get(
        f"/api/v1/interviews/{sid_unrel}/export",
        params={"format": "json", "reason": "Calibration export review"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert admin_exp.status_code == 200

    # Verify audit logs for admin & interviewer transcript reads without transcript content
    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        logs = list(
            (
                await session.scalars(
                    select(AuditLog).where(AuditLog.action == "interview.transcript.viewed")
                )
            ).all()
        )
        assert len(logs) >= 3  # 1 denied admin + 1 granted admin + 1 granted interviewer
        for log in logs:
            assert log.request_id is not None
            assert log.created_at is not None
            assert "SECRET_RAW_TRANSCRIPT" not in json.dumps(log.details_json)

        granted_admin = [
            entry
            for entry in logs
            if entry.actor_id == uuid.UUID(admin_id) and entry.status == "success"
        ]
        assert len(granted_admin) == 1
        assert granted_admin[0].resource_type == "transcript"
        assert granted_admin[0].details_json["session_id"] == str(sid_unrel)
        assert granted_admin[0].details_json["outcome"] == "granted"
        assert granted_admin[0].details_json["access_reason"] == "Compliance QA ticket #402"

        rel_logs = list(
            (
                await session.scalars(
                    select(AuditLog).where(
                        AuditLog.action.in_(
                            ("interview.report.released", "interview.report.release_revoked")
                        )
                    )
                )
            ).all()
        )
        actions = {entry.action for entry in rel_logs}
        assert "interview.report.released" in actions
        assert "interview.report.release_revoked" in actions
