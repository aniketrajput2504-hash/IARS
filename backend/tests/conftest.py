"""Preliminary test fixtures using SQLite (with FK enforcement) and in-memory mocked Redis.

NOTE: SQLite and FakeRedis verification are preliminary only and do NOT substitute
for live PostgreSQL 16 + Redis 7 integration testing.
"""

import time
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

import pytest
from app.core.config import Settings
from app.core.database import db_manager
from app.core.redis import redis_manager
from app.main import create_app
from app.modules import models_registry  # noqa: F401
from app.shared.base_model import Base
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class FakeRedis:
    """In-memory async Redis stub for preliminary rate-limit & JTI revocation tests."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}
        self.ping = AsyncMock(return_value=True)

    def _purge_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is not None:
            _, expires_at = item
            if expires_at is not None and time.time() >= expires_at:
                self._store.pop(key, None)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        expires_at = (time.time() + ex) if ex is not None else None
        self._store[key] = (str(value), expires_at)
        return True

    async def get(self, key: str) -> str | None:
        self._purge_if_expired(key)
        item = self._store.get(key)
        return item[0] if item is not None else None

    async def exists(self, key: str) -> int:
        self._purge_if_expired(key)
        return 1 if key in self._store else 0

    async def incr(self, key: str) -> int:
        self._purge_if_expired(key)
        item = self._store.get(key)
        if item is None:
            self._store[key] = ("1", None)
            return 1
        val = int(item[0]) + 1
        self._store[key] = (str(val), item[1])
        return val

    async def expire(self, key: str, seconds: int) -> bool:
        self._purge_if_expired(key)
        item = self._store.get(key)
        if item is None:
            return False
        self._store[key] = (item[0], time.time() + seconds)
        return True

    async def ttl(self, key: str) -> int:
        self._purge_if_expired(key)
        item = self._store.get(key)
        if item is None or item[1] is None:
            return -1
        return max(int(item[1] - time.time()), 1)


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        environment="development",
        database_url="sqlite+aiosqlite:///:memory:",
        database_sync_url="sqlite:///:memory:",
        redis_url="redis://localhost:6379/15",
        jwt_secret_key="test-hs256-secret-key-at-least-32-bytes-long",
        auth_rate_limit_max_requests=5,
        auth_rate_limit_window_seconds=60,
    )


@pytest.fixture
async def async_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async SQLite session with all 11 tables created and FKs enabled."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    event.listen(engine.sync_engine, "connect", _enable_sqlite_fks)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture
async def app_client(
    test_settings: Settings, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[AsyncClient, FakeRedis], None]:
    """FastAPI test client backed by temp SQLite DB and FakeRedis."""
    monkeypatch.setenv("JWT_SECRET_KEY", test_settings.jwt_secret_key)
    from app.core.config import get_settings

    get_settings.cache_clear()

    db_file = tmp_path / "test_app.db"
    db_manager.init_async(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    assert db_manager.async_engine is not None
    event.listen(db_manager.async_engine.sync_engine, "connect", _enable_sqlite_fks)
    async with db_manager.async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    fake_redis = FakeRedis()
    redis_manager.client = fake_redis  # type: ignore[assignment]

    app = create_app(settings=test_settings, manage_lifespan_deps=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, fake_redis

    redis_manager.client = None
    await db_manager.close()
    get_settings.cache_clear()
