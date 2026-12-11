import os

import pytest
from app.core.config import Settings
from app.shared.storage.s3_client import S3StorageService


@pytest.mark.minio
async def test_live_minio_upload_head_presign_and_delete() -> None:
    """Live MinIO integration check (runs when TEST_MINIO_ENDPOINT is set)."""
    endpoint = os.getenv("TEST_MINIO_ENDPOINT")
    if not endpoint:
        pytest.skip("TEST_MINIO_ENDPOINT not set; live MinIO verification pending.")

    settings = Settings(
        _env_file=None,
        s3_bucket=os.getenv("TEST_S3_BUCKET", "iars-dev-media"),
        s3_endpoint_url=endpoint,
        aws_access_key_id=os.getenv("TEST_AWS_ACCESS_KEY_ID", "minioadmin"),
        aws_secret_access_key=os.getenv("TEST_AWS_SECRET_ACCESS_KEY", "minioadmin"),
        s3_use_path_style=True,
    )
    storage = S3StorageService(settings=settings)
    key = "tests/live_minio_smoke.mp3"
    payload = b"ID3\x03\x00\x00\x00\x00\x00\x00"

    async def _read_once(size: int) -> bytes:
        nonlocal payload
        chunk, payload = payload[:size], payload[size:]
        return chunk

    await storage.upload_stream(
        key=key, read_chunk=_read_once, content_type="audio/mpeg"
    )
    meta = await storage.head_object(key)
    assert meta.content_length == 10
    url, ttl = await storage.generate_presigned_get_url(key=key)
    assert "X-Amz-Signature" in url and ttl == 300
    await storage.delete_object(key)
    assert await storage.object_exists(key) is False
