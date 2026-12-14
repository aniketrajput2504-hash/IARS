"""Refactored communication metrics helper preserving legacy function signatures cleanly."""

import asyncio
import json
import os
import subprocess
from typing import Any

from app.modules.ai_pipeline.metrics import compute_communication_metrics

FFPROBE_BINARY = os.getenv("FFPROBE_PATH", "ffprobe")


async def extract_audio_metrics(
    file_path: str,
    transcript: str,
    segments: list[dict[str, Any]] | None = None,
    duration_seconds: float | None = None,
) -> dict[str, Any]:
    """Extract deterministic speech and linguistic metrics using ffprobe duration + segments."""
    resolved_duration = (
        float(duration_seconds)
        if duration_seconds is not None and duration_seconds > 0
        else await asyncio.to_thread(_get_audio_duration, file_path)
    )
    return compute_communication_metrics(
        audio_path=file_path,
        transcript=transcript,
        segments=segments or [],
        duration_seconds=resolved_duration,
    )


def _get_audio_duration(file_path: str) -> float:
    """Resolve media duration cleanly using ffprobe (fixes previous pydub 0.0 fallback)."""
    if not file_path or not os.path.isfile(file_path):
        return 0.0
    try:
        proc = subprocess.run(
            [
                FFPROBE_BINARY,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                file_path,
            ],
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            return 0.0
        payload = json.loads(proc.stdout or "{}")
        duration = float((payload.get("format") or {}).get("duration") or 0.0)
        return duration if duration > 0.0 else 0.0
    except Exception:
        return 0.0
