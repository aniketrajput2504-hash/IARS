from collections.abc import AsyncGenerator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


class DatabaseManager:
    """Manages SQLAlchemy async and sync engines and session factories."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self.async_engine: AsyncEngine | None = None
        self.async_session_factory: async_sessionmaker[AsyncSession] | None = None
        self.sync_engine: Engine | None = None
        self.sync_session_factory: sessionmaker[Session] | None = None

    def init_async(self, database_url: str | None = None) -> None:
        url = database_url or self._settings.database_url
        engine_kwargs: dict = {"echo": self._settings.db_echo}
        if not url.startswith("sqlite"):
            engine_kwargs.update(
                {
                    "pool_size": self._settings.db_pool_size,
                    "max_overflow": self._settings.db_max_overflow,
                    "pool_pre_ping": True,
                }
            )
        self.async_engine = create_async_engine(url, **engine_kwargs)
        self.async_session_factory = async_sessionmaker(
            bind=self.async_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    def init_sync(self, database_sync_url: str | None = None) -> None:
        url = database_sync_url or self._settings.database_sync_url
        engine_kwargs: dict = {"echo": self._settings.db_echo}
        if not url.startswith("sqlite"):
            engine_kwargs.update(
                {
                    "pool_size": self._settings.db_pool_size,
                    "max_overflow": self._settings.db_max_overflow,
                    "pool_pre_ping": True,
                }
            )
        self.sync_engine = create_engine(url, **engine_kwargs)
        self.sync_session_factory = sessionmaker(
            bind=self.sync_engine,
            expire_on_commit=False,
        )

    async def close(self) -> None:
        if self.async_engine is not None:
            await self.async_engine.dispose()
            self.async_engine = None
            self.async_session_factory = None
        if self.sync_engine is not None:
            self.sync_engine.dispose()
            self.sync_engine = None
            self.sync_session_factory = None

    async def check_health(self) -> tuple[str, str | None]:
        if self.async_engine is None:
            return "error", "Database engine is not initialized"
        try:
            async with self.async_engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return "ok", None
        except Exception as exc:
            return "error", str(exc)


db_manager = DatabaseManager()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    if db_manager.async_session_factory is None:
        db_manager.init_async()
    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        yield session
