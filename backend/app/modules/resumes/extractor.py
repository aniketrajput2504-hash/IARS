"""Safe, size- and page-bounded text extraction for PDF, DOCX, and TXT resumes."""

from __future__ import annotations

import asyncio
import io

import docx
import pdfplumber

from app.core.exceptions import BadRequestError
from app.modules.resumes.validation import validate_resume_magic_bytes, verify_docx_archive


def _extract_pdf_text(data: bytes, *, max_pages: int, max_chars: int) -> str:
    chunks: list[str] = []
    collected_chars = 0
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for idx, page in enumerate(pdf.pages):
                if idx >= max_pages:
                    break
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(page_text)
                    collected_chars += len(page_text) + 1
                    if collected_chars >= max_chars:
                        break
    except BadRequestError:
        raise
    except Exception as exc:
        raise BadRequestError(
            "Unable to parse PDF resume content; file may be corrupted or encrypted.",
            code="RESUME_PARSE_ERROR",
        ) from exc
    return "\n".join(chunks)


def _extract_docx_text(data: bytes, *, max_chars: int) -> str:
    verify_docx_archive(data)
    try:
        document = docx.Document(io.BytesIO(data))
        parts: list[str] = []
        collected = 0
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()
            if text:
                parts.append(text)
                collected += len(text) + 1
                if collected >= max_chars:
                    break
        if collected < max_chars:
            for table in document.tables:
                for row in table.rows:
                    row_vals = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if row_vals:
                        line = " | ".join(row_vals)
                        parts.append(line)
                        collected += len(line) + 1
                        if collected >= max_chars:
                            break
                if collected >= max_chars:
                    break
    except BadRequestError:
        raise
    except Exception as exc:
        raise BadRequestError(
            "Unable to parse DOCX resume content; file may be corrupted.",
            code="RESUME_PARSE_ERROR",
        ) from exc
    return "\n".join(parts)


def _extract_txt_text(data: bytes) -> str:
    if b"\x00" in data:
        raise BadRequestError(
            "Plain-text resume cannot contain binary null bytes.",
            code="INVALID_RESUME_CONTENT",
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            decoded = data.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise BadRequestError(
                "Plain-text resume must use UTF-8 or standard Western text encoding.",
                code="RESUME_PARSE_ERROR",
            ) from exc
        printable = sum(1 for ch in decoded if ch.isprintable() or ch in "\r\n\t")
        if decoded and (printable / len(decoded)) < 0.85:
            raise BadRequestError(
                "Uploaded TXT file appears to contain non-text binary data.",
                code="INVALID_RESUME_CONTENT",
            ) from None
        return decoded


def extract_resume_text(
    data: bytes,
    ext: str,
    *,
    max_pages: int = 20,
    max_chars: int = 30000,
) -> str:
    """Synchronously validate content and extract bounded plain text from resume bytes."""
    validate_resume_magic_bytes(data[:64], ext)

    if ext == ".pdf":
        raw = _extract_pdf_text(data, max_pages=max_pages, max_chars=max_chars)
    elif ext == ".docx":
        raw = _extract_docx_text(data, max_chars=max_chars)
    elif ext == ".txt":
        raw = _extract_txt_text(data)
    else:
        raise BadRequestError(
            f"Unsupported resume file extension '{ext}'.",
            code="INVALID_FILE_TYPE",
        )

    cleaned = raw.strip()[:max_chars]
    if not cleaned:
        raise BadRequestError(
            "Could not extract readable text from the uploaded resume.",
            code="EMPTY_RESUME_TEXT",
        )
    return cleaned


async def extract_resume_text_async(
    data: bytes,
    ext: str,
    *,
    max_pages: int = 20,
    max_chars: int = 30000,
) -> str:
    """Offload CPU-bound PDF/DOCX extraction to a worker thread."""
    return await asyncio.to_thread(
        extract_resume_text,
        data,
        ext,
        max_pages=max_pages,
        max_chars=max_chars,
    )
