from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.exceptions import TooManyRequestsError
from app.core.logging import get_logger
from app.core.redis import redis_manager

logger = get_logger(__name__)


async def enforce_rate_limit(
    *,
    scope: str,
    identifier: str,
    max_requests: int | None = None,
    window_seconds: int | None = None,
    redis_client: Redis | None = None,
) -> None:
    """Enforce a fixed-window rate limit backed by Redis."""
    cfg = get_settings()
    limit = max_requests or cfg.auth_rate_limit_max_requests
    window = window_seconds or cfg.auth_rate_limit_window_seconds
    client = redis_client or redis_manager.client
    if client is None:
        return

    key = f"ratelimit:{scope}:{identifier}"
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, window)
        if count > limit:
            ttl = await client.ttl(key)
            retry_after = ttl if isinstance(ttl, int) and ttl > 0 else window
            raise TooManyRequestsError(
                f"Too many {scope} attempts. Try again in {retry_after} seconds.",
                retry_after_seconds=retry_after,
            )
    except TooManyRequestsError:
        raise
    except Exception as exc:
        logger.warning("rate_limit_backend_error", scope=scope, error=str(exc))
