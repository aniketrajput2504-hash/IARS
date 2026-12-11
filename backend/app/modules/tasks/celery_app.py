import random

from celery import Celery
from kombu import Exchange, Queue

from app.core.config import get_settings

settings = get_settings()

# Explicit queue names matching docs/09_TASK_PROCESSING.md and Phase 4 requirements
QUEUE_MEDIA = "media"
QUEUE_AI = "ai"
QUEUE_NOTIFICATIONS = "notifications"
QUEUE_MAINTENANCE = "maintenance"
QUEUE_DLQ = "dlq"

TASK_ANALYZE_INTERVIEW = "iars.tasks.analyze_interview"
TASK_MEDIA_EXTRACT = "iars.tasks.extract_media"
TASK_AI_SCORE = "iars.tasks.score_interview"
TASK_SEND_NOTIFICATION = "iars.tasks.send_notification"
TASK_S3_PURGE = "iars.tasks.purge_deleted_interview_s3"
TASK_REAP_STUCK = "iars.tasks.reap_stuck_tasks"
TASK_RECOVER_OUTBOX = "iars.tasks.recover_outbox_events"
TASK_CLEANUP_TEMP = "iars.tasks.cleanup_worker_temp_files"
TASK_CLEANUP_PENDING_UPLOADS = "iars.tasks.cleanup_stale_pending_uploads"
TASK_DLQ_RECORD = "iars.tasks.record_dead_letter"

_default_exchange = Exchange("iars", type="direct")
_dlq_exchange = Exchange("iars.dlq", type="direct")


def compute_retry_countdown(
    attempt: int, *, base_delay: int = 5, max_delay: int = 300
) -> float:
    """Compute exponential backoff with jitter: min(max_delay, (2 ** attempt) * base + jitter)."""
    exp_delay = (2 ** max(attempt, 0)) * base_delay
    jitter = random.uniform(0.0, float(base_delay))
    return float(min(max_delay, exp_delay + jitter))


def create_celery_app() -> Celery:
    """Configure and return the IARS Celery 5 application."""
    cfg = get_settings()
    app = Celery("iars")

    app.conf.update(
        broker_url=cfg.celery_broker_url,
        result_backend=cfg.celery_result_backend,
        broker_connection_retry_on_startup=True,
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        # Idempotent at-least-once delivery semantics & graceful worker handling
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        worker_concurrency=cfg.celery_worker_concurrency,
        worker_cancel_long_running_tasks_on_connection_loss=True,
        task_track_started=True,
        task_soft_time_limit=cfg.celery_soft_time_limit_seconds,
        task_time_limit=cfg.celery_time_limit_seconds,
        result_expires=3600,
        task_default_queue=QUEUE_AI,
        task_default_exchange="iars",
        task_default_routing_key=QUEUE_AI,
        task_queues=(
            Queue(QUEUE_MEDIA, _default_exchange, routing_key=QUEUE_MEDIA),
            Queue(QUEUE_AI, _default_exchange, routing_key=QUEUE_AI),
            Queue(QUEUE_NOTIFICATIONS, _default_exchange, routing_key=QUEUE_NOTIFICATIONS),
            Queue(QUEUE_MAINTENANCE, _default_exchange, routing_key=QUEUE_MAINTENANCE),
            Queue(QUEUE_DLQ, _dlq_exchange, routing_key=QUEUE_DLQ),
        ),
        task_routes={
            TASK_MEDIA_EXTRACT: {"queue": QUEUE_MEDIA, "routing_key": QUEUE_MEDIA},
            TASK_ANALYZE_INTERVIEW: {"queue": QUEUE_AI, "routing_key": QUEUE_AI},
            TASK_AI_SCORE: {"queue": QUEUE_AI, "routing_key": QUEUE_AI},
            TASK_SEND_NOTIFICATION: {
                "queue": QUEUE_NOTIFICATIONS,
                "routing_key": QUEUE_NOTIFICATIONS,
            },
            TASK_S3_PURGE: {"queue": QUEUE_MAINTENANCE, "routing_key": QUEUE_MAINTENANCE},
            TASK_REAP_STUCK: {"queue": QUEUE_MAINTENANCE, "routing_key": QUEUE_MAINTENANCE},
            TASK_RECOVER_OUTBOX: {"queue": QUEUE_MAINTENANCE, "routing_key": QUEUE_MAINTENANCE},
            TASK_CLEANUP_TEMP: {"queue": QUEUE_MAINTENANCE, "routing_key": QUEUE_MAINTENANCE},
            TASK_CLEANUP_PENDING_UPLOADS: {
                "queue": QUEUE_MAINTENANCE,
                "routing_key": QUEUE_MAINTENANCE,
            },
            TASK_DLQ_RECORD: {
                "queue": QUEUE_DLQ,
                "exchange": "iars.dlq",
                "routing_key": QUEUE_DLQ,
            },
        },
        beat_schedule={
            "reap-stuck-tasks": {
                "task": TASK_REAP_STUCK,
                "schedule": float(cfg.stuck_task_reap_interval_seconds),
            },
            "recover-abandoned-outbox-claims": {
                "task": TASK_RECOVER_OUTBOX,
                "schedule": 30.0,
            },
            "cleanup-worker-temp-files": {
                "task": TASK_CLEANUP_TEMP,
                "schedule": 900.0,
            },
            "cleanup-stale-pending-uploads": {
                "task": TASK_CLEANUP_PENDING_UPLOADS,
                "schedule": 1800.0,
            },
        },
        imports=(
            "app.modules.tasks.definitions",
            "app.modules.tasks.maintenance",
        ),
    )
    return app


celery_app = create_celery_app()
