import asyncio
import uuid
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.core.config import Settings
from app.core.database import db_manager
from app.core.exceptions import StorageError
from app.modules.ai_pipeline.interfaces import (
    AnalysisWorkflowOrchestrator,
    PermanentTaskError,
    PipelinePorts,
    TransientTaskError,
)
from app.modules.interviews.models import Interview
from app.modules.tasks.definitions import execute_interview_analysis_job
from app.modules.tasks.maintenance import (
    execute_s3_purge_job,
    reap_stuck_tasks_job,
    recover_outbox_events_job,
)
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.outbox_relay import OutboxRelayService
from app.modules.users.models import User
from app.shared.base_model import utcnow
from app.shared.storage.s3_client import S3StorageService
from httpx import AsyncClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker
from tests.conftest import FakeBotoS3Client

VALID_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 128


def _make_sync_factory_for_sqlite_file(db_path: str):
    engine = create_engine(f"sqlite:///{db_path}")
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


async def _register_and_upload(
    client: AsyncClient,
    *,
    admin_email: str = "p4admin@example.com",
) -> tuple[str, str, str, str]:
    # Register admin
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={"email": admin_email, "password": "StrongPassword!123", "full_name": "Admin"},
    )
    assert reg_a.status_code == 201
    admin_id = reg_a.json()["id"]

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        await session.execute(
            update(User).where(User.id == uuid.UUID(admin_id)).values(role="admin")
        )
        await session.commit()

    login_a = await client.post(
        "/api/v1/auth/login",
        json={"email": admin_email, "password": "StrongPassword!123"},
    )
    admin_tok = login_a.json()["access_token"]

    # Register candidate & upload interview
    reg_c = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"cand_{uuid.uuid4().hex[:6]}@example.com",
            "password": "StrongPassword!123",
            "full_name": "Candidate",
        },
    )
    login_c = await client.post(
        "/api/v1/auth/login",
        json={"email": reg_c.json()["email"], "password": "StrongPassword!123"},
    )
    cand_tok = login_c.json()["access_token"]

    up = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("interview.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer", "experience_level": "senior"},
    )
    assert up.status_code == 201
    session_id = up.json()["session_id"]
    return admin_id, admin_tok, cand_tok, session_id


def _fake_orchestrator(*, fail_mode: str | None = None) -> AnalysisWorkflowOrchestrator:
    class _FakeStorage:
        def download_media(self, *, s3_bucket: str, s3_key: str, dest_path: str) -> str:
            return dest_path

    class _FakeExtractor:
        def extract_audio(self, *, media_path: str, work_dir: str) -> str:
            return f"{work_dir}/audio.wav"

    class _FakeTranscriber:
        def transcribe(self, *, audio_path: str) -> tuple[str, list[dict[str, Any]], float]:
            if fail_mode == "transient":
                raise TransientTaskError("Groq 429 rate limit")
            if fail_mode == "permanent":
                raise PermanentTaskError("Corrupted media stream")
            return "Transcript text", [{"start": 0.0, "end": 5.0, "text": "Hi"}], 5.0

    class _FakeMetrics:
        def compute_metrics(self, **_kwargs: Any) -> dict[str, Any]:
            return {"speech_pace_wpm": 135.0}

    class _FakeScorer:
        def score_interview(self, **_kwargs: Any) -> dict[str, Any]:
            return {"overall_score": 88}

    class _FakePersist:
        def persist_results(self, **_kwargs: Any) -> uuid.UUID:
            return uuid.uuid4()

    return AnalysisWorkflowOrchestrator(
        ports=PipelinePorts(
            media_storage=_FakeStorage(),
            audio_extractor=_FakeExtractor(),
            transcription=_FakeTranscriber(),
            metrics_calculator=_FakeMetrics(),
            scorer=_FakeScorer(),
            report_persistence=_FakePersist(),
        )
    )


async def test_analyze_submission_202_atomic_outbox_and_legacy_parity(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    _, admin_tok, cand_tok, sid = await _register_and_upload(client)

    # Candidate cannot trigger analysis (403); unauthenticated -> 401
    assert (await client.post(f"/api/v1/interviews/{sid}/analyze")).status_code == 401
    assert (
        await client.post(
            f"/api/v1/interviews/{sid}/analyze",
            headers={"Authorization": f"Bearer {cand_tok}"},
        )
    ).status_code == 403

    # Admin submits analysis -> 202 Accepted + atomic Task & OutboxEvent
    resp = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"job_role": "Staff Engineer", "idempotency_key": "idem-key-1"},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["session_id"] == sid
    assert body["status"] == "queued"
    assert body["progress"] == 0
    task_id = body["task_id"]

    # Same idempotency_key returns same task idempotently
    idem_replay = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"job_role": "Staff Engineer", "idempotency_key": "idem-key-1"},
    )
    assert idem_replay.status_code == 202
    assert idem_replay.json()["task_id"] == task_id

    # Different / absent idempotency_key on active task -> 409 ANALYSIS_ALREADY_IN_PROGRESS
    dup = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"job_role": "Staff Engineer"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "ANALYSIS_ALREADY_IN_PROGRESS"

    # Legacy POST /api/analyze/ uses exact same TaskService & returns 409 for active task
    legacy_dup = await client.post(
        "/api/analyze/",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"session_id": sid, "job_role": "Staff Engineer", "experience_level": "senior"},
    )
    assert legacy_dup.status_code == 409

    # Poll GET /api/v1/tasks/{task_id}
    poll = await client.get(
        f"/api/v1/tasks/{task_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert poll.status_code == 200
    assert poll.json()["status"] == "queued"
    assert poll.json()["progress"] == 0

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        events = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == uuid.UUID(task_id))
            )
        ).all()
        assert len(events) == 1
        assert events[0].status == "pending"
        assert events[0].queue_name == "ai"


async def test_transaction_rollback_and_concurrent_submissions(
    app_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = app_client
    _, admin_tok, _, sid1 = await _register_and_upload(client, admin_email="p4roll@example.com")

    # 1. Rollback when outbox insert fails
    from app.modules.tasks.repository import TaskRepository

    orig_add_outbox = TaskRepository.add_outbox_event

    def _boom_outbox(self, event):
        raise RuntimeError("Outbox write failed")

    monkeypatch.setattr(TaskRepository, "add_outbox_event", _boom_outbox)
    with pytest.raises(RuntimeError, match="Outbox write failed"):
        await client.post(
            f"/api/v1/interviews/{sid1}/analyze",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    monkeypatch.setattr(TaskRepository, "add_outbox_event", orig_add_outbox)

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        assert (await session.scalars(select(Task))).all() == []
        interview = await session.scalar(
            select(Interview).where(Interview.session_id == uuid.UUID(sid1))
        )
        assert interview is not None
        assert interview.status == "uploaded"

    # 2. Concurrent submissions race -> one 202, one 409
    r1, r2 = await asyncio.gather(
        client.post(
            f"/api/v1/interviews/{sid1}/analyze",
            headers={"Authorization": f"Bearer {admin_tok}"},
        ),
        client.post(
            f"/api/v1/interviews/{sid1}/analyze",
            headers={"Authorization": f"Bearer {admin_tok}"},
        ),
    )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [202, 409]


async def test_outbox_relay_failure_recovery_and_concurrent_claims(
    app_client: tuple[AsyncClient, AsyncMock],
    tmp_path,
) -> None:
    client, _ = app_client
    _, admin_tok, _, sid = await _register_and_upload(client, admin_email="p4relay@example.com")

    resp = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert resp.status_code == 202
    task_id = uuid.UUID(resp.json()["task_id"])

    db_file = (tmp_path / "test_app.db").as_posix()
    engine, sync_factory = _make_sync_factory_for_sqlite_file(db_file)
    try:
        published: list[tuple[str, str, str]] = []

        def _failing_pub(event_type: str, payload: dict[str, Any], queue: str, cid: str) -> None:
            raise ConnectionError("redis://:secretpass@localhost:6379/0 unreachable")

        relay1 = OutboxRelayService(sync_factory, publisher=_failing_pub, relay_id="relay-1")
        fail_stats = relay1.relay_once()
        assert fail_stats["retried"] == 1
        assert fail_stats["dispatched"] == 0

        # Verify sanitized error & backoff set; simulate backoff elapsed & abandoned claim
        with sync_factory() as session:
            ev = session.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == task_id))
            assert ev is not None
            assert ev.retry_count == 1
            assert ev.last_error is not None and "secretpass" not in ev.last_error
            ev.status = "claimed"
            ev.claimed_by = "crashed-relay"
            ev.claim_expires_at = utcnow() - timedelta(seconds=10)
            session.commit()

        def _ok_pub(event_type: str, payload: dict[str, Any], queue: str, cid: str) -> None:
            published.append((event_type, queue, cid))

        relay2 = OutboxRelayService(sync_factory, publisher=_ok_pub, relay_id="relay-2")
        rec_stats = recover_outbox_events_job(
            session_factory=sync_factory, publisher=_ok_pub
        )
        assert rec_stats["recovered_claims"] == 1
        assert rec_stats["dispatched"] == 1
        assert len(published) == 1

        # Reset to pending to verify relay2 publishes once and concurrent relay3 sees 0
        published.clear()
        with sync_factory() as session:
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == task_id)
                .values(status="pending", available_at=utcnow() - timedelta(seconds=1))
            )
            session.commit()

        s2 = relay2.relay_once()
        relay3 = OutboxRelayService(sync_factory, publisher=_ok_pub, relay_id="relay-3")
        s3 = relay3.relay_once()
        assert s2["dispatched"] == 1
        assert s3["claimed"] == 0
        assert len(published) == 1
    finally:
        engine.dispose()


async def test_worker_execution_duplicate_delivery_retry_exhaustion_and_manual_retry(
    app_client: tuple[AsyncClient, AsyncMock],
    tmp_path,
) -> None:
    client, _ = app_client
    _, admin_tok, cand_tok, sid = await _register_and_upload(
        client, admin_email="p4worker@example.com"
    )
    resp = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    task_id = uuid.UUID(resp.json()["task_id"])

    db_file = (tmp_path / "test_app.db").as_posix()
    engine, sync_factory = _make_sync_factory_for_sqlite_file(db_file)
    try:
        dlq_events: list[dict[str, Any]] = []

        # 1. Transient failure x3 -> retries then dead_lettered + DLQ
        transient_orch = _fake_orchestrator(fail_mode="transient")
        for attempt_idx in range(2):
            with pytest.raises(TransientTaskError):
                execute_interview_analysis_job(
                    session_factory=sync_factory,
                    task_id=task_id,
                    worker_id=f"w-{attempt_idx}",
                    orchestrator=transient_orch,
                    dlq_publisher=dlq_events.append,
                )
            with sync_factory() as session:
                t = session.get(Task, task_id)
                assert t is not None and t.status == "retrying"

        final_res = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-final",
            orchestrator=transient_orch,
            dlq_publisher=dlq_events.append,
        )
        assert final_res["status"] == "dead_lettered"
        assert len(dlq_events) == 1

        # 2. Unauthorized user cannot view or retry task
        assert (
            await client.get(
                f"/api/v1/tasks/{task_id}",
                headers={"Authorization": f"Bearer {cand_tok}"},
            )
        ).status_code == 200  # candidate owns their own interview!

        # Register another unrelated candidate -> 403 on GET & POST retry
        await client.post(
            "/api/v1/auth/register",
            json={
                "email": "stranger@example.com",
                "password": "StrongPassword!123",
                "full_name": "Stranger",
            },
        )
        stranger_tok = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "stranger@example.com", "password": "StrongPassword!123"},
            )
        ).json()["access_token"]
        assert (
            await client.get(
                f"/api/v1/tasks/{task_id}",
                headers={"Authorization": f"Bearer {stranger_tok}"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/tasks/{task_id}/retry",
                headers={"Authorization": f"Bearer {cand_tok}"},
            )
        ).status_code == 403

        # 3. Admin manually retries dead_lettered task -> 202
        retry_resp = await client.post(
            f"/api/v1/tasks/{task_id}/retry",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert retry_resp.status_code == 202
        assert retry_resp.json()["status"] == "queued"

        # Invalid state transition: retrying a queued task -> 400 INVALID_STATE_TRANSITION
        bad_retry = await client.post(
            f"/api/v1/tasks/{task_id}/retry",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert bad_retry.status_code == 400
        assert bad_retry.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

        # 4. Execute cleanly with success orchestrator & test duplicate message delivery
        ok_orch = _fake_orchestrator(fail_mode=None)
        res_ok = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-ok",
            orchestrator=ok_orch,
            dlq_publisher=dlq_events.append,
        )
        assert res_ok["status"] == "completed"
        assert res_ok["overall_score"] == 88

        dup_delivery = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-dup",
            orchestrator=ok_orch,
            dlq_publisher=dlq_events.append,
        )
        assert dup_delivery["status"] == "skipped"

        poll_done = await client.get(
            f"/api/v1/tasks/{task_id}",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert poll_done.status_code == 200
        assert poll_done.json()["status"] == "completed"
        assert poll_done.json()["progress"] == 100
    finally:
        engine.dispose()


async def test_stuck_task_reaper_crash_recovery_s3_purge_and_delete_during_processing(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
    test_settings: Settings,
    tmp_path,
) -> None:
    client, _ = app_client
    _, admin_tok, _, sid = await _register_and_upload(client, admin_email="p4reap@example.com")
    resp = await client.post(
        f"/api/v1/interviews/{sid}/analyze",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    task_id = uuid.UUID(resp.json()["task_id"])

    db_file = (tmp_path / "test_app.db").as_posix()
    engine, sync_factory = _make_sync_factory_for_sqlite_file(db_file)
    try:
        # 1. Simulate crashed worker leaving task stuck in `processing` with expired lease
        with sync_factory() as session:
            t = session.get(Task, task_id)
            assert t is not None
            t.status = "processing"
            t.worker_id = "crashed-worker"
            t.lease_expires_at = utcnow() - timedelta(minutes=10)
            session.commit()

        reap1 = reap_stuck_tasks_job(session_factory=sync_factory)
        reap2 = reap_stuck_tasks_job(session_factory=sync_factory)
        assert reap1 == {"requeued": 1, "dead_lettered": 0}
        assert reap2 == {"requeued": 0, "dead_lettered": 0}

        # 2. Simulate interview deleted mid-processing -> late result must not restore
        with sync_factory() as session:
            interview = session.scalar(
                select(Interview).where(Interview.session_id == uuid.UUID(sid))
            )
            assert interview is not None
            s3_key = interview.s3_key
            derived_key = s3_key.rsplit("/raw/", 1)[0] + "/derived/audio.wav"
            fake_s3_client.put_object(test_settings.s3_bucket, derived_key, b"wavdata", "audio/wav")

        class _DeleteMidFlightOrchestrator:
            def run(self, payload, *, on_progress=None):
                with sync_factory() as s:
                    s.execute(
                        update(Interview)
                        .where(Interview.id == payload.interview_id)
                        .values(status="deleted", deleted_at=utcnow())
                    )
                    s.commit()
                return _fake_orchestrator().run(payload, on_progress=on_progress)

        mid_res = execute_interview_analysis_job(
            session_factory=sync_factory,
            task_id=task_id,
            worker_id="w-mid",
            orchestrator=_DeleteMidFlightOrchestrator(),  # type: ignore[arg-type]
        )
        assert mid_res["status"] == "skipped"
        assert mid_res["reason"] == "deleted_during_processing"

        # 3. Reset deleted_at so DELETE endpoint creates s3_purge task & test idempotency
        with sync_factory() as session:
            session.execute(
                update(Interview)
                .where(Interview.session_id == uuid.UUID(sid))
                .values(status="uploaded", deleted_at=None)
            )
            session.commit()

        del_resp = await client.delete(
            f"/api/v1/interviews/{sid}",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert del_resp.status_code == 200

        with sync_factory() as session:
            purge_task = session.scalar(
                select(Task).where(Task.task_type == "s3_purge")
            )
            assert purge_task is not None
            purge_task_id = purge_task.id

        storage = S3StorageService(settings=test_settings, client=fake_s3_client)
        # Simulate transient S3 delete failure -> StorageError raised & attempt_count incremented
        fake_s3_client.fail_delete = True
        with pytest.raises(StorageError):
            execute_s3_purge_job(
                session_factory=sync_factory,
                task_id=purge_task_id,
                worker_id="w-maint",
                storage=storage,
                settings=test_settings,
            )

        # Reset status to queued & allow S3 delete -> completes idempotently
        fake_s3_client.fail_delete = False
        with sync_factory() as session:
            session.execute(
                update(Task).where(Task.id == purge_task_id).values(status="queued")
            )
            session.commit()

        purge_ok = execute_s3_purge_job(
            session_factory=sync_factory,
            task_id=purge_task_id,
            worker_id="w-maint",
            storage=storage,
            settings=test_settings,
        )
        assert purge_ok["status"] == "completed"
        # Calling again is idempotent (skipped)
        purge_dup = execute_s3_purge_job(
            session_factory=sync_factory,
            task_id=purge_task_id,
            worker_id="w-maint",
            storage=storage,
            settings=test_settings,
        )
        assert purge_dup["status"] == "skipped"
    finally:
        engine.dispose()


async def test_legacy_analyze_endpoint_queues_async_task(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    _, admin_tok, _, sid = await _register_and_upload(client, admin_email="p4leg@example.com")

    resp = await client.post(
        "/api/analyze/",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"session_id": sid, "job_role": "ML Engineer", "experience_level": "lead"},
    )
    assert resp.status_code == 202
    data = resp.json()
    assert data["session_id"] == sid
    assert data["status"] == "queued"
    assert data["progress"] == 0
