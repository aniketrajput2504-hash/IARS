"""Celery worker task definitions for interview analysis and dead-letter handling."""

import socket
import tempfile
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from celery import Task as CeleryBaseTask
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import (
    AnalysisPipelineInput,
    AnalysisWorkflowOrchestrator,
    PermanentTaskError,
    StaleWorkerError,
    TransientTaskError,
)
from app.modules.ai_pipeline.persistence import (
    build_default_orchestrator,
    compute_media_version,
)
from app.modules.ai_pipeline.prompts import RUBRIC_VERSION
from app.modules.interviews.models import Interview
from app.modules.notifications.sender import TransientNotificationError
from app.modules.notifications.worker import execute_send_notification_job
from app.modules.tasks.celery_app import (
    QUEUE_DLQ,
    TASK_ANALYZE_INTERVIEW,
    TASK_DLQ_RECORD,
    TASK_SEND_NOTIFICATION,
    celery_app,
    compute_retry_countdown,
)
from app.modules.tasks.models import Task
from app.modules.tasks.outbox_relay import sanitize_error_message
from app.modules.tasks.repository import SyncTaskRepository
from app.shared.base_model import utcnow

logger = get_logger(__name__)

DLQPublisher = Callable[[dict[str, Any]], None]


def _ensure_sync_factory() -> sessionmaker[Session]:
    if db_manager.sync_session_factory is None:
        db_manager.init_sync(get_settings().database_sync_url)
    assert db_manager.sync_session_factory is not None
    return db_manager.sync_session_factory


def _default_dlq_publish(payload: dict[str, Any]) -> None:
    celery_app.send_task(
        TASK_DLQ_RECORD,
        kwargs={"payload": payload},
        queue=QUEUE_DLQ,
        exchange="iars.dlq",
        routing_key=QUEUE_DLQ,
    )


def execute_interview_analysis_job(
    *,
    session_factory: sessionmaker[Session],
    task_id: uuid.UUID,
    worker_id: str,
    orchestrator: AnalysisWorkflowOrchestrator | None = None,
    dlq_publisher: DLQPublisher | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute one interview_analysis task idempotently with leases and retries.

    Returns a status dict describing outcome (`completed`, `retrying`, `dead_lettered`,
    `failed`, or `skipped`). Raises `TransientTaskError` after persisting retry state
    when an automatic Celery retry should be scheduled.
    """
    cfg = settings or get_settings()
    wf = orchestrator or build_default_orchestrator(
        session_factory=session_factory,
        task_id=task_id,
        worker_id=worker_id,
        settings=cfg,
    )
    dlq_fn = dlq_publisher or _default_dlq_publish
    now = utcnow()
    lease_expires = now + timedelta(seconds=cfg.task_lease_ttl_seconds)

    # 1. Atomically claim task in PostgreSQL (prevents duplicate concurrent execution).
    with session_factory() as session:
        claim_res = session.execute(
            update(Task)
            .where(
                Task.id == task_id,
                Task.status.in_(("queued", "retrying")),
            )
            .values(
                status="processing",
                current_stage="claimed",
                worker_id=worker_id,
                heartbeat_at=now,
                lease_expires_at=lease_expires,
                started_at=now,
            )
        )
        if not getattr(claim_res, "rowcount", 0):
            session.rollback()
            return {"status": "skipped", "reason": "not_claimable"}

        task = SyncTaskRepository(session).get_by_id(task_id)
        if task is None or task.interview is None or task.interview.deleted_at is not None:
            if task is not None:
                task.status = "cancelled"
                task.current_stage = "cancelled"
                task.completed_at = utcnow()
                task.lease_expires_at = None
            session.commit()
            return {"status": "skipped", "reason": "interview_deleted_or_missing"}

        interview_id = task.interview.id
        session_id = task.interview.session_id
        s3_bucket = task.interview.s3_bucket
        s3_key = task.interview.s3_key
        media_type = task.interview.media_type
        job_role = task.interview.job_role
        experience_level = task.interview.experience_level
        media_version = compute_media_version(task.interview)
        task.interview.status = "processing"
        session.commit()

    def _on_progress(stage: str, pct: int) -> None:
        ts = utcnow()
        with session_factory() as session:
            session.execute(
                update(Task)
                .where(Task.id == task_id, Task.status == "processing", Task.worker_id == worker_id)
                .values(
                    current_stage=stage,
                    progress_pct=pct,
                    heartbeat_at=ts,
                    lease_expires_at=ts + timedelta(seconds=cfg.task_lease_ttl_seconds),
                )
            )
            session.commit()

    work_root = Path(cfg.worker_temp_dir)
    work_root.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(dir=work_root, prefix=f"job_{task_id}_") as work_dir:
            pipeline_input = AnalysisPipelineInput(
                interview_id=interview_id,
                session_id=session_id,
                s3_bucket=s3_bucket,
                s3_key=s3_key,
                media_type=media_type,
                job_role=job_role,
                experience_level=experience_level,
                work_dir=work_dir,
                media_version=media_version,
                whisper_model=cfg.whisper_model,
                metrics_algorithm_version=cfg.metrics_algorithm_version,
                gemini_model=cfg.gemini_model,
                prompt_version=cfg.gemini_prompt_version,
                rubric_version=RUBRIC_VERSION,
            )
            result = wf.run(pipeline_input, on_progress=_on_progress)

        # Verify interview was NOT deleted and worker STILL holds active lease before completion.
        with session_factory() as session:
            interview = session.get(Interview, interview_id)
            task_row = session.get(Task, task_id)
            if interview is None or interview.deleted_at is not None:
                if task_row is not None and task_row.worker_id == worker_id:
                    task_row.status = "cancelled"
                    task_row.current_stage = "cancelled"
                    task_row.completed_at = utcnow()
                    task_row.lease_expires_at = None
                session.commit()
                return {"status": "skipped", "reason": "deleted_during_processing"}

            if (
                task_row is None
                or task_row.status != "processing"
                or task_row.worker_id != worker_id
            ):
                session.rollback()
                return {"status": "skipped", "reason": "stale_worker_lease_lost"}

            task_row.status = "completed"
            task_row.current_stage = "completed"
            task_row.progress_pct = 100
            task_row.completed_at = utcnow()
            task_row.lease_expires_at = None
            task_row.error_message = None
            interview.status = "completed"
            session.commit()

        return {
            "status": "completed",
            "task_id": str(task_id),
            "overall_score": result.overall_score,
        }

    except StaleWorkerError as exc:
        logger.warning(
            "stale_worker_aborted",
            task_id=str(task_id),
            worker_id=worker_id,
            reason=sanitize_error_message(exc),
        )
        return {"status": "skipped", "reason": "stale_worker_lease_lost"}

    except (TransientTaskError, TimeoutError, ConnectionError) as exc:
        err_msg = sanitize_error_message(exc)
        with session_factory() as session:
            task_row = session.get(Task, task_id)
            interview = session.get(Interview, interview_id)
            if task_row is None or task_row.worker_id != worker_id:
                return {"status": "skipped", "reason": "stale_worker_lease_lost"}

            next_attempt = task_row.attempt_count + 1
            task_row.attempt_count = next_attempt
            task_row.error_message = err_msg
            task_row.lease_expires_at = None

            if next_attempt < task_row.max_attempts:
                task_row.status = "retrying"
                task_row.current_stage = "retrying"
                session.commit()
                raise TransientTaskError(err_msg) from exc

            task_row.status = "dead_lettered"
            task_row.current_stage = "dead_lettered"
            task_row.completed_at = utcnow()
            if interview is not None and interview.deleted_at is None:
                interview.status = "failed"
            session.commit()

        dlq_fn(
            {
                "task_id": str(task_id),
                "interview_id": str(interview_id),
                "reason": "max_retries_exhausted",
                "error": err_msg,
            }
        )
        return {"status": "dead_lettered", "task_id": str(task_id), "error": err_msg}

    except (PermanentTaskError, Exception) as exc:
        err_msg = sanitize_error_message(exc)
        with session_factory() as session:
            task_row = session.get(Task, task_id)
            interview = session.get(Interview, interview_id)
            if task_row is not None and task_row.worker_id != worker_id:
                return {"status": "skipped", "reason": "stale_worker_lease_lost"}
            if task_row is not None:
                task_row.status = "failed"
                task_row.current_stage = "failed"
                task_row.error_message = err_msg
                task_row.lease_expires_at = None
                task_row.completed_at = utcnow()
            if interview is not None and interview.deleted_at is None:
                interview.status = "failed"
            session.commit()

        dlq_fn(
            {
                "task_id": str(task_id),
                "interview_id": str(interview_id),
                "reason": "permanent_failure",
                "error": err_msg,
            }
        )
        return {"status": "failed", "task_id": str(task_id), "error": err_msg}


@celery_app.task(
    name=TASK_ANALYZE_INTERVIEW,
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def analyze_interview_task(
    self: CeleryBaseTask,
    *,
    task_id: str,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Celery task entrypoint for interview analysis orchestration."""
    factory = _ensure_sync_factory()
    worker_id = f"{socket.gethostname()}:{self.request.id or uuid.uuid4().hex}"
    parsed_task_id = uuid.UUID(task_id)

    try:
        return execute_interview_analysis_job(
            session_factory=factory,
            task_id=parsed_task_id,
            worker_id=worker_id,
        )
    except TransientTaskError as exc:
        countdown = compute_retry_countdown(self.request.retries)
        with factory() as session:
            session.execute(
                update(Task)
                .where(Task.id == parsed_task_id, Task.status == "retrying")
                .values(status="queued", current_stage="queued")
            )
            session.commit()
        raise self.retry(exc=exc, countdown=countdown) from exc


@celery_app.task(
    name=TASK_SEND_NOTIFICATION,
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def send_notification_task(
    self: CeleryBaseTask,
    *,
    task_id: str,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Celery task entrypoint for asynchronous candidate email notification delivery."""
    factory = _ensure_sync_factory()
    worker_id = f"{socket.gethostname()}:{self.request.id or uuid.uuid4().hex}"
    parsed_task_id = uuid.UUID(task_id)

    try:
        return execute_send_notification_job(
            session_factory=factory,
            task_id=parsed_task_id,
            worker_id=worker_id,
        )
    except TransientNotificationError as exc:
        countdown = compute_retry_countdown(self.request.retries)
        with factory() as session:
            session.execute(
                update(Task)
                .where(Task.id == parsed_task_id, Task.status == "retrying")
                .values(status="queued", current_stage="queued")
            )
            session.commit()
        raise self.retry(exc=exc, countdown=countdown) from exc


@celery_app.task(name=TASK_DLQ_RECORD)
def record_dead_letter(payload: dict[str, Any]) -> dict[str, Any]:
    """Dead-letter queue sink preserving terminal failure metadata for inspection."""
    logger.error("dlq_task_recorded", **payload)
    return {"recorded": True, "task_id": payload.get("task_id")}
