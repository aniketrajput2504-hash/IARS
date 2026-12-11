"""Independent Transactional Outbox Relay service.

Polls PostgreSQL `outbox_events` independently of Celery broker health, claims events
using row-level locking (`FOR UPDATE SKIP LOCKED`) + lease expiration, publishes to the
configured Celery queue, and recovers abandoned claims or transient broker failures.
"""

import signal
import socket
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.core.logging import configure_logging, get_logger
from app.modules.tasks.celery_app import celery_app
from app.modules.tasks.models import OutboxEvent, Task
from app.modules.tasks.repository import SyncTaskRepository
from app.shared.base_model import utcnow

logger = get_logger(__name__)

PublisherFn = Callable[[str, dict[str, Any], str, str], None]


def sanitize_error_message(error: BaseException | str, *, max_len: int = 500) -> str:
    """Return a bounded, secret-safe error summary for persistence."""
    text_val = str(error).strip() or type(error).__name__
    for marker in ("password=", "api_key=", "token=", "secret=", "://"):
        if marker in text_val.lower() and marker == "://":
            # Strip credentials in URLs like redis://:password@host
            parts = text_val.split("://", 1)
            if "@" in parts[1]:
                _, host_part = parts[1].split("@", 1)
                text_val = f"{parts[0]}://[REDACTED]@{host_part}"
    return text_val[:max_len]


def _default_celery_publisher(
    event_type: str,
    payload: dict[str, Any],
    queue_name: str,
    celery_task_id: str,
) -> None:
    celery_app.send_task(
        event_type,
        kwargs=payload,
        queue=queue_name,
        routing_key=queue_name,
        task_id=celery_task_id,
    )


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


class OutboxRelayService:
    """Claims and dispatches unpublished outbox events with lease-based concurrency safety."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        publisher: PublisherFn | None = None,
        relay_id: str | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._publisher = publisher or _default_celery_publisher
        self._relay_id = relay_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self._settings = settings or get_settings()

    def relay_once(self) -> dict[str, int]:
        """Claim a batch of due/expired-claim outbox events and publish them."""
        now = utcnow()
        claim_expires = now + timedelta(seconds=self._settings.outbox_claim_ttl_seconds)
        claimed_ids: list[uuid.UUID] = []

        # Step 1: Atomically claim events in PostgreSQL before contacting Redis/Celery.
        with self._session_factory() as session:
            dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
            repo = SyncTaskRepository(session)
            candidate_ids = repo.fetch_pending_outbox_ids(
                now=now,
                batch_size=self._settings.outbox_batch_size,
                dialect_name=dialect,
            )
            if not candidate_ids:
                return {"claimed": 0, "dispatched": 0, "retried": 0, "failed": 0}

            claim_stmt = (
                update(OutboxEvent)
                .where(
                    OutboxEvent.id.in_(candidate_ids),
                    (
                        (OutboxEvent.status == "pending")
                        & (OutboxEvent.available_at <= now)
                    )
                    | (
                        (OutboxEvent.status == "claimed")
                        & (OutboxEvent.claim_expires_at <= now)
                    ),
                )
                .values(
                    status="claimed",
                    claimed_by=self._relay_id,
                    claimed_at=now,
                    claim_expires_at=claim_expires,
                )
            )
            session.execute(claim_stmt)
            session.commit()

            claimed_rows = list(
                session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.id.in_(candidate_ids),
                        OutboxEvent.status == "claimed",
                        OutboxEvent.claimed_by == self._relay_id,
                    )
                ).all()
            )
            claimed_ids = [row.id for row in claimed_rows]
            events_snapshot = [
                (
                    row.id,
                    row.aggregate_type,
                    row.aggregate_id,
                    row.event_type,
                    row.queue_name,
                    dict(row.payload_json),
                    row.retry_count,
                )
                for row in claimed_rows
            ]

        dispatched = 0
        retried = 0
        failed = 0

        # Step 2: Publish each claimed event and persist outcome independently.
        for (
            event_id,
            aggregate_type,
            aggregate_id,
            event_type,
            queue_name,
            payload_json,
            retry_count,
        ) in events_snapshot:
            deterministic_celery_id = f"{event_type}:{event_id}"
            try:
                self._publisher(event_type, payload_json, queue_name, deterministic_celery_id)
            except Exception as exc:
                next_retry = retry_count + 1
                err_text = sanitize_error_message(exc)
                with self._session_factory() as session:
                    if next_retry >= self._settings.outbox_max_retries:
                        session.execute(
                            update(OutboxEvent)
                            .where(
                                OutboxEvent.id == event_id,
                                OutboxEvent.claimed_by == self._relay_id,
                            )
                            .values(
                                status="failed",
                                retry_count=next_retry,
                                last_error=err_text,
                                claimed_by=None,
                                claim_expires_at=None,
                            )
                        )
                        failed += 1
                    else:
                        backoff = min(300, 2 ** min(next_retry, 8))
                        session.execute(
                            update(OutboxEvent)
                            .where(
                                OutboxEvent.id == event_id,
                                OutboxEvent.claimed_by == self._relay_id,
                            )
                            .values(
                                status="pending",
                                retry_count=next_retry,
                                last_error=err_text,
                                available_at=utcnow() + timedelta(seconds=backoff),
                                claimed_by=None,
                                claim_expires_at=None,
                            )
                        )
                        retried += 1
                    session.commit()
                logger.warning(
                    "outbox_publish_failed",
                    event_id=str(event_id),
                    event_type=event_type,
                    retry_count=next_retry,
                    error=err_text,
                )
                continue

            # Publication succeeded; record dispatched state and link Task.celery_task_id.
            with self._session_factory() as session:
                session.execute(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.id == event_id,
                        OutboxEvent.claimed_by == self._relay_id,
                    )
                    .values(
                        status="dispatched",
                        processed_at=utcnow(),
                        claimed_by=None,
                        claim_expires_at=None,
                        last_error=None,
                    )
                )
                if aggregate_type == "task":
                    session.execute(
                        update(Task)
                        .where(Task.id == aggregate_id, Task.celery_task_id.is_(None))
                        .values(celery_task_id=deterministic_celery_id)
                    )
                session.commit()
            dispatched += 1

        return {
            "claimed": len(claimed_ids),
            "dispatched": dispatched,
            "retried": retried,
            "failed": failed,
        }

    def recover_abandoned_claims(self) -> int:
        """Release expired `claimed` outbox rows back to `pending`."""
        now = utcnow()
        with self._session_factory() as session:
            result = session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.status == "claimed",
                    OutboxEvent.claim_expires_at.is_not(None),
                    OutboxEvent.claim_expires_at <= now,
                )
                .values(
                    status="pending",
                    claimed_by=None,
                    claim_expires_at=None,
                    available_at=now,
                )
            )
            session.commit()
            recovered = int(getattr(result, "rowcount", 0) or 0)
        if recovered:
            logger.warning("outbox_abandoned_claims_recovered", count=recovered)
        return recovered


def run_relay_forever() -> None:
    """Standalone outbox relay daemon entrypoint."""
    cfg = get_settings()
    configure_logging(
        log_level=cfg.log_level,
        json_logs=cfg.environment != "development",
    )
    db_manager.init_sync(cfg.database_sync_url)
    assert db_manager.sync_session_factory is not None

    relay = OutboxRelayService(db_manager.sync_session_factory, settings=cfg)
    stopping = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger.info("outbox_relay_started", poll_interval=cfg.outbox_poll_interval_seconds)
    try:
        while not stopping:
            try:
                stats = relay.relay_once()
                if stats["dispatched"] or stats["retried"] or stats["failed"]:
                    logger.info("outbox_relay_batch", **stats)
            except Exception as exc:
                logger.error("outbox_relay_loop_error", error=sanitize_error_message(exc))
            time.sleep(cfg.outbox_poll_interval_seconds)
    finally:
        if db_manager.sync_engine is not None:
            db_manager.sync_engine.dispose()
        logger.info("outbox_relay_stopped")


if __name__ == "__main__":
    run_relay_forever()
