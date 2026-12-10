"""Preliminary test fixtures using SQLite (with FK enforcement) and mocked Redis.

NOTE: SQLite verification is preliminary only and does NOT substitute for
live PostgreSQL 16 + Redis 7 integration testing (e.g. JSONB GIN indexes,
partial WHERE indexes, case-insensitive lower(email) expression index, and
psycopg/asyncpg driver behavior).
"""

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


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        environment="development",
        database_url="sqlite+aiosqlite:///:memory:",
        database_sync_url="sqlite:///:memory:",
        redis_url="redis://localhost:6379/15",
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
    test_settings: Settings, tmp_path
) -> AsyncGenerator[tuple[AsyncClient, AsyncMock], None]:
    """FastAPI test client backed by temp SQLite DB and mocked Redis."""
    db_file = tmp_path / "test_health.db"
    db_manager.init_async(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    assert db_manager.async_engine is not None
    async with db_manager.async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)
    redis_manager.client = mock_redis

    app = create_app(settings=test_settings, manage_lifespan_deps=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, mock_redis

    redis_manager.client = None
    await db_manager.close()
