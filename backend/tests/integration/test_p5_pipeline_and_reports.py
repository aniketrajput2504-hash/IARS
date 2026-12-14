import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.core.config import Settings
from app.core.database import db_manager
from app.modules.ai_pipeline.interfaces import (
    AnalysisWorkflowOrchestrator,
    PipelinePorts,
    TransientTaskError,
)
from app.modules.ai_pipeline.media import S3MediaStorageAdapter
from app.modules.ai_pipeline.metrics import DeterministicMetricsService
from app.modules.ai_pipeline.models import Metric, Report, Transcript
from app.modules.ai_pipeline.persistence import SqlAlchemyReportPersistenceAdapter
from app.modules.ai_pipeline.report_builder import generate_report_pdf_bytes
from app.modules.interviews.models import Interview
from app.modules.tasks.definitions import execute_interview_analysis_job
from app.modules.tasks.models import Task
from app.modules.users.models import User
from app.shared.base_model import utcnow
from app.shared.storage.s3_client import S3StorageService
from httpx import AsyncClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker
from tests.conftest import FakeBotoS3Client

VALID_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 256


def _sync_factory(db_path: str):
    engine = create_engine(f"sqlite:///{db_path}")
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


class _StubExtractor:
    def __init__(self) -> None:
        self.calls = 0

    def extract_audio(self, *, media_path: str, work_dir: str) -> str:
        self.calls += 1
        out = Path(work_dir) / "audio_16k_mono.wav"
        out.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 512)
        return str(out)


class _StubTranscriber:
    def __init__(self) -> None:
        self.calls = 0
        self.last_result = None

    def transcribe(self, *, audio_path: str) -> tuple[str, list[dict[str, Any]], float]:
        self.calls += 1
        _ = audio_path
        segments = [
            {"start": 0.0, "end": 4.0, "text": "Um I built distributed queues with Celery."},
            {"start": 5.5, "end": 10.0, "text": "We enforced lease timeouts and idempotency."},
        ]
        text = (
            "Um I built distributed queues with Celery. "
            "We enforced lease timeouts and idempotency."
        )
        return text, segments, 12.0


class _StubScorer:
    def __init__(self, overall_score: int = 87) -> None:
        self.calls = 0
        self._score = overall_score

    def score_interview(
        self,
        *,
        transcript: str,
        job_role: str,
        experience_level: str,
        metrics: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls += 1
        return {
            "scores": {
                "communication_clarity": 9,
                "technical_knowledge": 9,
                "problem_solving": 9,
                "confidence": 8,
                "cultural_fit": 8,
                "leadership_potential": 8,
                "conciseness": 9,
                "relevance_of_answers": 9,
            },
            "overall_score": self._score,
            "recommended_for_role": True,
            "summary": "Clear explanation of async task durability with <unsafe> & script check.",
            "technical_assessment": "Strong idempotent outbox and Celery lease understanding.",
            "communication_feedback": "Structured explanations with controlled pacing.",
            "answer_relevance": f"Strong fit for {experience_level} {job_role}.",
            "strengths": ["Idempotent worker design", "Clear failure handling"],
            "weaknesses": ["Could detail DLQ monitoring thresholds"],
            "improvement_tips": ["Describe concrete alert SLAs for stalled leases"],
            "supporting_evidence": [
                {
                    "claim": "Described worker lease protection",
                    "transcript_quote": "We enforced lease timeouts and idempotency.",
                    "metric_reference": "speech_pace_wpm",
                }
            ],
            "assessment_limitations": ["Short sample clip; human panel review required."],
            "model_name": "gemini-2.5-flash",
            "prompt_version": "v1.0",
            "rubric_version": "rubric-v1.0",
            "latency_ms": 42,
        }


async def _setup_users_and_interview(
    client: AsyncClient,
) -> dict[str, str]:
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "p5admin@example.com",
            "password": "StrongPassword!123",
            "full_name": "Admin",
        },
    )
    admin_id = reg_a.json()["id"]

    reg_i = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "p5interviewer@example.com",
            "password": "StrongPassword!123",
            "full_name": "Int",
        },
    )
    interviewer_id = reg_i.json()["id"]

    reg_other_i = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "p5other@example.com",
            "password": "StrongPassword!123",
            "full_name": "Other",
        },
    )
    other_i_id = reg_other_i.json()["id"]

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        await session.execute(
            update(User).where(User.id == uuid.UUID(admin_id)).values(role="admin")
        )
        await session.execute(
            update(User)
            .where(User.id.in_([uuid.UUID(interviewer_id), uuid.UUID(other_i_id)]))
            .values(role="interviewer")
        )
        await session.commit()

    admin_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "p5admin@example.com", "password": "StrongPassword!123"},
        )
    ).json()["access_token"]
    int_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "p5interviewer@example.com", "password": "StrongPassword!123"},
        )
    ).json()["access_token"]
    other_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "p5other@example.com", "password": "StrongPassword!123"},
        )
    ).json()["access_token"]

    # Candidate registers and uploads interview
    await client.post(
        "/api/v1/auth/register",
        json={"email": "p5cand@example.com", "password": "StrongPassword!123", "full_name": "Cand"},
    )
    cand_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "p5cand@example.com", "password": "StrongPassword!123"},
        )
    ).json()["access_token"]

    up = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("interview.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer", "experience_level": "senior"},
    )
    assert up.status_code == 201
    session_id = up.json()["session_id"]

    assign = await client.post(
        f"/api/v1/interviews/{session_id}/assignments",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"user_id": interviewer_id, "assignment_role": "lead_interviewer"},
    )
    assert assign.status_code == 201

    return {
        "admin_tok": admin_tok,
        "int_tok": int_tok,
        "other_tok": other_tok,
        "cand_tok": cand_tok,
        "session_id": session_id,
    }


async def test_e2e_async_pipeline_reports_pdf_rbac_and_legacy_dashboard(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
    tmp_path: Path,
) -> None:
    client, _ = app_client
    ctx = await _setup_users_and_interview(client)
    sid = ctx["session_id"]

    # Queue analysis via API (202 Accepted)
    submit = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {ctx['int_tok']}"},
        json={"job_role": "Backend Engineer", "experience_level": "senior"},
    )
    assert submit.status_code == 202
    task_id = uuid.UUID(submit.json()["task_id"])

    db_url = db_manager.async_engine.url.database  # type: ignore[union-attr]
    eng, sync_factory = _sync_factory(str(db_url))
    cfg = Settings(
        _env_file=None,
        s3_bucket="iars-test-media",
        worker_temp_dir=str(tmp_path / "wt"),
        celery_task_max_retries=3,
    )
    storage = S3StorageService(settings=cfg, client=fake_s3_client)  # type: ignore[arg-type]

    extractor = _StubExtractor()
    transcriber = _StubTranscriber()
    metrics_calc = DeterministicMetricsService(settings=cfg)
    scorer = _StubScorer(overall_score=87)
    persistence = SqlAlchemyReportPersistenceAdapter(
        session_factory=sync_factory,
        task_id=task_id,
        worker_id="w-p5-1",
        storage=storage,
        settings=cfg,
        transcription_meta_provider=transcriber,
    )
    wf = AnalysisWorkflowOrchestrator(
        ports=PipelinePorts(
            media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg),
            audio_extractor=extractor,
            transcription=transcriber,
            metrics_calculator=metrics_calc,
            scorer=scorer,
            report_persistence=persistence,
        )
    )

    try:
        res = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-p5-1",
            orchestrator=wf,
            dlq_publisher=lambda _p: None,
            settings=cfg,
        )
        assert res["status"] == "completed"
        assert res["overall_score"] == 87

        # Verify persisted DB tables and uploaded S3 PDF export
        with sync_factory() as s:
            task_row = s.get(Task, task_id)
            assert task_row is not None
            assert task_row.status == "completed"
            assert task_row.progress_pct == 100
            interview = s.scalar(select(Interview).where(Interview.session_id == uuid.UUID(sid)))
            assert interview is not None and interview.status == "completed"
            transcript = s.scalar(
                select(Transcript).where(Transcript.interview_id == interview.id)
            )
            metric = s.scalar(select(Metric).where(Metric.interview_id == interview.id))
            reports = list(
                s.scalars(select(Report).where(Report.interview_id == interview.id)).all()
            )
            assert transcript is not None and transcript.word_count == 13
            assert transcript.duration_seconds == 12.0
            assert metric is not None and metric.pause_count == 1
            assert len(reports) == 1
            pdf_key = reports[0].full_payload_json["pdf_s3_key"]
            assert (cfg.s3_bucket, pdf_key) in fake_s3_client.objects
            pdf_bytes = fake_s3_client.objects[(cfg.s3_bucket, pdf_key)][0]
            assert pdf_bytes.startswith(b"%PDF-")

        # Duplicate worker delivery for completed task is idempotent skip
        dup = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-p5-dup",
            orchestrator=wf,
            dlq_publisher=lambda _p: None,
            settings=cfg,
        )
        assert dup["status"] == "skipped"
    finally:
        eng.dispose()

    # Check API transcript & export RBAC: unauthenticated -> 401, candidate/unassigned -> 403
    assert (await client.get(f"/api/v1/interviews/{sid}/transcript")).status_code == 401
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}/transcript",
            headers={"Authorization": f"Bearer {ctx['cand_tok']}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}/transcript",
            headers={"Authorization": f"Bearer {ctx['other_tok']}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{sid}/export?format=pdf",
            headers={"Authorization": f"Bearer {ctx['other_tok']}"},
        )
    ).status_code == 403

    # Assigned interviewer gets transcript, JSON export, and PDF presigned URL
    tr_resp = await client.get(
        f"/api/v1/interviews/{sid}/transcript",
        headers={"Authorization": f"Bearer {ctx['int_tok']}"},
    )
    assert tr_resp.status_code == 200
    assert tr_resp.json()["model_name"] == "whisper-large-v3"
    assert len(tr_resp.json()["segments"]) == 2

    exp_json = await client.get(
        f"/api/v1/interviews/{sid}/export?format=json",
        headers={"Authorization": f"Bearer {ctx['int_tok']}"},
    )
    assert exp_json.status_code == 200
    assert exp_json.json()["overall_score"] == 87
    assert "_checkpoint" not in exp_json.json()

    exp_pdf = await client.get(
        f"/api/v1/interviews/{sid}/export",
        params={"format": "pdf", "reason": "E2E audit verification"},
        headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
    )
    assert exp_pdf.status_code == 200
    assert "download_url" in exp_pdf.json()

    # Candidate sees allowlisted unreleased view; assigned interviewer sees full report
    cand_detail = await client.get(
        f"/api/v1/interviews/{sid}",
        headers={"Authorization": f"Bearer {ctx['cand_tok']}"},
    )
    assert cand_detail.status_code == 200
    assert cand_detail.json()["report_released"] is False
    assert cand_detail.json()["candidate_feedback"] is None
    assert "latest_overall_score" not in cand_detail.json()

    int_detail = await client.get(
        f"/api/v1/interviews/{sid}",
        headers={"Authorization": f"Bearer {ctx['int_tok']}"},
    )
    assert int_detail.status_code == 200
    assert int_detail.json()["latest_overall_score"] == 87

    legacy_dash = await client.get(
        f"/api/dashboard/{sid}",
        headers={"Authorization": f"Bearer {ctx['int_tok']}"},
    )
    assert legacy_dash.status_code == 200
    assert legacy_dash.json()["report"]["overall_score"] == 87

    # Soft delete removes both raw S3 object and PDF export object
    deleted = await client.delete(
        f"/api/v1/interviews/{sid}",
        headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
    )
    assert deleted.status_code == 200
    assert len(fake_s3_client.objects) == 0


async def test_checkpoint_reuse_invalidation_stale_lease_and_s3_pdf_failure(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
    tmp_path: Path,
) -> None:
    client, _ = app_client
    ctx = await _setup_users_and_interview(client)
    sid = ctx["session_id"]

    db_url = db_manager.async_engine.url.database  # type: ignore[union-attr]
    eng, sync_factory = _sync_factory(str(db_url))
    cfg = Settings(
        _env_file=None,
        s3_bucket="iars-test-media",
        worker_temp_dir=str(tmp_path / "wt2"),
        celery_task_max_retries=3,
    )
    storage = S3StorageService(settings=cfg, client=fake_s3_client)  # type: ignore[arg-type]

    # Submit task 1 where scorer fails transiently once -> checkpoints Transcript + Metric
    t1_resp = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
        json={"job_role": "Backend Engineer", "experience_level": "senior"},
    )
    t1_id = uuid.UUID(t1_resp.json()["task_id"])

    class _TransientScorer:
        def score_interview(self, **_kw: Any) -> dict[str, Any]:
            raise TransientTaskError("Gemini 429")

    extractor = _StubExtractor()
    transcriber = _StubTranscriber()
    metrics_calc = DeterministicMetricsService(settings=cfg)

    wf1 = AnalysisWorkflowOrchestrator(
        ports=PipelinePorts(
            media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg),
            audio_extractor=extractor,
            transcription=transcriber,
            metrics_calculator=metrics_calc,
            scorer=_TransientScorer(),
            report_persistence=SqlAlchemyReportPersistenceAdapter(
                session_factory=sync_factory,
                task_id=t1_id,
                worker_id="w-1",
                storage=storage,
                settings=cfg,
                transcription_meta_provider=transcriber,
            ),
        )
    )

    try:
        with pytest.raises(TransientTaskError):
            execute_interview_analysis_job(
                session_factory=sync_factory,
                task_id=t1_id,
                worker_id="w-1",
                orchestrator=wf1,
                dlq_publisher=lambda _p: None,
                settings=cfg,
            )
        assert extractor.calls == 1
        assert transcriber.calls == 1

        # Compatible retry must reuse Transcript + Metric without re-running extractor or Whisper
        wf_retry = AnalysisWorkflowOrchestrator(
            ports=PipelinePorts(
                media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg),
                audio_extractor=extractor,
                transcription=transcriber,
                metrics_calculator=metrics_calc,
                scorer=_StubScorer(overall_score=91),
                report_persistence=SqlAlchemyReportPersistenceAdapter(
                    session_factory=sync_factory,
                    task_id=t1_id,
                    worker_id="w-2",
                    storage=storage,
                    settings=cfg,
                    transcription_meta_provider=transcriber,
                ),
            )
        )
        res_retry = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=t1_id,
            worker_id="w-2",
            orchestrator=wf_retry,
            dlq_publisher=lambda _p: None,
            settings=cfg,
        )
        assert res_retry["status"] == "completed"
        assert extractor.calls == 1
        assert transcriber.calls == 1

        # Incompatible model version (e.g. whisper_model changed) must NOT reuse old Transcript
        t2_resp = await client.post(
            f"/api/v1/interviews/{sid}/analyze",
            headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
            json={"job_role": "Backend Engineer", "experience_level": "senior"},
        )
        t2_id = uuid.UUID(t2_resp.json()["task_id"])
        cfg_new_whisper = Settings(
            _env_file=None,
            s3_bucket="iars-test-media",
            worker_temp_dir=str(tmp_path / "wt2"),
            whisper_model="whisper-large-v3-turbo",
            celery_task_max_retries=3,
        )
        wf_new_model = AnalysisWorkflowOrchestrator(
            ports=PipelinePorts(
                media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg_new_whisper),
                audio_extractor=extractor,
                transcription=transcriber,
                metrics_calculator=metrics_calc,
                scorer=_StubScorer(overall_score=92),
                report_persistence=SqlAlchemyReportPersistenceAdapter(
                    session_factory=sync_factory,
                    task_id=t2_id,
                    worker_id="w-3",
                    storage=storage,
                    settings=cfg_new_whisper,
                    transcription_meta_provider=transcriber,
                ),
            )
        )
        res_new = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=t2_id,
            worker_id="w-3",
            orchestrator=wf_new_model,
            dlq_publisher=lambda _p: None,
            settings=cfg_new_whisper,
        )
        assert res_new["status"] == "completed"
        assert extractor.calls == 2
        assert transcriber.calls == 2

        # Stale worker that lost lease before persist_results must abort cleanly
        t3_resp = await client.post(
            f"/api/v1/interviews/{sid}/analyze",
            headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
            json={"job_role": "Backend Engineer", "experience_level": "senior"},
        )
        t3_id = uuid.UUID(t3_resp.json()["task_id"])

        class _StealLeaseScorer(_StubScorer):
            def score_interview(self, **kw: Any) -> dict[str, Any]:
                with sync_factory() as s:
                    t_row = s.get(Task, t3_id)
                    assert t_row is not None
                    t_row.worker_id = "w-replacement"
                    t_row.lease_expires_at = utcnow() - timedelta(seconds=10)
                    s.commit()
                return super().score_interview(**kw)

        wf_stale = AnalysisWorkflowOrchestrator(
            ports=PipelinePorts(
                media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg),
                audio_extractor=extractor,
                transcription=transcriber,
                metrics_calculator=metrics_calc,
                scorer=_StealLeaseScorer(),
                report_persistence=SqlAlchemyReportPersistenceAdapter(
                    session_factory=sync_factory,
                    task_id=t3_id,
                    worker_id="w-stale",
                    storage=storage,
                    settings=cfg,
                    transcription_meta_provider=transcriber,
                ),
            )
        )
        stale_res = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=t3_id,
            worker_id="w-stale",
            orchestrator=wf_stale,
            dlq_publisher=lambda _p: None,
            settings=cfg,
        )
        assert stale_res == {"status": "skipped", "reason": "stale_worker_lease_lost"}
        with sync_factory() as s:
            t3_row = s.get(Task, t3_id)
            assert t3_row is not None and t3_row.worker_id == "w-replacement"
            assert t3_row.status == "processing"
            # Cancel t3 cleanly so t4 can be submitted on the same interview.
            t3_row.status = "cancelled"
            reports_before_fail = len(list(s.scalars(select(Report)).all()))
            s.commit()

        t4_resp = await client.post(
            f"/api/v1/interviews/{sid}/analyze",
            headers={"Authorization": f"Bearer {ctx['admin_tok']}"},
            json={"job_role": "Backend Engineer", "experience_level": "senior"},
        )
        t4_id = uuid.UUID(t4_resp.json()["task_id"])

        class _FailingPutClient:
            def get_object(self, **kw: Any) -> dict[str, Any]:
                return fake_s3_client.get_object(**kw)

            def put_object(self, **_kw: Any) -> dict[str, Any]:
                from botocore.exceptions import BotoCoreError

                raise BotoCoreError()

        fail_storage = S3StorageService(
            settings=cfg,
            client=_FailingPutClient(),  # type: ignore[arg-type]
        )
        wf_pdf_fail = AnalysisWorkflowOrchestrator(
            ports=PipelinePorts(
                media_storage=S3MediaStorageAdapter(storage=storage, settings=cfg),
                audio_extractor=extractor,
                transcription=transcriber,
                metrics_calculator=metrics_calc,
                scorer=_StubScorer(),
                report_persistence=SqlAlchemyReportPersistenceAdapter(
                    session_factory=sync_factory,
                    task_id=t4_id,
                    worker_id="w-pdf-fail",
                    storage=fail_storage,
                    settings=cfg,
                    transcription_meta_provider=transcriber,
                ),
            )
        )
        with pytest.raises(TransientTaskError, match="PDF export"):
            execute_interview_analysis_job(
                session_factory=sync_factory,
                task_id=t4_id,
                worker_id="w-pdf-fail",
                orchestrator=wf_pdf_fail,
                dlq_publisher=lambda _p: None,
                settings=cfg,
            )
        with sync_factory() as s:
            t4_row = s.get(Task, t4_id)
            assert t4_row is not None and t4_row.status == "retrying"
            assert t4_row.progress_pct != 100
            reports_after_fail = len(list(s.scalars(select(Report)).all()))
            assert reports_after_fail == reports_before_fail
    finally:
        eng.dispose()


def test_pdf_generator_escapes_untrusted_xml_markup() -> None:
    payload = {
        "session_id": str(uuid.uuid4()),
        "overall_score": 75,
        "recommended_for_role": True,
        "interview_metadata": {
            "job_role": "SRE <script>alert(1)</script>",
            "experience_level": "mid",
            "duration_seconds": 60.0,
        },
        "transcript_summary": {"excerpt": "Candidate said <para>broken & <b>bold</b></para>"},
        "summary": {"assessment": "Handles edge tags <img src='x'/> & ampersands."},
        "technical_feedback": {
            "technical_assessment": "Solid",
            "communication_feedback": "Clear",
            "answer_relevance": "Good",
        },
        "scores": {"communication_clarity": 8},
        "audio": {"duration_sec": 60.0, "pause_analysis": {"available": False}},
        "strengths": ["Clear & calm under <bad> markup"],
        "weaknesses": ["Needs more <metrics>"],
        "improvement_tips": ["Add SLO alerts"],
        "assessment_limitations": ["Human review required"],
        "supporting_evidence": [{"claim": "SLO", "transcript_quote": "99.9% <target>"}],
        "model_metadata": {
            "gemini_model": "gemini-2.5-flash",
            "prompt_version": "v1.0",
            "rubric_version": "rubric-v1.0",
        },
        "generated_at": utcnow().isoformat(),
    }
    pdf = generate_report_pdf_bytes(payload)
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 500
