"""Preliminary test fixtures using SQLite (with FK enforcement), FakeRedis, and FakeS3.

NOTE: SQLite, FakeRedis, and FakeS3 verification are preliminary only and do NOT
substitute for live PostgreSQL 16 + Redis 7 + MinIO/S3 integration testing.
"""

import hashlib
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.core.config import Settings
from app.core.database import db_manager
from app.core.redis import redis_manager
from app.main import create_app
from app.modules import models_registry  # noqa: F401
from app.shared.base_model import Base
from app.shared.storage.s3_client import S3StorageService, get_storage_service
from botocore.exceptions import ClientError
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


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, amt: int | None = None) -> bytes:
        if amt is None or amt < 0:
            chunk = self._data[self._pos :]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos : self._pos + amt]
        self._pos += len(chunk)
        return chunk

    def iter_chunks(self, chunk_size: int = 1024):
        while self._pos < len(self._data):
            yield self.read(chunk_size)

    def close(self) -> None:
        return None


class FakeBotoS3Client:
    """In-memory boto3 S3 client stub for preliminary storage & upload testing."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str, str]] = {}
        self.multiparts: dict[str, tuple[str, str, str, dict[int, bytes]]] = {}
        self.aborted_uploads: list[str] = []
        self.fail_presign_put = False
        self.fail_delete = False

    def head_bucket(self, Bucket: str) -> dict[str, Any]:
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def generate_presigned_url(
        self,
        ClientMethod: str,
        Params: dict[str, Any],
        ExpiresIn: int,
        HttpMethod: str,
    ) -> str:
        if ClientMethod == "put_object" and self.fail_presign_put:
            raise ClientError(
                {"Error": {"Code": "InternalError", "Message": "S3 presign failure"}},
                "PutObject",
            )
        bucket = Params["Bucket"]
        key = Params["Key"]
        return (
            f"https://fake-s3.local/{bucket}/{key}"
            f"?method={HttpMethod}&expires={ExpiresIn}"
        )

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: Any,
        ContentType: str = "application/octet-stream",
        **_: Any,
    ) -> dict[str, Any]:
        payload = Body.read() if hasattr(Body, "read") else bytes(Body)
        etag = hashlib.md5(payload).hexdigest()
        self.objects[(Bucket, Key)] = (payload, ContentType, etag)
        return {"ETag": f'"{etag}"'}

    def create_multipart_upload(
        self, Bucket: str, Key: str, ContentType: str = "application/octet-stream", **_
    ) -> dict[str, Any]:
        upload_id = str(uuid.uuid4())
        self.multiparts[upload_id] = (Bucket, Key, ContentType, {})
        return {"UploadId": upload_id}

    def upload_part(
        self, Bucket: str, Key: str, UploadId: str, PartNumber: int, Body: bytes
    ) -> dict[str, Any]:
        _, _, _, parts = self.multiparts[UploadId]
        parts[PartNumber] = bytes(Body)
        etag = hashlib.md5(Body).hexdigest()
        return {"ETag": f'"{etag}"'}

    def complete_multipart_upload(
        self, Bucket: str, Key: str, UploadId: str, MultipartUpload: dict[str, Any]
    ) -> dict[str, Any]:
        bucket, key, content_type, parts = self.multiparts.pop(UploadId)
        combined = b"".join(parts[p["PartNumber"]] for p in MultipartUpload["Parts"])
        etag = hashlib.md5(combined).hexdigest()
        self.objects[(bucket, key)] = (combined, content_type, etag)
        return {"ETag": f'"{etag}"'}

    def abort_multipart_upload(self, Bucket: str, Key: str, UploadId: str) -> dict[str, Any]:
        self.multiparts.pop(UploadId, None)
        self.aborted_uploads.append(UploadId)
        return {}

    def get_paginator(self, operation_name: str):
        assert operation_name == "list_objects_v2"
        objects = self.objects

        class _Paginator:
            def paginate(self, Bucket: str, Prefix: str = ""):
                keys = [
                    {"Key": k}
                    for (b, k) in list(objects.keys())
                    if b == Bucket and k.startswith(Prefix)
                ]
                yield {"Contents": keys}

        return _Paginator()

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise ClientError(
                {
                    "Error": {"Code": "404", "Message": "Not Found"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "HeadObject",
            )
        data, content_type, etag = item
        return {
            "ContentLength": len(data),
            "ContentType": content_type,
            "ETag": f'"{etag}"',
        }

    def get_object(
        self, Bucket: str, Key: str, Range: str | None = None
    ) -> dict[str, Any]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise ClientError(
                {
                    "Error": {"Code": "NoSuchKey", "Message": "Not Found"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "GetObject",
            )
        data, content_type, _ = item
        if Range and Range.startswith("bytes="):
            start_s, end_s = Range[6:].split("-", 1)
            start = int(start_s)
            end = int(end_s) + 1
            data = data[start:end]
        return {"Body": _FakeBody(data), "ContentType": content_type}

    def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if self.fail_delete:
            raise ClientError(
                {"Error": {"Code": "InternalError", "Message": "Delete failed"}},
                "DeleteObject",
            )
        self.objects.pop((Bucket, Key), None)
        return {}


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
        s3_bucket="iars-test-media",
        max_interview_upload_bytes=10 * 1024 * 1024,
    )


@pytest.fixture
def fake_s3_client() -> FakeBotoS3Client:
    return FakeBotoS3Client()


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
    test_settings: Settings,
    fake_s3_client: FakeBotoS3Client,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[AsyncClient, FakeRedis], None]:
    """FastAPI test client backed by temp SQLite DB, FakeRedis, and FakeS3."""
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

    fake_storage = S3StorageService(settings=test_settings, client=fake_s3_client)

    app = create_app(settings=test_settings, manage_lifespan_deps=False)
    app.state.fake_s3_client = fake_s3_client
    app.dependency_overrides[get_storage_service] = lambda: fake_storage

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, fake_redis

    app.dependency_overrides.clear()
    redis_manager.client = None
    await db_manager.close()
    get_settings.cache_clear()
