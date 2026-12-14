import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    BadRequestError,
    StorageError,
    StorageObjectNotFoundError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

# S3 requires every non-final multipart upload part to be at least 5 MiB.
S3_MIN_PART_SIZE = 5 * 1024 * 1024


@dataclass(slots=True)
class S3ObjectMetadata:
    """Metadata retrieved from S3/MinIO HeadObject."""

    bucket: str
    key: str
    content_length: int
    content_type: str | None
    etag: str | None


@dataclass(slots=True)
class S3UploadResult:
    """Result of streaming upload to S3/MinIO."""

    bucket: str
    key: str
    size_bytes: int
    sha256_hex: str
    etag: str | None


class S3StorageService:
    """AWS S3 / MinIO storage adapter with streaming multipart and presigned URLs."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: BaseClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client

    @property
    def bucket(self) -> str:
        return self._settings.s3_bucket

    def _get_client(self) -> BaseClient:
        if self._client is not None:
            return self._client

        addressing_style = "path" if self._settings.s3_use_path_style else "auto"
        boto_cfg = Config(
            signature_version="s3v4",
            s3={"addressing_style": addressing_style},
            retries={"max_attempts": 3, "mode": "standard"},
        )
        kwargs: dict[str, Any] = {
            "region_name": self._settings.s3_region,
            "config": boto_cfg,
        }
        if self._settings.s3_endpoint_url:
            kwargs["endpoint_url"] = self._settings.s3_endpoint_url
        if self._settings.aws_access_key_id and self._settings.aws_secret_access_key:
            kwargs["aws_access_key_id"] = self._settings.aws_access_key_id
            kwargs["aws_secret_access_key"] = self._settings.aws_secret_access_key

        self._client = boto3.client("s3", **kwargs)
        return self._client

    @staticmethod
    def _is_not_found(exc: ClientError) -> bool:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"404", "NoSuchKey", "NotFound"} or status_code == 404

    async def generate_presigned_put_url(
        self,
        *,
        key: str,
        content_type: str,
        content_length: int,
        expires_in: int | None = None,
    ) -> tuple[str, dict[str, str], int]:
        """Generate a short-lived presigned PUT URL enforcing Content-Type & Content-Length."""
        ttl = expires_in or self._settings.s3_presign_upload_expire_seconds
        params: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": key,
            "ContentType": content_type,
            "ContentLength": content_length,
        }
        headers = {
            "Content-Type": content_type,
            "Content-Length": str(content_length),
        }
        if self._settings.s3_sse_algorithm:
            params["ServerSideEncryption"] = self._settings.s3_sse_algorithm
            headers["x-amz-server-side-encryption"] = self._settings.s3_sse_algorithm

        def _presign() -> str:
            try:
                return self._get_client().generate_presigned_url(
                    "put_object",
                    Params=params,
                    ExpiresIn=ttl,
                    HttpMethod="PUT",
                )
            except (ClientError, BotoCoreError) as exc:
                logger.error("s3_presign_put_failed", key=key, error=str(exc))
                raise StorageError("Failed to generate presigned upload URL.") from exc

        url = await asyncio.to_thread(_presign)
        return url, headers, ttl

    async def generate_presigned_get_url(
        self,
        *,
        key: str,
        filename: str | None = None,
        expires_in: int | None = None,
    ) -> tuple[str, int]:
        """Generate a short-lived presigned GET URL for authorized private retrieval."""
        ttl = expires_in or self._settings.s3_presign_download_expire_seconds
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        if filename:
            safe_name = filename.replace('"', "")
            params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'

        def _presign() -> str:
            try:
                return self._get_client().generate_presigned_url(
                    "get_object",
                    Params=params,
                    ExpiresIn=ttl,
                    HttpMethod="GET",
                )
            except (ClientError, BotoCoreError) as exc:
                logger.error("s3_presign_get_failed", key=key, error=str(exc))
                raise StorageError("Failed to generate presigned download URL.") from exc

        url = await asyncio.to_thread(_presign)
        return url, ttl

    async def head_object(self, key: str) -> S3ObjectMetadata:
        """Retrieve object metadata from S3/MinIO or raise StorageObjectNotFoundError."""

        def _head() -> S3ObjectMetadata:
            try:
                resp = self._get_client().head_object(Bucket=self.bucket, Key=key)
            except ClientError as exc:
                if self._is_not_found(exc):
                    raise StorageObjectNotFoundError(
                        f"Object '{key}' does not exist in bucket '{self.bucket}'."
                    ) from exc
                logger.error("s3_head_failed", key=key, error=str(exc))
                raise StorageError("Failed to inspect object metadata.") from exc
            except BotoCoreError as exc:
                logger.error("s3_head_botocore_error", key=key, error=str(exc))
                raise StorageError("Object storage service unavailable.") from exc

            etag = resp.get("ETag")
            return S3ObjectMetadata(
                bucket=self.bucket,
                key=key,
                content_length=int(resp.get("ContentLength", 0)),
                content_type=resp.get("ContentType"),
                etag=etag.strip('"') if isinstance(etag, str) else None,
            )

        return await asyncio.to_thread(_head)

    async def object_exists(self, key: str) -> bool:
        """Check whether an object exists in S3/MinIO."""
        try:
            await self.head_object(key)
            return True
        except StorageObjectNotFoundError:
            return False

    async def read_object_range(
        self, key: str, *, start_byte: int = 0, end_byte: int = 63
    ) -> bytes:
        """Read a small byte range (e.g. header bytes for magic-byte verification)."""

        def _read_range() -> bytes:
            try:
                resp = self._get_client().get_object(
                    Bucket=self.bucket,
                    Key=key,
                    Range=f"bytes={start_byte}-{end_byte}",
                )
                body = resp["Body"]
                try:
                    return bytes(body.read())
                finally:
                    body.close()
            except ClientError as exc:
                if self._is_not_found(exc):
                    raise StorageObjectNotFoundError(
                        f"Object '{key}' does not exist in bucket '{self.bucket}'."
                    ) from exc
                logger.error("s3_read_range_failed", key=key, error=str(exc))
                raise StorageError("Failed to read object header bytes.") from exc
            except BotoCoreError as exc:
                logger.error("s3_read_range_botocore_error", key=key, error=str(exc))
                raise StorageError("Object storage service unavailable.") from exc

        return await asyncio.to_thread(_read_range)

    def download_to_file_sync(
        self,
        *,
        key: str,
        dest_path: str | Path,
        bucket: str | None = None,
        max_bytes: int | None = None,
        chunk_size: int = 65536,
    ) -> Path:
        """Stream an object from S3/MinIO to a local destination path synchronously."""
        target_bucket = bucket or self.bucket
        target_path = Path(dest_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        total_written = 0

        try:
            resp = self._get_client().get_object(Bucket=target_bucket, Key=key)
            body = resp["Body"]
            try:
                with target_path.open("wb") as fh:
                    if hasattr(body, "iter_chunks"):
                        iterator = body.iter_chunks(chunk_size=chunk_size)
                        for chunk in iterator:
                            if not chunk:
                                continue
                            total_written += len(chunk)
                            if max_bytes is not None and total_written > max_bytes:
                                raise BadRequestError(
                                    f"Downloaded object '{key}' exceeds limit "
                                    f"of {max_bytes} bytes.",
                                    code="FILE_TOO_LARGE",
                                )
                            fh.write(chunk)
                    else:
                        while True:
                            chunk = body.read(chunk_size)
                            if not chunk:
                                break
                            total_written += len(chunk)
                            if max_bytes is not None and total_written > max_bytes:
                                raise BadRequestError(
                                    f"Downloaded object '{key}' exceeds limit "
                                    f"of {max_bytes} bytes.",
                                    code="FILE_TOO_LARGE",
                                )
                            fh.write(chunk)
            finally:
                if hasattr(body, "close"):
                    body.close()
            return target_path
        except (BadRequestError, StorageObjectNotFoundError):
            target_path.unlink(missing_ok=True)
            raise
        except ClientError as exc:
            target_path.unlink(missing_ok=True)
            if self._is_not_found(exc):
                raise StorageObjectNotFoundError(
                    f"Object '{key}' does not exist in bucket '{target_bucket}'."
                ) from exc
            logger.error("s3_download_failed", bucket=target_bucket, key=key, error=str(exc))
            raise StorageError("Failed to download object from storage.") from exc
        except BotoCoreError as exc:
            target_path.unlink(missing_ok=True)
            logger.error(
                "s3_download_botocore_error", bucket=target_bucket, key=key, error=str(exc)
            )
            raise StorageError("Object storage service unavailable.") from exc
        except Exception:
            target_path.unlink(missing_ok=True)
            raise

    async def download_to_file(
        self,
        *,
        key: str,
        dest_path: str | Path,
        bucket: str | None = None,
        max_bytes: int | None = None,
    ) -> Path:
        """Async wrapper around streaming S3/MinIO object download to disk."""
        return await asyncio.to_thread(
            self.download_to_file_sync,
            key=key,
            dest_path=dest_path,
            bucket=bucket,
            max_bytes=max_bytes,
        )

    def upload_file_sync(
        self,
        *,
        key: str,
        src_path: str | Path,
        content_type: str = "application/octet-stream",
        bucket: str | None = None,
    ) -> None:
        """Upload a local file to S3/MinIO synchronously (for Celery workers)."""
        target_bucket = bucket or self.bucket
        source = Path(src_path)
        extra_args: dict[str, Any] = {"ContentType": content_type}
        if self._settings.s3_sse_algorithm:
            extra_args["ServerSideEncryption"] = self._settings.s3_sse_algorithm
        try:
            with source.open("rb") as fh:
                self._get_client().put_object(
                    Bucket=target_bucket,
                    Key=key,
                    Body=fh,
                    **extra_args,
                )
        except (ClientError, BotoCoreError) as exc:
            logger.error("s3_upload_file_failed", bucket=target_bucket, key=key, error=str(exc))
            raise StorageError("Failed to upload artifact to storage.") from exc

    def upload_bytes_sync(
        self,
        *,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        bucket: str | None = None,
    ) -> None:
        """Upload raw bytes to S3/MinIO synchronously (for generated PDF/JSON exports)."""
        target_bucket = bucket or self.bucket
        extra_args: dict[str, Any] = {"ContentType": content_type}
        if self._settings.s3_sse_algorithm:
            extra_args["ServerSideEncryption"] = self._settings.s3_sse_algorithm
        try:
            self._get_client().put_object(
                Bucket=target_bucket,
                Key=key,
                Body=data,
                **extra_args,
            )
        except (ClientError, BotoCoreError) as exc:
            logger.error("s3_upload_bytes_failed", bucket=target_bucket, key=key, error=str(exc))
            raise StorageError("Failed to upload export artifact to storage.") from exc

    def delete_object_sync(self, key: str, *, bucket: str | None = None) -> None:
        """Delete an S3/MinIO object synchronously (idempotent)."""
        target_bucket = bucket or self.bucket
        try:
            self._get_client().delete_object(Bucket=target_bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            logger.warning("s3_delete_sync_failed", bucket=target_bucket, key=key, error=str(exc))
            raise StorageError("Failed to delete object from storage.") from exc

    async def delete_object(self, key: str) -> None:
        """Delete an object from S3/MinIO (idempotent)."""

        def _delete() -> None:
            try:
                self._get_client().delete_object(Bucket=self.bucket, Key=key)
            except (ClientError, BotoCoreError) as exc:
                logger.error("s3_delete_failed", key=key, error=str(exc))
                raise StorageError("Failed to delete object from storage.") from exc

        await asyncio.to_thread(_delete)

    async def upload_stream(
        self,
        *,
        key: str,
        read_chunk: Callable[[int], Awaitable[bytes]],
        content_type: str,
        max_bytes: int | None = None,
        part_size: int | None = None,
        on_first_chunk: Callable[[bytes], None] | None = None,
    ) -> S3UploadResult:
        """Stream an async file source to S3/MinIO using bounded-memory multipart upload.

        Uses single `put_object` when total size <= part_size (>= 5 MiB) and
        `create_multipart_upload` / `upload_part` / `complete_multipart_upload` for larger
        streams, aborting cleanly on any error or size violation.
        """
        limit = max_bytes or self._settings.max_interview_upload_bytes
        chunk_target = max(
            part_size or self._settings.upload_chunk_size_bytes,
            S3_MIN_PART_SIZE,
        )

        hasher = hashlib.sha256()
        total_bytes = 0
        upload_id: str | None = None
        parts: list[dict[str, Any]] = []
        part_number = 1
        first_chunk_checked = False

        client = self._get_client()
        extra_put_args: dict[str, Any] = {"ContentType": content_type}
        if self._settings.s3_sse_algorithm:
            extra_put_args["ServerSideEncryption"] = self._settings.s3_sse_algorithm

        async def _read_exact_part() -> bytes:
            buf = bytearray()
            while len(buf) < chunk_target:
                piece = await read_chunk(min(1024 * 1024, chunk_target - len(buf)))
                if not piece:
                    break
                buf.extend(piece)
                if total_bytes + len(buf) > limit:
                    raise BadRequestError(
                        f"File exceeds maximum allowed upload size of {limit} bytes.",
                        code="FILE_TOO_LARGE",
                    )
            return bytes(buf)

        try:
            first_part = await _read_exact_part()
            if not first_part:
                raise BadRequestError("Uploaded file is empty.", code="EMPTY_FILE")

            if on_first_chunk is not None and not first_chunk_checked:
                on_first_chunk(first_part[:64])
                first_chunk_checked = True

            total_bytes += len(first_part)
            hasher.update(first_part)

            next_part = await _read_exact_part()
            if not next_part:
                # Single-request put_object (bounded <= chunk_target)
                def _put_single() -> str | None:
                    resp = client.put_object(
                        Bucket=self.bucket,
                        Key=key,
                        Body=first_part,
                        **extra_put_args,
                    )
                    etag = resp.get("ETag")
                    return etag.strip('"') if isinstance(etag, str) else None

                etag = await asyncio.to_thread(_put_single)
                return S3UploadResult(
                    bucket=self.bucket,
                    key=key,
                    size_bytes=total_bytes,
                    sha256_hex=hasher.hexdigest(),
                    etag=etag,
                )

            # Multi-part streaming upload
            def _create_mpu() -> str:
                resp = client.create_multipart_upload(
                    Bucket=self.bucket,
                    Key=key,
                    **extra_put_args,
                )
                return str(resp["UploadId"])

            upload_id = await asyncio.to_thread(_create_mpu)

            def _upload_part(num: int, data: bytes) -> dict[str, Any]:
                resp = client.upload_part(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    PartNumber=num,
                    Body=data,
                )
                return {"PartNumber": num, "ETag": resp["ETag"]}

            parts.append(await asyncio.to_thread(_upload_part, part_number, first_part))
            part_number += 1

            current: bytes = next_part
            while current:
                total_bytes += len(current)
                hasher.update(current)
                parts.append(await asyncio.to_thread(_upload_part, part_number, current))
                part_number += 1
                current = await _read_exact_part()

            def _complete_mpu() -> str | None:
                resp = client.complete_multipart_upload(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},
                )
                etag = resp.get("ETag")
                return etag.strip('"') if isinstance(etag, str) else None

            etag = await asyncio.to_thread(_complete_mpu)
            return S3UploadResult(
                bucket=self.bucket,
                key=key,
                size_bytes=total_bytes,
                sha256_hex=hasher.hexdigest(),
                etag=etag,
            )

        except (BadRequestError, StorageError):
            if upload_id is not None:
                await self._abort_multipart_safe(key=key, upload_id=upload_id)
            raise
        except (ClientError, BotoCoreError) as exc:
            if upload_id is not None:
                await self._abort_multipart_safe(key=key, upload_id=upload_id)
            logger.error("s3_upload_stream_failed", key=key, error=str(exc))
            raise StorageError("Failed to upload file to object storage.") from exc

    async def _abort_multipart_safe(self, *, key: str, upload_id: str) -> None:
        def _abort() -> None:
            try:
                self._get_client().abort_multipart_upload(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                )
            except Exception as exc:
                logger.warning(
                    "s3_abort_multipart_failed", key=key, upload_id=upload_id, error=str(exc)
                )

        await asyncio.to_thread(_abort)

    async def check_health(self) -> tuple[str, str | None]:
        """Verify bucket reachability via HeadBucket."""

        def _head_bucket() -> tuple[str, str | None]:
            try:
                self._get_client().head_bucket(Bucket=self.bucket)
                return "ok", None
            except Exception as exc:
                return "error", str(exc)

        return await asyncio.to_thread(_head_bucket)


def get_storage_service() -> S3StorageService:
    """FastAPI dependency returning an S3StorageService instance."""
    return S3StorageService()
