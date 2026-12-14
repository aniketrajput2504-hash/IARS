import os
import wave
from pathlib import Path

import pytest
from app.core.config import Settings
from app.modules.ai_pipeline.media import MediaProcessorService
from app.modules.ai_pipeline.scorer import GeminiInterviewScorer
from app.modules.ai_pipeline.transcription import GroqWhisperTranscriptionService


def _write_synthetic_wav(
    path: Path, *, duration_sec: float = 1.5, sample_rate: int = 16000
) -> None:
    """Create a valid synthetic 16kHz mono PCM WAV recording with silence."""
    total_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * total_frames)


@pytest.mark.media
def test_live_ffmpeg_and_ffprobe_synthetic_wav(tmp_path: Path) -> None:
    """Live FFmpeg/ffprobe verification (runs when TEST_LIVE_FFMPEG=1)."""
    if os.getenv("TEST_LIVE_FFMPEG") != "1":
        pytest.skip("TEST_LIVE_FFMPEG not enabled; live FFmpeg/ffprobe check pending.")

    raw_wav = tmp_path / "synthetic.wav"
    work_dir = tmp_path / "work"
    _write_synthetic_wav(raw_wav, duration_sec=1.5)

    cfg = Settings(_env_file=None)
    prepared = MediaProcessorService(settings=cfg).prepare_audio(
        media_path=str(raw_wav),
        work_dir=str(work_dir),
    )
    assert 1.3 <= prepared.duration_seconds <= 1.7
    assert Path(prepared.audio_path).is_file()
    assert len(prepared.chunks) == 1


@pytest.mark.live_ai
def test_live_groq_whisper_model_and_synthetic_audio(tmp_path: Path) -> None:
    """Live Groq Whisper check (runs only when TEST_LIVE_GROQ=1 and GROQ_API_KEY is set)."""
    if os.getenv("TEST_LIVE_GROQ") != "1" or not os.getenv("GROQ_API_KEY"):
        pytest.skip("TEST_LIVE_GROQ / GROQ_API_KEY not configured; live Groq check pending.")

    raw_wav = tmp_path / "silent_probe.wav"
    _write_synthetic_wav(raw_wav, duration_sec=1.5)
    cfg = Settings(_env_file=None, groq_api_key=os.environ["GROQ_API_KEY"])
    svc = GroqWhisperTranscriptionService(settings=cfg)
    assert svc.verify_model_available() is True
    result = svc.transcribe_detailed(audio_path=str(raw_wav))
    assert result.model_name == cfg.whisper_model


@pytest.mark.live_ai
def test_live_gemini_model_and_structured_analysis() -> None:
    """Live Gemini check (runs only when TEST_LIVE_GEMINI=1 and GEMINI_API_KEY is set)."""
    if os.getenv("TEST_LIVE_GEMINI") != "1" or not os.getenv("GEMINI_API_KEY"):
        pytest.skip("TEST_LIVE_GEMINI / GEMINI_API_KEY not configured; live Gemini check pending.")

    cfg = Settings(_env_file=None, gemini_api_key=os.environ["GEMINI_API_KEY"])
    scorer = GeminiInterviewScorer(settings=cfg)
    assert scorer.verify_model_available() is True
    out = scorer.analyze(
        transcript="We implemented an idempotent Celery outbox with PostgreSQL row locks.",
        job_role="Backend Engineer",
        experience_level="senior",
        metrics={"speech_pace_wpm": 130.0, "total_recording_duration_seconds": 10.0},
    )
    assert 0 <= out["overall_score"] <= 100
    assert out["requires_human_review"] is True
