"""Idempotent Celery worker execution logic for asynchronous email notifications."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.modules.ai_pipeline.models import Report
from app.modules.audit.models import AuditLog
from app.modules.interviews.models import Interview
from app.modules.notifications.policy import (
    extract_released_candidate_feedback,
    is_recipient_authorized,
)
from app.modules.notifications.renderer import render_candidate_feedback_email
from app.modules.notifications.sender import (
    EmailSenderPort,
    PermanentNotificationError,
    TransientNotificationError,
    build_email_sender,
)
from app.modules.tasks.celery_app import QUEUE_DLQ, TASK_DLQ_RECORD, celery_app
from app.modules.tasks.models import Task
from app.modules.tasks.outbox_relay import sanitize_error_message
from app.modules.users.models import User
from app.shared.base_model import utcnow

DLQPublisher = Callable[[dict[str, Any]], None]


def _default_dlq_publish(payload: dict[str, Any]) -> None:
    celery_app.send_task(
        TASK_DLQ_RECORD,
        kwargs={"payload": payload},
        queue=QUEUE_DLQ,
        exchange="iars.dlq",
        routing_key=QUEUE_DLQ,
    )


def _add_sync_audit(
    session: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | None,
    status: str,
    actor_id: uuid.UUID | None,
    details: dict[str, Any],
) -> None:
    session.add(
        AuditLog(
            actor_id=actor_id,
            actor_role="system_worker",
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            status=status,
            details_json=details,
        )
    )


def execute_send_notification_job(
    *,
    session_factory: sessionmaker[Session],
    task_id: uuid.UUID,
    worker_id: str,
    sender: EmailSenderPort | None = None,
    dlq_publisher: DLQPublisher | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute one `email_report` task idempotently with runtime release & recipient checks."""
    cfg = settings or get_settings()
    dlq_fn = dlq_publisher or _default_dlq_publish
    now = utcnow()
    lease_expires = now + timedelta(seconds=cfg.task_lease_ttl_seconds)

    # 1. Atomically claim task (prevents duplicate sends across redelivery or parallel workers).
    with session_factory() as session:
        claim_res = session.execute(
            update(Task)
            .where(
                Task.id == task_id,
                Task.task_type == "email_report",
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

        task_row = session.get(Task, task_id)
        if task_row is None:
            session.rollback()
            return {"status": "skipped", "reason": "task_missing"}

        interview = session.get(Interview, task_row.interview_id)
        if interview is None or interview.deleted_at is not None:
            task_row.status = "cancelled"
            task_row.current_stage = "cancelled"
            task_row.completed_at = utcnow()
            task_row.lease_expires_at = None
            _add_sync_audit(
                session,
                action="email.send_cancelled",
                resource_type="task",
                resource_id=task_id,
                status="denied",
                actor_id=task_row.triggered_by,
                details={"task_id": str(task_id), "reason": "interview_deleted_or_missing"},
            )
            session.commit()
            return {"status": "cancelled", "reason": "interview_deleted_or_missing"}

        meta = dict(task_row.metadata_json or {})
        to_email = str(meta.get("to_email") or "").strip().lower()
        candidate_name = str(meta.get("candidate_name") or interview.candidate_name or "Candidate")
        report_id_str = meta.get("report_id")

        report: Report | None = None
        if report_id_str:
            try:
                report = session.get(Report, uuid.UUID(str(report_id_str)))
            except ValueError:
                report = None
        if report is None:
            report = session.scalar(
                select(Report)
                .where(Report.interview_id == interview.id)
                .order_by(Report.version.desc())
                .limit(1)
            )

        # Fail closed if release was revoked or deleted after submission.
        released_feedback = extract_released_candidate_feedback(report)
        if released_feedback is None:
            task_row.status = "cancelled"
            task_row.current_stage = "cancelled"
            task_row.error_message = "Report release is no longer active."
            task_row.completed_at = utcnow()
            task_row.lease_expires_at = None
            _add_sync_audit(
                session,
                action="email.send_cancelled",
                resource_type="task",
                resource_id=task_id,
                status="denied",
                actor_id=task_row.triggered_by,
                details={
                    "task_id": str(task_id),
                    "session_id": str(interview.session_id),
                    "reason": "report_not_released",
                },
            )
            session.commit()
            return {"status": "cancelled", "reason": "report_not_released"}

        candidate_user_email: str | None = None
        if interview.candidate_id is not None:
            cand_user = session.get(User, interview.candidate_id)
            if cand_user is not None:
                candidate_user_email = cand_user.email

        if not is_recipient_authorized(
            to_email=to_email,
            interview=interview,
            candidate_user_email=candidate_user_email,
        ):
            task_row.status = "failed"
            task_row.current_stage = "failed"
            task_row.error_message = "Recipient address failed runtime authorization."
            task_row.completed_at = utcnow()
            task_row.lease_expires_at = None
            _add_sync_audit(
                session,
                action="email.recipient_denied",
                resource_type="task",
                resource_id=task_id,
                status="denied",
                actor_id=task_row.triggered_by,
                details={
                    "task_id": str(task_id),
                    "session_id": str(interview.session_id),
                    "recipient_domain": (
                        to_email.rsplit("@", 1)[-1] if "@" in to_email else "invalid"
                    ),
                    "reason": "recipient_not_authorized_worker",
                },
            )
            session.commit()
            dlq_fn(
                {
                    "task_id": str(task_id),
                    "interview_id": str(interview.id),
                    "reason": "recipient_not_authorized",
                    "error": task_row.error_message,
                }
            )
            return {"status": "failed", "reason": "recipient_not_authorized"}

        rendered = render_candidate_feedback_email(
            feedback=released_feedback,
            candidate_name=candidate_name,
            job_role=interview.job_role,
        )
        interview_id = interview.id
        session_id = interview.session_id
        actor_id = task_row.triggered_by

        task_row.current_stage = "sending_email"
        task_row.progress_pct = 50
        task_row.heartbeat_at = utcnow()
        task_row.lease_expires_at = utcnow() + timedelta(seconds=cfg.task_lease_ttl_seconds)
        session.commit()

    try:
        active_sender = sender or build_email_sender(cfg)
        result = active_sender.send_email(
            to_email=to_email,
            subject=rendered.subject,
            html_body=rendered.html_body,
            text_body=rendered.text_body,
        )
        with session_factory() as session:
            task_row = session.get(Task, task_id)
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
            meta = dict(task_row.metadata_json or {})
            meta["provider"] = result.provider
            if result.message_id:
                meta["message_id"] = result.message_id
            task_row.metadata_json = meta
            _add_sync_audit(
                session,
                action="email.sent",
                resource_type="task",
                resource_id=task_id,
                status="success",
                actor_id=actor_id,
                details={
                    "task_id": str(task_id),
                    "session_id": str(session_id),
                    "provider": result.provider,
                    "recipient_domain": to_email.rsplit("@", 1)[-1],
                    "outcome": "sent",
                },
            )
            session.commit()
        return {"status": "completed", "task_id": str(task_id), "provider": result.provider}

    except TransientNotificationError as exc:
        err_msg = sanitize_error_message(exc)
        with session_factory() as session:
            task_row = session.get(Task, task_id)
            if task_row is None or task_row.worker_id != worker_id:
                return {"status": "skipped", "reason": "stale_worker_lease_lost"}
            next_attempt = task_row.attempt_count + 1
            if next_attempt < task_row.max_attempts:
                task_row.attempt_count = next_attempt
                task_row.status = "retrying"
                task_row.current_stage = "retrying"
                task_row.error_message = err_msg
                task_row.lease_expires_at = None
                session.commit()
                raise

            task_row.attempt_count = next_attempt
            task_row.status = "dead_lettered"
            task_row.current_stage = "dead_lettered"
            task_row.error_message = err_msg
            task_row.lease_expires_at = None
            task_row.completed_at = utcnow()
            _add_sync_audit(
                session,
                action="email.dead_lettered",
                resource_type="task",
                resource_id=task_id,
                status="failure",
                actor_id=actor_id,
                details={
                    "task_id": str(task_id),
                    "session_id": str(session_id),
                    "reason": "max_retries_exhausted",
                },
            )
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

    except (PermanentNotificationError, Exception) as exc:
        err_msg = sanitize_error_message(exc)
        with session_factory() as session:
            task_row = session.get(Task, task_id)
            if task_row is not None and task_row.worker_id != worker_id:
                return {"status": "skipped", "reason": "stale_worker_lease_lost"}
            if task_row is not None:
                task_row.status = "failed"
                task_row.current_stage = "failed"
                task_row.error_message = err_msg
                task_row.lease_expires_at = None
                task_row.completed_at = utcnow()
                _add_sync_audit(
                    session,
                    action="email.send_failed",
                    resource_type="task",
                    resource_id=task_id,
                    status="failure",
                    actor_id=actor_id,
                    details={
                        "task_id": str(task_id),
                        "session_id": str(session_id),
                        "reason": "permanent_failure",
                    },
                )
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
