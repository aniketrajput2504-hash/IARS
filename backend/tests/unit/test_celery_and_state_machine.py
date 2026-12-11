import os
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.core.exceptions import BadRequestError
from app.modules.ai_pipeline.interfaces import (
    AnalysisPipelineInput,
    AnalysisWorkflowOrchestrator,
    PipelineNotImplementedError,
    PipelinePorts,
)
from app.modules.tasks.celery_app import (
    QUEUE_AI,
    QUEUE_DLQ,
    QUEUE_MAINTENANCE,
    QUEUE_MEDIA,
    QUEUE_NOTIFICATIONS,
    TASK_ANALYZE_INTERVIEW,
    TASK_DLQ_RECORD,
    TASK_MEDIA_EXTRACT,
    TASK_S3_PURGE,
    TASK_SEND_NOTIFICATION,
    celery_app,
    compute_retry_countdown,
)
from app.modules.tasks.maintenance import cleanup_worker_temp_files_job
from app.modules.tasks.state_machine import validate_task_transition


def test_celery_queues_routing_and_reliability_settings() -> None:
    queue_names = {q.name for q in celery_app.conf.task_queues}
    assert queue_names == {
        QUEUE_MEDIA,
        QUEUE_AI,
        QUEUE_NOTIFICATIONS,
        QUEUE_MAINTENANCE,
        QUEUE_DLQ,
    }
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1

    routes = celery_app.conf.task_routes
    assert routes[TASK_MEDIA_EXTRACT]["queue"] == QUEUE_MEDIA
    assert routes[TASK_ANALYZE_INTERVIEW]["queue"] == QUEUE_AI
    assert routes[TASK_SEND_NOTIFICATION]["queue"] == QUEUE_NOTIFICATIONS
    assert routes[TASK_S3_PURGE]["queue"] == QUEUE_MAINTENANCE
    assert routes[TASK_DLQ_RECORD]["queue"] == QUEUE_DLQ

    assert "reap-stuck-tasks" in celery_app.conf.beat_schedule
    assert "recover-abandoned-outbox-claims" in celery_app.conf.beat_schedule


def test_exponential_retry_backoff_with_jitter_bounded() -> None:
    for attempt in range(0, 10):
        delay = compute_retry_countdown(attempt, base_delay=5, max_delay=300)
        assert 5.0 <= delay <= 300.0


def test_task_state_machine_transitions() -> None:
    validate_task_transition("queued", "processing")
    validate_task_transition("processing", "completed")
    validate_task_transition("processing", "retrying")
    validate_task_transition("retrying", "queued")
    validate_task_transition("failed", "queued")
    validate_task_transition("dead_lettered", "queued")

    for cur, nxt in [
        ("completed", "queued"),
        ("cancelled", "processing"),
        ("queued", "completed"),
        ("queued", "failed"),
    ]:
        with pytest.raises(BadRequestError) as exc:
            validate_task_transition(cur, nxt)
        assert exc.value.code == "INVALID_STATE_TRANSITION"


def test_ai_pipeline_boundary_fails_without_ports_and_runs_with_doubles(
    tmp_path: Path,
) -> None:
    sample_input = AnalysisPipelineInput(
        interview_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        s3_bucket="iars-test-media",
        s3_key="interviews/2026/12/a/raw/b.mp3",
        media_type="audio",
        job_role="Backend Engineer",
        experience_level="mid",
        work_dir=str(tmp_path),
    )

    with pytest.raises(PipelineNotImplementedError):
        AnalysisWorkflowOrchestrator().run(sample_input)

    class _FakeStorage:
        def download_media(self, *, s3_bucket: str, s3_key: str, dest_path: str) -> str:
            return dest_path

    class _FakeExtractor:
        def extract_audio(self, *, media_path: str, work_dir: str) -> str:
            return f"{work_dir}/audio.wav"

    class _FakeTranscriber:
        def transcribe(self, *, audio_path: str) -> tuple[str, list[dict[str, Any]], float]:
            return "Test transcript", [{"start": 0.0, "end": 2.0, "text": "Test"}], 2.0

    class _FakeMetrics:
        def compute_metrics(self, **_kwargs: Any) -> dict[str, Any]:
            return {"speech_pace_wpm": 140.0}

    class _FakeScorer:
        def score_interview(self, **_kwargs: Any) -> dict[str, Any]:
            return {"overall_score": 82, "scores": {"communication_clarity": 8}}

    class _FakePersist:
        def persist_results(self, **_kwargs: Any) -> uuid.UUID:
            return uuid.uuid4()

    stages: list[tuple[str, int]] = []
    result = AnalysisWorkflowOrchestrator(
        ports=PipelinePorts(
            media_storage=_FakeStorage(),
            audio_extractor=_FakeExtractor(),
            transcription=_FakeTranscriber(),
            metrics_calculator=_FakeMetrics(),
            scorer=_FakeScorer(),
            report_persistence=_FakePersist(),
        )
    ).run(sample_input, on_progress=lambda s, p: stages.append((s, p)))

    assert result.overall_score == 82
    assert result.report_id is not None
    assert [p for _, p in stages] == [10, 25, 45, 65, 85, 95]


def test_worker_temp_cleanup_restricts_to_designated_directory(tmp_path: Path) -> None:
    work_root = tmp_path / "workers"
    work_root.mkdir()
    outside_file = tmp_path / "important_user_file.txt"
    outside_file.write_text("keep me", encoding="utf-8")

    stale_dir = work_root / f"job_{uuid.uuid4()}_old"
    stale_dir.mkdir()
    (stale_dir / "temp.wav").write_bytes(b"123")
    old_time = time.time() - 7200
    os.utime(stale_dir, (old_time, old_time))

    fresh_dir = work_root / f"job_{uuid.uuid4()}_fresh"
    fresh_dir.mkdir()

    non_job_dir = work_root / "unrelated_dir"
    non_job_dir.mkdir()
    os.utime(non_job_dir, (old_time, old_time))

    removed = cleanup_worker_temp_files_job(temp_root=work_root, max_age_seconds=3600)
    assert removed == 1
    assert not stale_dir.exists()
    assert fresh_dir.exists()
    assert non_job_dir.exists()
    assert outside_file.exists()
