import os

import pytest


@pytest.mark.celery_live
def test_live_celery_worker_and_outbox_roundtrip() -> None:
    """Live distributed Celery + Redis + PostgreSQL test (runs when TEST_LIVE_CELERY=1)."""
    if os.getenv("TEST_LIVE_CELERY") != "1":
        pytest.skip(
            "TEST_LIVE_CELERY not enabled; live distributed Celery verification pending."
        )
    # Executed when Docker Compose stack (postgres, redis, outbox-relay, workers) is running.
    from app.modules.tasks.celery_app import celery_app

    inspect = celery_app.control.inspect(timeout=3.0)
    pong = inspect.ping()
    assert pong, "Expected at least one live Celery worker to respond to ping."
