"""P5-T2: Groq Whisper transcription with chunk offset alignment and overlap deduplication."""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    Groq,
    RateLimitError,
)

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import (
    PermanentTaskError,
    TranscriptionPort,
    TransientTaskError,
)
from app.modules.ai_pipeline.media import (
    AudioChunk,
    MediaProcessorService,
    load_prepared_manifest,
)

logger = get_logger(__name__)

_WORD_CLEAN_RE = re.compile(r"[^\w']+", re.UNICODE)


class GroqClientProtocol(Protocol):
    """Minimal protocol satisfied by `groq.Groq` and unit-test stubs."""

    @property
    def audio(self) -> Any: ...

    @property
    def models(self) -> Any: ...


@dataclass(slots=True)
class TranscriptionResult:
    """Structured transcription output stored in `transcripts` and used downstream."""

    full_text: str
    segments: list[dict[str, Any]] = field(default_factory=list)
    language: str = "unknown"
    provider: str = "groq"
    model_name: str = "whisper-large-v3"
    word_count: int = 0
    duration_seconds: float = 0.0
    is_silent: bool = False
    latency_ms: int = 0
    chunk_count: int = 1


def _normalize_word(token: str) -> str:
    return _WORD_CLEAN_RE.sub("", token.lower())


def _trim_leading_overlap_words(existing_text: str, next_text: str, max_words: int = 12) -> str:
    """Strip leading words of `next_text` that duplicate the tail of `existing_text`."""
    next_tokens = next_text.strip().split()
    prev_tokens = existing_text.strip().split()
    if not existing_text or not next_tokens or not prev_tokens:
        return next_text.strip()

    prev_tail = prev_tokens[-max_words:]
    norm_prev = [_normalize_word(t) for t in prev_tail]
    norm_next = [_normalize_word(t) for t in next_tokens[:max_words]]

    max_k = min(len(norm_prev), len(norm_next))
    overlap_len = 0
    for k in range(max_k, 0, -1):
        if norm_prev[-k:] == norm_next[:k] and any(norm_next[:k]):
            overlap_len = k
            break

    return " ".join(next_tokens[overlap_len:]).strip()


def _extract_verbose_fields(
    response: Any,
) -> tuple[str, list[dict[str, Any]], str | None, float | None]:
    """Normalize Groq verbose_json response into `(text, segments, language, duration)`."""
    if isinstance(response, str):
        return response.strip(), [], None, None

    if hasattr(response, "model_dump"):
        data = response.model_dump()
    elif isinstance(response, dict):
        data = response
    else:
        data = {
            "text": getattr(response, "text", ""),
            "segments": getattr(response, "segments", []) or [],
            "language": getattr(response, "language", None),
            "duration": getattr(response, "duration", None),
        }

    text = str(data.get("text") or "").strip()
    language = str(data.get("language")).strip() if data.get("language") else None
    duration: float | None = None
    if data.get("duration") is not None:
        try:
            duration = float(data["duration"])
        except (TypeError, ValueError):
            duration = None

    raw_segments = data.get("segments") or []
    segments: list[dict[str, Any]] = []
    for raw in raw_segments:
        if hasattr(raw, "model_dump"):
            seg = raw.model_dump()
        elif isinstance(raw, dict):
            seg = dict(raw)
        else:
            seg = {
                "start": getattr(raw, "start", None),
                "end": getattr(raw, "end", None),
                "text": getattr(raw, "text", ""),
            }
        seg_text = str(seg.get("text") or "").strip()
        if not seg_text:
            continue
        start_val = seg.get("start")
        end_val = seg.get("end")
        cleaned: dict[str, Any] = {"text": seg_text}
        if start_val is not None and end_val is not None:
            cleaned["start"] = float(start_val)
            cleaned["end"] = float(end_val)
        segments.append(cleaned)

    return text, segments, language, duration


def merge_chunk_transcripts(
    chunk_outputs: list[tuple[AudioChunk, str, list[dict[str, Any]]]],
) -> tuple[str, list[dict[str, Any]]]:
    """Reassemble chunk transcripts with shifted timestamps and overlap deduplication."""
    merged_segments: list[dict[str, Any]] = []
    merged_texts: list[str] = []

    for chunk, chunk_text, chunk_segments in chunk_outputs:
        overlap = max(chunk.overlap_before_seconds, 0.0)
        boundary_ts = chunk.start_seconds + (overlap * 0.5)

        if chunk_segments:
            for seg in chunk_segments:
                seg_text = str(seg.get("text") or "").strip()
                if not seg_text:
                    continue

                if "start" in seg and "end" in seg:
                    shifted_start = round(float(seg["start"]) + chunk.start_seconds, 3)
                    shifted_end = round(float(seg["end"]) + chunk.start_seconds, 3)
                    if shifted_end < shifted_start:
                        shifted_end = shifted_start

                    # For overlapped chunks, discard segments strictly inside the first half
                    # of the overlap window so boundary words remain covered once.
                    if chunk.index > 0 and overlap > 0.0 and shifted_end <= boundary_ts:
                        continue
                    if (
                        merged_segments
                        and "end" in merged_segments[-1]
                        and shifted_start < float(merged_segments[-1]["end"])
                    ):
                        deduped = _trim_leading_overlap_words(
                            " ".join(merged_texts),
                            seg_text,
                        )
                        if not deduped:
                            continue
                        seg_text = deduped
                        shifted_start = max(shifted_start, float(merged_segments[-1]["end"]))
                        if shifted_end < shifted_start:
                            shifted_end = shifted_start

                    merged_segments.append(
                        {
                            "start": shifted_start,
                            "end": shifted_end,
                            "text": seg_text,
                        }
                    )
                    merged_texts.append(seg_text)
                else:
                    # Never fabricate timestamps when provider did not return segment timestamps.
                    deduped = (
                        _trim_leading_overlap_words(" ".join(merged_texts), seg_text)
                        if chunk.index > 0
                        else seg_text
                    )
                    if deduped:
                        merged_segments.append({"text": deduped})
                        merged_texts.append(deduped)
        elif chunk_text:
            deduped_chunk = (
                _trim_leading_overlap_words(" ".join(merged_texts), chunk_text)
                if chunk.index > 0
                else chunk_text
            )
            if deduped_chunk:
                merged_texts.append(deduped_chunk)

    if merged_segments:
        merged_segments.sort(key=lambda s: (float(s.get("start", float("inf"))),))

    full_text = " ".join(part for part in merged_texts if part).strip()
    return full_text, merged_segments


class GroqWhisperTranscriptionService(TranscriptionPort):
    """Groq Whisper (`whisper-large-v3`) transcription adapter with chunking & retries."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: GroqClientProtocol | None = None,
        media_processor: MediaProcessorService | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._media_processor = media_processor
        self._sleep = sleep_fn
        self.last_result: TranscriptionResult | None = None

    def _get_client(self) -> GroqClientProtocol:
        if self._client is not None:
            return self._client
        if not self._settings.groq_api_key.strip():
            raise PermanentTaskError("GROQ_API_KEY is required for Whisper transcription.")
        self._client = Groq(
            api_key=self._settings.groq_api_key,
            timeout=self._settings.whisper_timeout_seconds,
            max_retries=0,
        )
        return self._client

    def verify_model_available(self) -> bool:
        """Confirm configured Whisper model exists cleanly on Groq before live execution."""
        client = self._get_client()
        try:
            client.models.retrieve(self._settings.whisper_model)
            return True
        except (RateLimitError, APITimeoutError, APIConnectionError, TimeoutError) as exc:
            raise TransientTaskError("Transient error verifying Groq Whisper model.") from exc
        except APIStatusError as exc:
            status_code = getattr(exc, "status_code", 0)
            if status_code == 429 or status_code >= 500:
                raise TransientTaskError("Groq service temporarily unavailable.") from exc
            raise PermanentTaskError(
                f"Configured Whisper model '{self._settings.whisper_model}' is unavailable."
            ) from exc

    def _transcribe_single_chunk(
        self, chunk_path: Path
    ) -> tuple[str, list[dict[str, Any]], str | None, float | None]:
        size_bytes = chunk_path.stat().st_size
        if size_bytes > self._settings.whisper_max_chunk_bytes:
            raise PermanentTaskError(
                f"Audio chunk '{chunk_path.name}' ({size_bytes} bytes) exceeds configured limit."
            )

        client = self._get_client()
        max_attempts = max(self._settings.whisper_max_retries, 0) + 1
        last_exc: Exception | None = None

        for attempt in range(max_attempts):
            try:
                with chunk_path.open("rb") as audio_fh:
                    response = client.audio.transcriptions.create(
                        model=self._settings.whisper_model,
                        file=audio_fh,
                        response_format="verbose_json",
                        timestamp_granularities=["segment"],
                        timeout=self._settings.whisper_timeout_seconds,
                    )
                return _extract_verbose_fields(response)
            except (RateLimitError, APITimeoutError, APIConnectionError, TimeoutError) as exc:
                last_exc = exc
            except APIStatusError as exc:
                status_code = getattr(exc, "status_code", 0)
                if status_code == 429 or status_code >= 500:
                    last_exc = exc
                else:
                    raise PermanentTaskError(
                        f"Groq Whisper rejected request (HTTP {status_code})."
                    ) from exc
            except APIError as exc:
                last_exc = exc
            except ValueError as exc:
                raise PermanentTaskError(f"Invalid transcription response: {exc}") from exc

            if attempt < max_attempts - 1:
                backoff = min(2.0 ** attempt, 30.0) + random.uniform(0.0, 0.25)
                self._sleep(backoff)

        raise TransientTaskError(
            f"Groq Whisper transcription failed after {max_attempts} attempts."
        ) from last_exc

    def transcribe_detailed(self, *, audio_path: str) -> TranscriptionResult:
        """Transcribe audio (or pre-chunked manifest) into canonical TranscriptionResult."""
        started = time.perf_counter()
        audio_p = Path(audio_path)
        if not audio_p.is_file():
            raise PermanentTaskError(f"Audio file '{audio_path}' does not exist.")

        manifest = load_prepared_manifest(audio_p)
        if manifest is not None and manifest.chunks:
            chunks = manifest.chunks
            duration_seconds = manifest.duration_seconds
        else:
            size_bytes = audio_p.stat().st_size
            processor = self._media_processor or MediaProcessorService(settings=self._settings)
            meta = processor.validate_and_probe(audio_p)
            duration_seconds = meta.duration_seconds
            if size_bytes > self._settings.whisper_max_chunk_bytes:
                chunks = processor.split_audio_chunks(
                    audio_path=audio_p,
                    duration_seconds=duration_seconds,
                    work_dir=audio_p.parent,
                )
            else:
                chunks = [
                    AudioChunk(
                        index=0,
                        file_path=str(audio_p),
                        start_seconds=0.0,
                        end_seconds=duration_seconds,
                        duration_seconds=duration_seconds,
                        overlap_before_seconds=0.0,
                        size_bytes=size_bytes,
                    )
                ]

        chunk_outputs: list[tuple[AudioChunk, str, list[dict[str, Any]]]] = []
        detected_language: str | None = None
        for chunk in chunks:
            text, segments, lang, _chunk_dur = self._transcribe_single_chunk(Path(chunk.file_path))
            if detected_language is None and lang:
                detected_language = lang
            chunk_outputs.append((chunk, text, segments))

        full_text, merged_segments = merge_chunk_transcripts(chunk_outputs)
        words = full_text.split()
        is_silent = len(words) == 0 and len(merged_segments) == 0
        latency_ms = int((time.perf_counter() - started) * 1000)

        result = TranscriptionResult(
            full_text=full_text,
            segments=merged_segments,
            language=detected_language or "unknown",
            provider=self._settings.whisper_provider,
            model_name=self._settings.whisper_model,
            word_count=len(words),
            duration_seconds=round(duration_seconds, 3),
            is_silent=is_silent,
            latency_ms=latency_ms,
            chunk_count=len(chunks),
        )
        self.last_result = result
        logger.info(
            "whisper_transcription_completed",
            provider=result.provider,
            model_name=result.model_name,
            word_count=result.word_count,
            duration_seconds=result.duration_seconds,
            chunk_count=result.chunk_count,
            is_silent=result.is_silent,
            latency_ms=result.latency_ms,
        )
        return result

    def transcribe(self, *, audio_path: str) -> tuple[str, list[dict[str, Any]], float]:
        """TranscriptionPort implementation returning `(transcript_text, segments, duration)`."""
        result = self.transcribe_detailed(audio_path=audio_path)
        return result.full_text, result.segments, result.duration_seconds
