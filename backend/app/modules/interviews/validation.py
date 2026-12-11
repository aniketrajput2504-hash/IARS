import os
import uuid
from datetime import UTC, datetime

from app.core.exceptions import BadRequestError

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".avi"}
ALLOWED_MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS

ALLOWED_CONTENT_TYPES_BY_EXT: dict[str, set[str]] = {
    ".mp3": {"audio/mpeg", "audio/mp3", "application/octet-stream"},
    ".wav": {"audio/wav", "audio/x-wav", "audio/wave", "application/octet-stream"},
    ".m4a": {"audio/mp4", "audio/x-m4a", "audio/aac", "application/octet-stream"},
    ".ogg": {"audio/ogg", "application/ogg", "application/octet-stream"},
    ".flac": {"audio/flac", "audio/x-flac", "application/octet-stream"},
    ".mp4": {"video/mp4", "application/mp4", "application/octet-stream"},
    ".webm": {"video/webm", "audio/webm", "application/octet-stream"},
    ".mov": {"video/quicktime", "application/octet-stream"},
    ".avi": {"video/x-msvideo", "video/avi", "application/octet-stream"},
}

_DISALLOWED_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"%PDF-",
    b"PK\x03\x04",
    b"#!",
    b"<!DOCTYPE",
    b"<html",
    b"<svg",
)


def sanitize_upload_filename(filename: str | None) -> tuple[str, str, str]:
    """Validate filename against path traversal and extension allowlist.

    Returns (clean_filename, lowercase_ext, media_type).
    """
    if not filename or not filename.strip():
        raise BadRequestError("Filename is required.", code="INVALID_FILENAME")

    if "\x00" in filename or "/" in filename or "\\" in filename or ".." in filename:
        raise BadRequestError(
            "Filename contains invalid path characters.",
            code="INVALID_FILENAME",
        )

    clean_name = os.path.basename(filename.strip())
    if not clean_name or clean_name in {".", ".."}:
        raise BadRequestError("Filename is invalid.", code="INVALID_FILENAME")

    ext = os.path.splitext(clean_name)[1].lower()
    if ext not in ALLOWED_MEDIA_EXTENSIONS:
        raise BadRequestError(
            f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_MEDIA_EXTENSIONS)}",
            code="INVALID_FILE_TYPE",
        )

    media_type = "video" if ext in VIDEO_EXTENSIONS else "audio"
    return clean_name, ext, media_type


def validate_content_type(content_type: str | None, ext: str) -> str:
    """Validate and normalize MIME content-type for the declared file extension."""
    normalized = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    allowed = ALLOWED_CONTENT_TYPES_BY_EXT.get(ext, set())
    if normalized not in allowed:
        raise BadRequestError(
            f"Content-Type '{normalized}' is not valid for '{ext}' media.",
            code="INVALID_CONTENT_TYPE",
        )
    return normalized


def validate_file_size(file_size_bytes: int, max_bytes: int) -> None:
    """Ensure declared or measured file size is within configured limits."""
    if file_size_bytes <= 0:
        raise BadRequestError("File size must be greater than zero.", code="EMPTY_FILE")
    if file_size_bytes > max_bytes:
        raise BadRequestError(
            f"File size ({file_size_bytes} bytes) exceeds maximum limit of {max_bytes} bytes.",
            code="FILE_TOO_LARGE",
        )


def validate_magic_bytes(header: bytes, ext: str) -> None:
    """Verify leading file bytes match the declared audio/video container signature."""
    if not header:
        raise BadRequestError("Uploaded media file is empty.", code="EMPTY_FILE")

    stripped = header.lstrip()
    for bad in _DISALLOWED_PREFIXES:
        if header.startswith(bad) or stripped.lower().startswith(bad.lower()):
            raise BadRequestError(
                "Uploaded file signature is disallowed.",
                code="INVALID_MEDIA_SIGNATURE",
            )

    matched = False
    if ext == ".wav":
        matched = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    elif ext == ".avi":
        matched = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "
    elif ext == ".mp3":
        matched = header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
        )
    elif ext == ".ogg":
        matched = header.startswith(b"OggS")
    elif ext == ".flac":
        matched = header.startswith(b"fLaC")
    elif ext == ".webm":
        matched = header.startswith(b"\x1a\x45\xdf\xa3")
    elif ext in {".mp4", ".m4a", ".mov"}:
        matched = len(header) >= 12 and (
            header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
        )

    if not matched:
        raise BadRequestError(
            f"Uploaded file bytes do not match expected '{ext}' media signature.",
            code="INVALID_MEDIA_SIGNATURE",
        )


def build_interview_s3_key(
    interview_id: uuid.UUID, session_id: uuid.UUID, ext: str
) -> str:
    """Construct a server-controlled partitioned S3 key for raw interview media."""
    now = datetime.now(UTC)
    return f"interviews/{now:%Y}/{now:%m}/{interview_id}/raw/{session_id}{ext}"
