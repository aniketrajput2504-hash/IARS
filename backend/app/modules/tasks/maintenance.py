"""Maintenance, S3 purge, stuck-task reaper, outbox recovery, and temp cleanup tasks."""

import shutil
import socket
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from celery import Task as CeleryBaseTask
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.core.exceptions import StorageError
from app.core.logging import get_logger
from app.modules.audit.models import AuditLog
from app.modules.interviews.models import Interview
from app.modules.tasks.celery_app import (
    QUEUE_AI,
    TASK_ANALYZE_INTERVIEW,
    TASK_CLEANUP_PENDING_UPLOADS,
    TASK_CLEANUP_TEMP,
    TASK_REAP_STUCK,
    TASK_RECOVER_OUTBOX,
    TASK_S3_PURGE,
    celery_app,
    compute_retry_countdown,
)
from app.modules.tasks.definitions import DLQPublisher, _default_dlq_publish
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.outbox_relay import (
    OutboxRelayService,
    PublisherFn,
    sanitize_error_message,
)
from app.shared.base_model import utcnow
from app.shared.storage.s3_client import S3StorageService

logger = get_logger(__name__)


def _ensure_sync_factory() -> sessionmaker[Session]:
    if db_manager.sync_session_factory is None:
        db_manager.init_sync(get_settings().database_sync_url)
    assert db_manager.sync_session_factory is not None
    return db_manager.sync_session_factory


def execute_s3_purge_job(
    *,
    session_factory: sessionmaker[Session],
    task_id: uuid.UUID,
    worker_id: str,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Idempotently purge raw and derived S3 artifacts for a deleted interview."""
    cfg = settings or get_settings()
    s3 = storage or S3StorageService(settings=cfg)
    client = s3._get_client()

    with session_factory() as session:
        claim = session.execute(
            update(Task)
            .where(Task.id == task_id, Task.status.in_(("queued", "retrying")))
            .values(
                status="processing",
                current_stage="s3_purge",
                worker_id=worker_id,
                started_at=utcnow(),
                heartbeat_at=utcnow(),
            )
        )
        if not getattr(claim, "rowcount", 0):
            session.rollback()
            return {"status": "skipped", "reason": "already_claimed_or_done"}

        task_row = session.get(Task, task_id)
        if task_row is None:
            session.rollback()
            return {"status": "skipped", "reason": "task_missing"}

        meta = dict(task_row.metadata_json or {})
        s3_key = meta.get("s3_key")
        prefix = meta.get("prefix")
        interview_id = task_row.interview_id
        session.commit()

    deleted_keys: list[str] = []
    try:
        if prefix and hasattr(client, "list_objects_v2"):
            paginator = client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=s3.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    client.delete_object(Bucket=s3.bucket, Key=key)
                    deleted_keys.append(key)
        if s3_key and s3_key not in deleted_keys:
            client.delete_object(Bucket=s3.bucket, Key=s3_key)
            deleted_keys.append(s3_key)
    except Exception as exc:
        err_msg = sanitize_error_message(exc)
        with session_factory() as session:
            task_row = session.get(Task, task_id)
            if task_row is not None:
                next_attempt = task_row.attempt_count + 1
                task_row.attempt_count = next_attempt
                task_row.error_message = err_msg
                if next_attempt < task_row.max_attempts:
                    task_row.status = "retrying"
                    session.commit()
                    raise StorageError(err_msg) from exc
                task_row.status = "failed"
                task_row.current_stage = "failed"
                task_row.completed_at = utcnow()
                session.add(
                    AuditLog(
                        action="interview.s3_purge.failed",
                        resource_type="interview",
                        resource_id=interview_id,
                        status="failure",
                        details_json={"task_id": str(task_id), "error": err_msg},
                    )
                )
            session.commit()
        return {"status": "failed", "error": err_msg}

    with session_factory() as session:
        task_row = session.get(Task, task_id)
        if task_row is not None:
            task_row.status = "completed"
            task_row.current_stage = "completed"
            task_row.progress_pct = 100
            task_row.completed_at = utcnow()
            task_row.error_message = None
        session.add(
            AuditLog(
                action="interview.s3_purge.completed",
                resource_type="interview",
                resource_id=interview_id,
                status="success",
                details_json={"task_id": str(task_id), "deleted_count": len(deleted_keys)},
            )
        )
        session.commit()

    return {"status": "completed", "deleted_keys": deleted_keys}


def reap_stuck_tasks_job(
    *,
    session_factory: sessionmaker[Session],
    dlq_publisher: DLQPublisher | None = None,
) -> dict[str, int]:
    """Detect and recover tasks whose processing lease expired without heartbeat."""
    now = utcnow()
    dlq_fn = dlq_publisher or _default_dlq_publish
    requeued = 0
    dead_lettered = 0

    with session_factory() as session:
        stmt = select(Task).where(
            Task.status == "processing",
            Task.lease_expires_at.is_not(None),
            Task.lease_expires_at <= now,
        )
        dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
        if dialect == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        expired_tasks = list(session.scalars(stmt).all())

        for task in expired_tasks:
            # Guarded conditional update prevents concurrent reapers from reclaiming twice.
            next_attempt = task.attempt_count + 1
            if next_attempt < task.max_attempts:
                res = session.execute(
                    update(Task)
                    .where(
                        Task.id == task.id,
                        Task.status == "processing",
                        Task.lease_expires_at <= now,
                    )
                    .values(
                        status="queued",
                        current_stage="queued_after_crash",
                        attempt_count=next_attempt,
                        worker_id=None,
                        lease_expires_at=None,
                        error_message="Recovered by stuck-task reaper after worker lease expired.",
                    )
                    .execution_options(synchronize_session=False)
                )
                if getattr(res, "rowcount", 0):
                    payload = dict(task.metadata_json or {})
                    payload["task_id"] = str(task.id)
                    if task.interview_id is not None:
                        payload["interview_id"] = str(task.interview_id)
                    session.add(
                        OutboxEvent(
                            aggregate_type="task",
                            aggregate_id=task.id,
                            event_type=TASK_ANALYZE_INTERVIEW,
                            queue_name=QUEUE_AI,
                            payload_json=payload,
                            status="pending",
                        )
                    )
                    requeued += 1
            else:
                res = session.execute(
                    update(Task)
                    .where(
                        Task.id == task.id,
                        Task.status == "processing",
                        Task.lease_expires_at <= now,
                    )
                    .values(
                        status="dead_lettered",
                        current_stage="dead_lettered",
                        attempt_count=next_attempt,
                        worker_id=None,
                        lease_expires_at=None,
                        completed_at=now,
                        error_message="Worker lease expired and max retries exhausted.",
                    )
                    .execution_options(synchronize_session=False)
                )
                if getattr(res, "rowcount", 0):
                    if task.interview_id is not None:
                        session.execute(
                            update(Interview)
                            .where(
                                Interview.id == task.interview_id,
                                Interview.deleted_at.is_(None),
                            )
                            .values(status="failed")
                        )
                    dead_lettered += 1
                    dlq_fn(
                        {
                            "task_id": str(task.id),
                            "interview_id": str(task.interview_id) if task.interview_id else None,
                            "reason": "stuck_task_reaper_exhausted",
                        }
                    )
        session.commit()

    return {"requeued": requeued, "dead_lettered": dead_lettered}


def recover_outbox_events_job(
    *,
    session_factory: sessionmaker[Session],
    publisher: PublisherFn | None = None,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Recover abandoned outbox claims and report repeated publication failures."""
    cfg = settings or get_settings()
    relay = OutboxRelayService(session_factory, publisher=publisher, settings=cfg)
    recovered_claims = relay.recover_abandoned_claims()
    stats = relay.relay_once()

    with session_factory() as session:
        repeated_failures = list(
            session.scalars(
                select(OutboxEvent).where(
                    (OutboxEvent.status == "failed") | (OutboxEvent.retry_count >= 3)
                )
            ).all()
        )
    if repeated_failures:
        logger.warning(
            "outbox_repeated_publication_failures",
            count=len(repeated_failures),
        )
    return {
        "recovered_claims": recovered_claims,
        "dispatched": stats["dispatched"],
        "repeated_failures": len(repeated_failures),
    }


def cleanup_worker_temp_files_job(
    *,
    temp_root: str | Path,
    max_age_seconds: int = 3600,
) -> int:
    """Safely remove stale worker temporary directories strictly inside `temp_root`."""
    root = Path(temp_root).resolve()
    if not root.exists() or not root.is_dir():
        return 0

    cutoff = time.time() - max_age_seconds
    removed = 0
    for child in root.iterdir():
        resolved_child = child.resolve()
        if not resolved_child.is_relative_to(root) or resolved_child == root:
            continue
        if not child.name.startswith("job_"):
            continue
        try:
            mtime = resolved_child.stat().st_mtime
            if mtime <= cutoff:
                if resolved_child.is_dir():
                    shutil.rmtree(resolved_child, ignore_errors=False)
                else:
                    resolved_child.unlink(missing_ok=True)
                removed += 1
        except Exception as exc:
            logger.warning(
                "worker_temp_cleanup_error",
                path=str(resolved_child),
                error=sanitize_error_message(exc),
            )
    return removed


def cleanup_stale_pending_uploads_job(
    *,
    session_factory: sessionmaker[Session],
    stale_hours: int = 2,
) -> int:
    """Mark abandoned `pending_upload` interviews older than `stale_hours` as deleted."""
    cutoff = utcnow() - timedelta(hours=stale_hours)
    with session_factory() as session:
        res = session.execute(
            update(Interview)
            .where(
                Interview.status == "pending_upload",
                Interview.deleted_at.is_(None),
                Interview.created_at <= cutoff,
            )
            .values(status="deleted", deleted_at=utcnow())
        )
        session.commit()
        return int(getattr(res, "rowcount", 0) or 0)


@celery_app.task(name=TASK_S3_PURGE, bind=True, acks_late=True, max_retries=3)
def purge_deleted_interview_s3(
    self: CeleryBaseTask, *, task_id: str, **_kwargs: Any
) -> dict[str, Any]:
    factory = _ensure_sync_factory()
    worker_id = f"{socket.gethostname()}:{self.request.id or uuid.uuid4().hex}"
    parsed_id = uuid.UUID(task_id)
    try:
        return execute_s3_purge_job(
            session_factory=factory,
            task_id=parsed_id,
            worker_id=worker_id,
        )
    except StorageError as exc:
        countdown = compute_retry_countdown(self.request.retries)
        with factory() as session:
            session.execute(
                update(Task)
                .where(Task.id == parsed_id, Task.status == "retrying")
                .values(status="queued")
            )
            session.commit()
        raise self.retry(exc=exc, countdown=countdown) from exc


@celery_app.task(name=TASK_REAP_STUCK)
def reap_stuck_tasks() -> dict[str, int]:
    return reap_stuck_tasks_job(session_factory=_ensure_sync_factory())


@celery_app.task(name=TASK_RECOVER_OUTBOX)
def recover_outbox_events() -> dict[str, int]:
    return recover_outbox_events_job(session_factory=_ensure_sync_factory())


@celery_app.task(name=TASK_CLEANUP_TEMP)
def cleanup_worker_temp_files() -> int:
    cfg = get_settings()
    return cleanup_worker_temp_files_job(
        temp_root=cfg.worker_temp_dir,
        max_age_seconds=cfg.worker_temp_max_age_seconds,
    )


@celery_app.task(name=TASK_CLEANUP_PENDING_UPLOADS)
def cleanup_stale_pending_uploads() -> int:
    cfg = get_settings()
    return cleanup_stale_pending_uploads_job(
        session_factory=_ensure_sync_factory(),
        stale_hours=cfg.pending_upload_stale_hours,
    )
