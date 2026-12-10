from redis.asyncio import Redis

from app.core.config import Settings, get_settings


class RedisManager:
    """Manages async Redis client lifecycle and health verification."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self.client: Redis | None = None

    def init(self, redis_url: str | None = None) -> None:
        url = redis_url or self._settings.redis_url
        self.client = Redis.from_url(url, encoding="utf-8", decode_responses=True)

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def check_health(self) -> tuple[str, str | None]:
        if self.client is None:
            return "error", "Redis client is not initialized"
        try:
            pong = await self.client.ping()
            if pong:
                return "ok", None
            return "error", "Redis ping returned false"
        except Exception as exc:
            return "error", str(exc)


redis_manager = RedisManager()


async def get_redis_client() -> Redis:
    """FastAPI dependency returning the initialized async Redis client."""
    if redis_manager.client is None:
        redis_manager.init()
    assert redis_manager.client is not None
    return redis_manager.client
