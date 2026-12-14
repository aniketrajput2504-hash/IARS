import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.core.config import Settings
from app.modules.ai_pipeline.interfaces import PermanentTaskError, TransientTaskError
from app.modules.ai_pipeline.media import PREPARED_MANIFEST_FILENAME, AudioChunk
from app.modules.ai_pipeline.transcription import (
    GroqWhisperTranscriptionService,
    merge_chunk_transcripts,
)
from groq import APIStatusError, APITimeoutError


def _wav_bytes(byte_len: int = 1024) -> bytes:
    header = b"RIFF" + (byte_len - 8).to_bytes(4, "little") + b"WAVEfmt "
    return header + (b"\x00" * max(byte_len - len(header), 0))


class _FakeTranscriptionsAPI:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        file_obj = kwargs.get("file")
        filename = getattr(file_obj, "name", "")
        self.calls.append({"filename": filename, "model": kwargs.get("model")})
        return self._handler(filename=filename, kwargs=kwargs)


class _FakeAudioAPI:
    def __init__(self, handler: Any) -> None:
        self.transcriptions = _FakeTranscriptionsAPI(handler)


class _FakeModelsAPI:
    def __init__(self, available: set[str]) -> None:
        self._available = available

    def retrieve(self, model_id: str) -> dict[str, str]:
        if model_id not in self._available:
            req = httpx.Request("GET", f"https://api.groq.com/openai/v1/models/{model_id}")
            resp = httpx.Response(404, request=req)
            raise APIStatusError("model not found", response=resp, body={"error": "not_found"})
        return {"id": model_id}


class _FakeGroqClient:
    def __init__(self, handler: Any, available_models: set[str] | None = None) -> None:
        self.audio = _FakeAudioAPI(handler)
        models_set = {"whisper-large-v3"} if available_models is None else available_models
        self.models = _FakeModelsAPI(models_set)


def test_merge_chunk_transcripts_shifts_timestamps_and_deduplicates_overlap() -> None:
    chunk0 = AudioChunk(
        index=0,
        file_path="chunk_0000.wav",
        start_seconds=0.0,
        end_seconds=10.0,
        duration_seconds=10.0,
        overlap_before_seconds=0.0,
        size_bytes=1024,
    )
    chunk1 = AudioChunk(
        index=1,
        file_path="chunk_0001.wav",
        start_seconds=8.0,
        end_seconds=18.0,
        duration_seconds=10.0,
        overlap_before_seconds=2.0,
        size_bytes=1024,
    )

    seg0 = [
        {"start": 0.5, "end": 4.0, "text": "Hello I am glad to be here"},
        {"start": 4.2, "end": 9.8, "text": "We built a distributed cache system."},
    ]
    # Segment 0 overlaps before boundary_ts=9.0; segment 1 repeats tail words
    seg1 = [
        {"start": 0.2, "end": 0.8, "text": "We built"},
        {"start": 1.1, "end": 5.5, "text": "cache system using Redis and PostgreSQL."},
    ]

    full_text, merged = merge_chunk_transcripts([(chunk0, "", seg0), (chunk1, "", seg1)])
    assert full_text == (
        "Hello I am glad to be here We built a distributed cache system. "
        "using Redis and PostgreSQL."
    )
    assert [s["start"] for s in merged] == [0.5, 4.2, 9.8]
    assert merged[-1]["end"] == 13.5


def test_transcribe_manifest_chunks_preserves_language_and_handles_missing_timestamps(
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "audio_16k_mono.wav"
    audio_path.write_bytes(_wav_bytes(2048))
    chunks_dir = tmp_path / "chunks"
    chunks_dir.mkdir()
    c0 = chunks_dir / "chunk_0000.wav"
    c1 = chunks_dir / "chunk_0001.wav"
    c0.write_bytes(_wav_bytes(1024))
    c1.write_bytes(_wav_bytes(1024))

    manifest = {
        "manifest_version": "1",
        "source_media_path": str(tmp_path / "source.mp4"),
        "audio_path": str(audio_path),
        "duration_seconds": 16.0,
        "size_bytes": 2048,
        "metadata": {
            "file_path": str(audio_path),
            "container_format": "wav",
            "sniffed_format": "wav",
            "duration_seconds": 16.0,
            "size_bytes": 2048,
            "has_audio_stream": True,
            "has_video_stream": False,
        },
        "chunks": [
            {
                "index": 0,
                "file_path": str(c0),
                "start_seconds": 0.0,
                "end_seconds": 10.0,
                "duration_seconds": 10.0,
                "overlap_before_seconds": 0.0,
                "size_bytes": 1024,
            },
            {
                "index": 1,
                "file_path": str(c1),
                "start_seconds": 8.0,
                "end_seconds": 16.0,
                "duration_seconds": 8.0,
                "overlap_before_seconds": 2.0,
                "size_bytes": 1024,
            },
        ],
    }
    (tmp_path / PREPARED_MANIFEST_FILENAME).write_text(json.dumps(manifest), encoding="utf-8")

    def _handler(*, filename: str, **_kwargs: Any) -> dict[str, Any]:
        if filename.endswith("chunk_0000.wav"):
            return {
                "text": "Hola primer bloque",
                "language": "es",
                "segments": [{"start": 0.0, "end": 8.5, "text": "Hola primer bloque"}],
            }
        # Deliberately omit segment timestamps to prove we never fabricate them
        return {
            "text": "bloque segundo bloque completo",
            "language": "es",
            "segments": [{"text": "primer bloque segundo bloque completo"}],
        }

    cfg = Settings(_env_file=None, groq_api_key="test-key")
    svc = GroqWhisperTranscriptionService(
        settings=cfg,
        client=_FakeGroqClient(_handler),
        sleep_fn=lambda _s: None,
    )
    res = svc.transcribe_detailed(audio_path=str(audio_path))
    assert res.provider == "groq"
    assert res.model_name == "whisper-large-v3"
    assert res.language == "es"
    assert res.duration_seconds == 16.0
    assert res.chunk_count == 2
    assert res.is_silent is False
    assert res.full_text == "Hola primer bloque segundo bloque completo"
    assert "start" not in res.segments[1]


def test_transcribe_silent_recording_and_retries_and_model_check(tmp_path: Path) -> None:
    audio_path = tmp_path / "silent.wav"
    audio_path.write_bytes(_wav_bytes(1024))
    manifest = {
        "manifest_version": "1",
        "source_media_path": str(audio_path),
        "audio_path": str(audio_path),
        "duration_seconds": 5.0,
        "size_bytes": 1024,
        "metadata": {
            "file_path": str(audio_path),
            "container_format": "wav",
            "sniffed_format": "wav",
            "duration_seconds": 5.0,
            "size_bytes": 1024,
            "has_audio_stream": True,
            "has_video_stream": False,
        },
        "chunks": [
            {
                "index": 0,
                "file_path": str(audio_path),
                "start_seconds": 0.0,
                "end_seconds": 5.0,
                "duration_seconds": 5.0,
                "overlap_before_seconds": 0.0,
                "size_bytes": 1024,
            }
        ],
    }
    (tmp_path / PREPARED_MANIFEST_FILENAME).write_text(json.dumps(manifest), encoding="utf-8")

    # 1) Timeout retries once then succeeds with silent output
    attempts = {"count": 0}

    def _timeout_then_silent(**_kwargs: Any) -> dict[str, Any]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/audio/transcriptions")
            raise APITimeoutError(request=req)
        return {"text": "   ", "language": "en", "segments": []}

    cfg = Settings(_env_file=None, groq_api_key="gsk-test", whisper_max_retries=2)
    svc = GroqWhisperTranscriptionService(
        settings=cfg,
        client=_FakeGroqClient(_timeout_then_silent),
        sleep_fn=lambda _s: None,
    )
    assert svc.verify_model_available() is True
    silent_res = svc.transcribe_detailed(audio_path=str(audio_path))
    assert attempts["count"] == 2
    assert silent_res.is_silent is True
    assert silent_res.full_text == ""
    assert silent_res.segments == []
    assert silent_res.word_count == 0

    # 2) Permanent HTTP 400 fails immediately without retrying
    perm_attempts = {"count": 0}

    def _bad_request(**_kwargs: Any) -> dict[str, Any]:
        perm_attempts["count"] += 1
        req = httpx.Request("POST", "https://api.groq.com/openai/v1/audio/transcriptions")
        resp = httpx.Response(400, request=req)
        raise APIStatusError("bad audio", response=resp, body={"error": "bad_request"})

    perm_svc = GroqWhisperTranscriptionService(
        settings=cfg,
        client=_FakeGroqClient(_bad_request, available_models=set()),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(PermanentTaskError, match="unavailable"):
        perm_svc.verify_model_available()
    with pytest.raises(PermanentTaskError, match="HTTP 400"):
        perm_svc.transcribe(audio_path=str(audio_path))
    assert perm_attempts["count"] == 1

    # 3) Missing GROQ_API_KEY raises PermanentTaskError cleanly at call time
    no_key_svc = GroqWhisperTranscriptionService(settings=Settings(_env_file=None, groq_api_key=""))
    with pytest.raises(PermanentTaskError, match="GROQ_API_KEY"):
        no_key_svc.transcribe(audio_path=str(audio_path))

    # 4) Transient error exhaustion raises TransientTaskError
    def _always_timeout(**_kwargs: Any) -> dict[str, Any]:
        req = httpx.Request("POST", "https://api.groq.com/openai/v1/audio/transcriptions")
        raise APITimeoutError(request=req)

    exhaust_svc = GroqWhisperTranscriptionService(
        settings=cfg,
        client=_FakeGroqClient(_always_timeout),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TransientTaskError, match="after 3 attempts"):
        exhaust_svc.transcribe(audio_path=str(audio_path))
