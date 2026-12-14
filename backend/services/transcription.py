import asyncio
import os
from functools import lru_cache

from groq import Groq
from utils.video_utils import extract_audio_from_video

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".avi"}
MAX_FILE_SIZE_MB = 25


@lru_cache(maxsize=1)
def _get_groq_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")
    return Groq(api_key=api_key, timeout=float(os.getenv("WHISPER_TIMEOUT_SECONDS", "120")))


async def transcribe_audio(file_path: str) -> str:
    """
    Transcribe an audio or video file using Groq Whisper.
    For video files, audio is extracted first via FFmpeg.
    """
    ext = os.path.splitext(file_path)[-1].lower()

    audio_path = file_path
    if ext in VIDEO_EXTENSIONS:
        audio_path = await extract_audio_from_video(file_path)

    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found at: {audio_path}")

    _check_file_size(audio_path)
    return await asyncio.to_thread(_whisper_transcribe, audio_path)


def _whisper_transcribe(audio_path: str) -> str:
    client = _get_groq_client()
    with open(audio_path, "rb") as audio_file:
        response = client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "whisper-large-v3"),
            file=audio_file,
            response_format="verbose_json",
            timestamp_granularities=["segment"],
        )
    if isinstance(response, str):
        return response
    return getattr(response, "text", "") or ""


async def transcribe_with_timestamps(file_path: str) -> dict:
    """Transcribe and return verbose JSON with segment-level timestamps."""
    ext = os.path.splitext(file_path)[-1].lower()
    audio_path = file_path
    if ext in VIDEO_EXTENSIONS:
        audio_path = await extract_audio_from_video(file_path)

    return await asyncio.to_thread(_whisper_verbose, audio_path)


def _whisper_verbose(audio_path: str) -> dict:
    client = _get_groq_client()
    with open(audio_path, "rb") as audio_file:
        response = client.audio.transcriptions.create(
            model=os.getenv("WHISPER_MODEL", "whisper-large-v3"),
            file=audio_file,
            response_format="verbose_json",
            timestamp_granularities=["segment"],
        )
    return response.model_dump() if hasattr(response, "model_dump") else dict(response)


def _check_file_size(path: str) -> None:
    size_mb = os.path.getsize(path) / (1024 * 1024)
    if size_mb > MAX_FILE_SIZE_MB:
        raise ValueError(
            f"Audio file is {size_mb:.1f} MB — Groq Whisper limit is {MAX_FILE_SIZE_MB} MB. "
            "Please compress or trim before uploading."
        )