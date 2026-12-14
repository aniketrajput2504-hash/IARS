"""P5-T1: S3 media retrieval, content validation, FFmpeg audio extraction, and chunking."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError, StorageError, StorageObjectNotFoundError
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import (
    AudioExtractorPort,
    MediaStoragePort,
    PermanentTaskError,
    TransientTaskError,
)
from app.shared.storage.s3_client import S3StorageService

logger = get_logger(__name__)

PREPARED_MANIFEST_FILENAME = "prepared_audio_manifest.json"
GROQ_PROVIDER_MAX_UPLOAD_BYTES = 25 * 1024 * 1024

_DISALLOWED_MAGIC_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"%PDF-",
    b"PK\x03\x04",
    b"#!",
    b"<!DOCTYPE",
    b"<html",
    b"<svg",
)


@dataclass(slots=True)
class MediaMetadata:
    """Validated structural metadata extracted from container header + ffprobe."""

    file_path: str
    container_format: str
    sniffed_format: str
    duration_seconds: float
    size_bytes: int
    has_audio_stream: bool
    has_video_stream: bool
    audio_codec: str | None = None
    sample_rate: int | None = None
    channels: int | None = None


@dataclass(slots=True)
class AudioChunk:
    """Chronological audio slice sized for transcription provider limits."""

    index: int
    file_path: str
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    overlap_before_seconds: float
    size_bytes: int


@dataclass(slots=True)
class PreparedAudioResult:
    """Normalized mono WAV plus ordered transcription chunks."""

    source_media_path: str
    audio_path: str
    duration_seconds: float
    size_bytes: int
    metadata: MediaMetadata
    chunks: list[AudioChunk] = field(default_factory=list)
    manifest_path: str | None = None


def sniff_media_format(header: bytes) -> str | None:
    """Identify an audio/video container strictly from leading file bytes."""
    if not header:
        return None

    stripped = header.lstrip()
    for bad in _DISALLOWED_MAGIC_PREFIXES:
        if header.startswith(bad) or stripped.lower().startswith(bad.lower()):
            return None

    if len(header) >= 12 and header[:4] == b"RIFF":
        if header[8:12] == b"WAVE":
            return "wav"
        if header[8:12] == b"AVI ":
            return "avi"
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    ):
        # Distinguish ADTS AAC sync word (0xFFF1 / 0xFFF9) vs MP3 frame sync.
        if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xF6) == 0xF0:
            return "aac"
        return "mp3"
    if header.startswith(b"OggS"):
        return "ogg"
    if header.startswith(b"fLaC"):
        return "flac"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "ebml"
    if len(header) >= 12 and header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}:
        return "isobmff"
    return None


def directory_size_bytes(path: Path) -> int:
    """Compute cumulative byte size of regular files under `path`."""
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def load_prepared_manifest(audio_path: str | Path) -> PreparedAudioResult | None:
    """Load the prepared audio manifest produced alongside `audio_path`, if present."""
    audio_p = Path(audio_path)
    manifest_p = audio_p.parent / PREPARED_MANIFEST_FILENAME
    if not manifest_p.is_file():
        return None
    raw = json.loads(manifest_p.read_text(encoding="utf-8"))
    if raw.get("audio_path") != str(audio_p):
        return None
    meta_raw = raw["metadata"]
    metadata = MediaMetadata(**meta_raw)
    chunks = [AudioChunk(**chunk) for chunk in raw.get("chunks", [])]
    return PreparedAudioResult(
        source_media_path=raw["source_media_path"],
        audio_path=raw["audio_path"],
        duration_seconds=float(raw["duration_seconds"]),
        size_bytes=int(raw["size_bytes"]),
        metadata=metadata,
        chunks=chunks,
        manifest_path=str(manifest_p),
    )


class S3MediaStorageAdapter(MediaStoragePort):
    """Adapts S3StorageService to worker MediaStoragePort with safe local temp streaming."""

    def __init__(
        self,
        storage: S3StorageService | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._storage = storage or S3StorageService(settings=self._settings)

    def download_media(self, *, s3_bucket: str, s3_key: str, dest_path: str) -> str:
        target = Path(dest_path)
        key_suffix = Path(s3_key).suffix
        if not target.suffix and key_suffix:
            target = Path(f"{dest_path}{key_suffix}")

        max_bytes = min(
            self._settings.max_interview_upload_bytes,
            self._settings.ai_max_temp_bytes,
        )
        try:
            downloaded = self._storage.download_to_file_sync(
                bucket=s3_bucket or self._storage.bucket,
                key=s3_key,
                dest_path=target,
                max_bytes=max_bytes,
            )
            return str(downloaded)
        except (StorageObjectNotFoundError, BadRequestError) as exc:
            target.unlink(missing_ok=True)
            raise PermanentTaskError(str(exc)) from exc
        except StorageError as exc:
            target.unlink(missing_ok=True)
            raise TransientTaskError(str(exc)) from exc
        except Exception:
            target.unlink(missing_ok=True)
            raise


class MediaProcessorService(AudioExtractorPort):
    """Validates actual media content via magic bytes + ffprobe and prepares normalized audio."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _run_subprocess(
        self,
        cmd: list[str],
        *,
        timeout_seconds: int,
        tool_label: str,
    ) -> subprocess.CompletedProcess[str]:
        """Run a media binary safely (`shell=False`, explicit timeout, typed errors)."""
        try:
            return subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                shell=False,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TransientTaskError(
                f"{tool_label} timed out after {timeout_seconds}s."
            ) from exc
        except FileNotFoundError as exc:
            raise PermanentTaskError(
                f"Required media binary '{cmd[0]}' is not installed on worker host."
            ) from exc
        except OSError as exc:
            raise PermanentTaskError(f"{tool_label} execution failed: {exc}") from exc

    def _enforce_temp_budget(self, work_dir: Path) -> None:
        used = directory_size_bytes(work_dir)
        limit = self._settings.ai_max_temp_bytes
        if used > limit:
            raise PermanentTaskError(
                f"Temporary worker storage limit exceeded ({used} > {limit} bytes)."
            )

    def validate_and_probe(self, media_path: str | Path) -> MediaMetadata:
        """Verify actual container bytes and ffprobe stream metadata (not extension/MIME)."""
        path = Path(media_path)
        if not path.is_file():
            raise PermanentTaskError("Downloaded media file is missing.")

        size_bytes = path.stat().st_size
        if size_bytes <= 0:
            raise PermanentTaskError("Media file is empty (0 bytes).")

        upload_limit = min(
            self._settings.max_interview_upload_bytes,
            self._settings.ai_max_temp_bytes,
        )
        if size_bytes > upload_limit:
            raise PermanentTaskError(
                f"Media file exceeds maximum size limit ({size_bytes} > {upload_limit} bytes)."
            )

        with path.open("rb") as fh:
            header = fh.read(64)
        sniffed = sniff_media_format(header)
        if sniffed is None:
            raise PermanentTaskError(
                "Media file header does not match a supported audio/video container."
            )

        cmd = [
            self._settings.ffprobe_path,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path),
        ]
        proc = self._run_subprocess(
            cmd,
            timeout_seconds=self._settings.ffprobe_timeout_seconds,
            tool_label="ffprobe",
        )
        if proc.returncode != 0:
            raise PermanentTaskError("Corrupted or unreadable media container.")

        try:
            probe_data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise PermanentTaskError("Invalid metadata returned by ffprobe.") from exc

        streams = probe_data.get("streams") or []
        fmt = probe_data.get("format") or {}
        if not isinstance(streams, list) or not isinstance(fmt, dict):
            raise PermanentTaskError("Malformed ffprobe structure.")

        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
        video_streams = [s for s in streams if s.get("codec_type") == "video"]
        if not audio_streams:
            raise PermanentTaskError("Media file contains no audio stream for transcription.")

        primary_audio = audio_streams[0]
        duration_raw = fmt.get("duration") or primary_audio.get("duration")
        try:
            duration_seconds = float(duration_raw)
        except (TypeError, ValueError) as exc:
            raise PermanentTaskError("Media duration could not be determined.") from exc

        if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
            raise PermanentTaskError(
                f"Media duration must be greater than zero seconds (got {duration_seconds})."
            )
        if duration_seconds > self._settings.ai_max_media_duration_seconds:
            raise PermanentTaskError(
                f"Media duration ({duration_seconds:.1f}s) exceeds maximum allowed "
                f"{self._settings.ai_max_media_duration_seconds}s."
            )

        sample_rate_val: int | None = None
        if primary_audio.get("sample_rate") is not None:
            try:
                sample_rate_val = int(primary_audio["sample_rate"])
            except (TypeError, ValueError):
                sample_rate_val = None

        channels_val: int | None = None
        if primary_audio.get("channels") is not None:
            try:
                channels_val = int(primary_audio["channels"])
            except (TypeError, ValueError):
                channels_val = None

        return MediaMetadata(
            file_path=str(path),
            container_format=str(fmt.get("format_name") or sniffed),
            sniffed_format=sniffed,
            duration_seconds=round(duration_seconds, 3),
            size_bytes=size_bytes,
            has_audio_stream=True,
            has_video_stream=bool(video_streams),
            audio_codec=primary_audio.get("codec_name"),
            sample_rate=sample_rate_val,
            channels=channels_val,
        )

    def _compute_chunk_windows(
        self,
        *,
        total_duration: float,
        audio_size_bytes: int,
        max_chunk_bytes: int,
        overlap_seconds: float,
    ) -> list[tuple[float, float, float]]:
        """Compute chronological `(start, end, overlap_before)` windows staying under byte cap."""
        if audio_size_bytes <= max_chunk_bytes or total_duration <= 0.0:
            return [(0.0, total_duration, 0.0)]

        bytes_per_sec = max(audio_size_bytes / total_duration, 1.0)
        # Keep 10% headroom beneath max_chunk_bytes for WAV/container framing variance.
        target_payload_bytes = max(int(max_chunk_bytes * 0.90), 512)
        chunk_duration = max(target_payload_bytes / bytes_per_sec, 0.5)
        effective_overlap = min(max(overlap_seconds, 0.0), chunk_duration * 0.25)
        step = max(chunk_duration - effective_overlap, 0.1)

        windows: list[tuple[float, float, float]] = []
        cursor = 0.0
        idx = 0
        while cursor < total_duration - 1e-3:
            end = min(cursor + chunk_duration, total_duration)
            overlap_before = effective_overlap if idx > 0 else 0.0
            windows.append((round(cursor, 3), round(end, 3), round(overlap_before, 3)))
            if end >= total_duration - 1e-3:
                break
            cursor = round(cursor + step, 3)
            idx += 1
        return windows

    def split_audio_chunks(
        self,
        *,
        audio_path: str | Path,
        duration_seconds: float,
        work_dir: str | Path,
        max_chunk_bytes: int | None = None,
        overlap_seconds: float | None = None,
    ) -> list[AudioChunk]:
        """Split normalized audio into size-bounded chronological chunks when needed."""
        src = Path(audio_path)
        size_bytes = src.stat().st_size
        threshold = min(
            max_chunk_bytes or self._settings.whisper_max_chunk_bytes,
            GROQ_PROVIDER_MAX_UPLOAD_BYTES,
        )
        overlap = (
            self._settings.whisper_chunk_overlap_seconds
            if overlap_seconds is None
            else overlap_seconds
        )

        if size_bytes <= threshold:
            return [
                AudioChunk(
                    index=0,
                    file_path=str(src),
                    start_seconds=0.0,
                    end_seconds=round(duration_seconds, 3),
                    duration_seconds=round(duration_seconds, 3),
                    overlap_before_seconds=0.0,
                    size_bytes=size_bytes,
                )
            ]

        windows = self._compute_chunk_windows(
            total_duration=duration_seconds,
            audio_size_bytes=size_bytes,
            max_chunk_bytes=threshold,
            overlap_seconds=overlap,
        )
        chunk_dir = Path(work_dir) / "chunks"
        chunk_dir.mkdir(parents=True, exist_ok=True)
        chunks: list[AudioChunk] = []

        try:
            for idx, (start, end, overlap_before) in enumerate(windows):
                seg_duration = round(max(end - start, 0.05), 3)
                chunk_path = chunk_dir / f"chunk_{idx:04d}.wav"
                cmd = [
                    self._settings.ffmpeg_path,
                    "-y",
                    "-ss",
                    f"{start:.3f}",
                    "-t",
                    f"{seg_duration:.3f}",
                    "-i",
                    str(src),
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    str(chunk_path),
                ]
                proc = self._run_subprocess(
                    cmd,
                    timeout_seconds=self._settings.ffmpeg_timeout_seconds,
                    tool_label="ffmpeg chunker",
                )
                if proc.returncode != 0 or not chunk_path.is_file():
                    raise PermanentTaskError(f"FFmpeg audio chunking failed on slice {idx}.")

                chunk_size = chunk_path.stat().st_size
                if chunk_size <= 0:
                    raise PermanentTaskError(f"Generated empty audio chunk {idx}.")
                if chunk_size > threshold:
                    raise PermanentTaskError(
                        f"Chunk {idx} size ({chunk_size} bytes) exceeds limit ({threshold} bytes)."
                    )

                self._enforce_temp_budget(Path(work_dir))
                chunks.append(
                    AudioChunk(
                        index=idx,
                        file_path=str(chunk_path),
                        start_seconds=start,
                        end_seconds=end,
                        duration_seconds=seg_duration,
                        overlap_before_seconds=overlap_before,
                        size_bytes=chunk_size,
                    )
                )
        except Exception:
            shutil.rmtree(chunk_dir, ignore_errors=True)
            raise

        return chunks

    def prepare_audio(self, *, media_path: str, work_dir: str) -> PreparedAudioResult:
        """Validate content, normalize to 16kHz mono PCM WAV, chunk if needed, write manifest."""
        work_path = Path(work_dir)
        work_path.mkdir(parents=True, exist_ok=True)
        self._enforce_temp_budget(work_path)

        source_meta = self.validate_and_probe(media_path)
        output_wav = work_path / "audio_16k_mono.wav"
        manifest_path = work_path / PREPARED_MANIFEST_FILENAME

        cmd = [
            self._settings.ffmpeg_path,
            "-y",
            "-i",
            str(media_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(output_wav),
        ]

        try:
            proc = self._run_subprocess(
                cmd,
                timeout_seconds=self._settings.ffmpeg_timeout_seconds,
                tool_label="ffmpeg extractor",
            )
            if proc.returncode != 0 or not output_wav.is_file():
                raise PermanentTaskError("FFmpeg audio extraction failed on supplied media.")

            wav_meta = self.validate_and_probe(output_wav)
            self._enforce_temp_budget(work_path)

            chunks = self.split_audio_chunks(
                audio_path=output_wav,
                duration_seconds=wav_meta.duration_seconds,
                work_dir=work_path,
            )

            result = PreparedAudioResult(
                source_media_path=str(media_path),
                audio_path=str(output_wav),
                duration_seconds=wav_meta.duration_seconds,
                size_bytes=wav_meta.size_bytes,
                metadata=wav_meta,
                chunks=chunks,
                manifest_path=str(manifest_path),
            )
            manifest_payload: dict[str, Any] = {
                "manifest_version": "1",
                "source_media_path": result.source_media_path,
                "audio_path": result.audio_path,
                "duration_seconds": result.duration_seconds,
                "size_bytes": result.size_bytes,
                "metadata": asdict(source_meta),
                "audio_metadata": asdict(wav_meta),
                "chunks": [asdict(c) for c in chunks],
            }
            manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")
            return result
        except Exception:
            output_wav.unlink(missing_ok=True)
            manifest_path.unlink(missing_ok=True)
            shutil.rmtree(work_path / "chunks", ignore_errors=True)
            raise

    def extract_audio(self, *, media_path: str, work_dir: str) -> str:
        """AudioExtractorPort implementation returning the normalized mono WAV path."""
        prepared = self.prepare_audio(media_path=media_path, work_dir=work_dir)
        logger.info(
            "media_audio_prepared",
            duration_seconds=prepared.duration_seconds,
            audio_size_bytes=prepared.size_bytes,
            chunk_count=len(prepared.chunks),
        )
        return prepared.audio_path
