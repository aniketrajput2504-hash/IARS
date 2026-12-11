import io

import pytest
from app.core.config import Settings
from app.core.exceptions import (
    BadRequestError,
    StorageError,
    StorageObjectNotFoundError,
)
from app.modules.interviews.validation import (
    sanitize_upload_filename,
    validate_content_type,
    validate_file_size,
    validate_magic_bytes,
)
from app.shared.storage.s3_client import S3_MIN_PART_SIZE, S3StorageService
from tests.conftest import FakeBotoS3Client


def test_filename_sanitization_and_traversal_blocked() -> None:
    clean, ext, media_type = sanitize_upload_filename("Interview_01.mp4")
    assert clean == "Interview_01.mp4"
    assert ext == ".mp4"
    assert media_type == "video"

    for bad_name in ["../evil.mp3", "sub/dir/audio.wav", "C:\\bad.mp3", "bad\x00.mp3", ""]:
        with pytest.raises(BadRequestError):
            sanitize_upload_filename(bad_name)

    with pytest.raises(BadRequestError) as exc_ext:
        sanitize_upload_filename("malware.exe")
    assert exc_ext.value.code == "INVALID_FILE_TYPE"


def test_content_type_and_magic_bytes_validation() -> None:
    assert validate_content_type("audio/mpeg; charset=utf-8", ".mp3") == "audio/mpeg"
    with pytest.raises(BadRequestError):
        validate_content_type("application/pdf", ".mp3")

    validate_magic_bytes(b"ID3\x03\x00\x00\x00", ".mp3")
    validate_magic_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ", ".wav")
    validate_magic_bytes(b"\x00\x00\x00\x20ftypisom\x00\x00", ".mp4")

    with pytest.raises(BadRequestError) as exc_sig:
        validate_magic_bytes(b"%PDF-1.7\n...", ".mp4")
    assert exc_sig.value.code == "INVALID_MEDIA_SIGNATURE"

    with pytest.raises(BadRequestError):
        validate_magic_bytes(b"MZ\x90\x00", ".mp3")


def test_file_size_limits() -> None:
    validate_file_size(1024, 2048)
    with pytest.raises(BadRequestError):
        validate_file_size(0, 2048)
    with pytest.raises(BadRequestError) as exc_big:
        validate_file_size(4096, 2048)
    assert exc_big.value.code == "FILE_TOO_LARGE"


async def test_s3_storage_single_and_multipart_streaming(
    test_settings: Settings, fake_s3_client: FakeBotoS3Client
) -> None:
    storage = S3StorageService(settings=test_settings, client=fake_s3_client)

    # Single-part upload
    small_stream = io.BytesIO(b"ID3\x03\x00" + b"a" * 1024)

    async def _read_small(n: int) -> bytes:
        return small_stream.read(n)

    res1 = await storage.upload_stream(
        key="interviews/test/small.mp3",
        read_chunk=_read_small,
        content_type="audio/mpeg",
    )
    assert res1.size_bytes == 1029
    assert await storage.object_exists("interviews/test/small.mp3") is True
    meta = await storage.head_object("interviews/test/small.mp3")
    assert meta.content_length == 1029
    assert (await storage.read_object_range("interviews/test/small.mp3", end_byte=2)) == b"ID3"

    # Multipart upload (> 5 MiB)
    payload = b"ID3\x03\x00" + b"b" * (S3_MIN_PART_SIZE + 512)
    large_stream = io.BytesIO(payload)

    async def _read_large(n: int) -> bytes:
        return large_stream.read(n)

    res2 = await storage.upload_stream(
        key="interviews/test/large.mp3",
        read_chunk=_read_large,
        content_type="audio/mpeg",
        max_bytes=S3_MIN_PART_SIZE + 4096,
    )
    assert res2.size_bytes == len(payload)
    assert (test_settings.s3_bucket, "interviews/test/large.mp3") in fake_s3_client.objects

    # Oversize multipart aborts cleanly
    too_big_stream = io.BytesIO(b"ID3\x03\x00" + b"c" * (S3_MIN_PART_SIZE + 5000))

    async def _read_big(n: int) -> bytes:
        return too_big_stream.read(n)

    with pytest.raises(BadRequestError) as exc_big:
        await storage.upload_stream(
            key="interviews/test/toobig.mp3",
            read_chunk=_read_big,
            content_type="audio/mpeg",
            max_bytes=S3_MIN_PART_SIZE + 1024,
        )
    assert exc_big.value.code == "FILE_TOO_LARGE"
    assert "interviews/test/toobig.mp3" not in [k for _, k in fake_s3_client.objects]


async def test_s3_storage_error_handling_and_presign(
    test_settings: Settings, fake_s3_client: FakeBotoS3Client
) -> None:
    storage = S3StorageService(settings=test_settings, client=fake_s3_client)

    with pytest.raises(StorageObjectNotFoundError):
        await storage.head_object("missing/key.mp3")

    fake_s3_client.fail_presign_put = True
    with pytest.raises(StorageError):
        await storage.generate_presigned_put_url(
            key="k.mp3", content_type="audio/mpeg", content_length=100
        )

    fake_s3_client.fail_presign_put = False
    put_url, headers, ttl = await storage.generate_presigned_put_url(
        key="k.mp3", content_type="audio/mpeg", content_length=100
    )
    assert "fake-s3.local" in put_url
    assert headers["Content-Type"] == "audio/mpeg"
    assert ttl == 900

    get_url, dl_ttl = await storage.generate_presigned_get_url(
        key="k.mp3", filename="interview.mp3"
    )
    assert "method=GET" in get_url
    assert dl_ttl == 300
