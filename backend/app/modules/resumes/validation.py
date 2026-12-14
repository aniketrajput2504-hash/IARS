"""Validation helpers for resume file ingestion and S3 key generation."""

from __future__ import annotations

import io
import os
import uuid
import zipfile
from datetime import UTC, datetime

from app.core.exceptions import BadRequestError

ALLOWED_RESUME_EXTENSIONS = {".pdf", ".docx", ".txt"}

ALLOWED_RESUME_CONTENT_TYPES: dict[str, set[str]] = {
    ".pdf": {"application/pdf", "application/x-pdf", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/octet-stream",
    },
    ".txt": {"text/plain", "text/markdown", "application/octet-stream"},
}

_BINARY_DISALLOWED_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"%PDF-",
    b"PK\x03\x04",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"<!DOCTYPE",
    b"<html",
    b"<script",
    b"<svg",
    b"<?xml",
    b"#!",
)


def sanitize_resume_filename(filename: str | None) -> tuple[str, str]:
    """Validate filename against path traversal and `.pdf`/`.docx`/`.txt` allowlist."""
    if not filename or not filename.strip():
        raise BadRequestError("Resume filename is required.", code="INVALID_FILENAME")

    if "\x00" in filename or "/" in filename or "\\" in filename or ".." in filename:
        raise BadRequestError(
            "Filename contains invalid path characters.",
            code="INVALID_FILENAME",
        )

    clean_name = os.path.basename(filename.strip())
    if not clean_name or clean_name in {".", ".."}:
        raise BadRequestError("Resume filename is invalid.", code="INVALID_FILENAME")

    ext = os.path.splitext(clean_name)[1].lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise BadRequestError(
            f"Unsupported resume file type '{ext}'. Allowed: {sorted(ALLOWED_RESUME_EXTENSIONS)}",
            code="INVALID_FILE_TYPE",
        )
    return clean_name, ext


def validate_resume_content_type(content_type: str | None, ext: str) -> str:
    """Validate and normalize MIME content-type for the declared resume extension."""
    normalized = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    allowed = ALLOWED_RESUME_CONTENT_TYPES.get(ext, set())
    if normalized not in allowed:
        raise BadRequestError(
            f"Content-Type '{normalized}' is not valid for '{ext}' resumes.",
            code="INVALID_CONTENT_TYPE",
        )
    return normalized


def validate_resume_magic_bytes(header: bytes, ext: str) -> None:
    """Verify leading file bytes match the declared resume format signature."""
    if not header:
        raise BadRequestError("Uploaded resume file is empty.", code="EMPTY_FILE")

    if ext == ".pdf":
        if not header[:16].lstrip().startswith(b"%PDF-"):
            raise BadRequestError(
                "Uploaded file bytes do not match expected PDF signature.",
                code="INVALID_RESUME_SIGNATURE",
            )
        return

    if ext == ".docx":
        if not header.startswith(b"PK\x03\x04"):
            raise BadRequestError(
                "Uploaded file bytes do not match expected DOCX archive signature.",
                code="INVALID_RESUME_SIGNATURE",
            )
        return

    if ext == ".txt":
        if b"\x00" in header:
            raise BadRequestError(
                "Binary null bytes are not permitted in plain-text resumes.",
                code="INVALID_RESUME_SIGNATURE",
            )
        stripped = header.lstrip()
        for bad in _BINARY_DISALLOWED_PREFIXES:
            if header.startswith(bad) or stripped.lower().startswith(bad.lower()):
                raise BadRequestError(
                    "Uploaded text resume contains a disallowed binary or markup signature.",
                    code="INVALID_RESUME_SIGNATURE",
                )


def verify_docx_archive(
    data: bytes,
    *,
    max_uncompressed_bytes: int = 25 * 1024 * 1024,
    max_entries: int = 256,
) -> None:
    """Validate DOCX OOXML ZIP container integrity and defend against ZIP bombs."""
    try:
        with zipfile.ZipFile(io.BytesIO(data), mode="r") as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                raise BadRequestError(
                    "DOCX archive contains too many internal entries.",
                    code="INVALID_RESUME_CONTENT",
                )
            total_uncompressed = 0
            names: set[str] = set()
            for info in infos:
                if info.file_size < 0 or ".." in info.filename:
                    raise BadRequestError(
                        "DOCX archive contains unsafe member metadata.",
                        code="INVALID_RESUME_CONTENT",
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > max_uncompressed_bytes:
                    raise BadRequestError(
                        "DOCX archive exceeds maximum safe uncompressed size.",
                        code="FILE_TOO_LARGE",
                    )
                names.add(info.filename)
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise BadRequestError(
                    "Uploaded ZIP archive is not a valid Word (.docx) document.",
                    code="INVALID_RESUME_CONTENT",
                )
    except zipfile.BadZipFile as exc:
        raise BadRequestError(
            "Uploaded DOCX file is corrupted or not a valid OOXML archive.",
            code="INVALID_RESUME_CONTENT",
        ) from exc


def build_resume_s3_key(
    user_id: uuid.UUID,
    resume_id: uuid.UUID,
    ext: str,
    *,
    now: datetime | None = None,
) -> str:
    """Construct partitioned private S3 key: `resumes/{yyyy}/{mm}/{user_id}/{resume_id}{ext}`."""
    ts = now or datetime.now(UTC)
    return f"resumes/{ts:%Y}/{ts:%m}/{user_id}/{resume_id}{ext}"
