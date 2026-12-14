from app.core.config import Settings
from app.modules.ai_pipeline.metrics import DeterministicMetricsService
from services.emotion_detector import detect_emotions


def test_deterministic_metrics_with_timestamps_and_overlap_guard() -> None:
    svc = DeterministicMetricsService(settings=Settings(_env_file=None))
    # Two segments: [0.0, 4.0] and [5.5, 9.5] -> 8.0s speaking inside 10.0s total; gap=1.5s
    segments = [
        {"start": 0.0, "end": 4.0, "text": "Um I designed the API."},
        {"start": 5.5, "end": 9.5, "text": "It actually scaled nicely!"},
    ]
    transcript = "Um I designed the API. It actually scaled nicely!"
    metrics = svc.compute_metrics(
        audio_path="",
        transcript=transcript,
        segments=segments,
        duration_seconds=10.0,
    )

    assert metrics["total_recording_duration_seconds"] == 10.0
    assert metrics["speaking_duration_seconds"] == 8.0
    assert metrics["word_count"] == 9
    assert metrics["sentence_count"] == 2
    assert metrics["avg_sentence_length_words"] == 4.5
    assert metrics["overall_speech_pace_wpm"] == 54.0
    assert metrics["speaking_pace_wpm"] == 67.5
    assert metrics["total_filler_words"] == 2
    assert metrics["filler_rate_pct"] == 22.22
    assert metrics["filler_frequency_per_min"] == 12.0
    assert metrics["pause_analysis"]["available"] is True
    assert metrics["pause_count"] == 1
    assert metrics["pause_analysis"]["total_pause_seconds"] == 1.5
    assert metrics["pause_analysis"]["avg_pause_duration_seconds"] == 1.5
    assert metrics["availability"]["pause_metrics"] is True
    assert metrics["emotion_profile"]["enabled"] is False
    assert metrics["emotion_profile"]["contributes_to_score"] is False
    assert "unit" in metrics["metric_definitions"]["speech_pace_wpm"]


def test_metrics_do_not_fabricate_pauses_and_handle_zero_duration_empty_multilingual() -> None:
    svc = DeterministicMetricsService(settings=Settings(_env_file=None))

    # Transcript with "..." and "--" but NO timestamps must NOT fabricate pause counts
    no_ts = svc.compute_metrics(
        audio_path="",
        transcript="Hola... diseñé un sistema -- café rápido.",
        segments=[],
        duration_seconds=0.0,
    )
    assert no_ts["pause_analysis"]["available"] is False
    assert no_ts["pause_analysis"]["pause_count"] is None
    assert no_ts["pause_analysis"]["avg_pause_duration_seconds"] is None
    assert no_ts["speaking_duration_seconds"] is None
    assert no_ts["overall_speech_pace_wpm"] is None
    assert no_ts["speaking_pace_wpm"] is None
    assert no_ts["availability"]["pause_metrics"] is False
    assert no_ts["vocabulary_diversity"]["unique_words"] >= 5

    # Completely empty silent transcript
    empty = svc.compute_metrics(
        audio_path="",
        transcript="",
        segments=[],
        duration_seconds=12.0,
    )
    assert empty["word_count"] == 0
    assert empty["filler_rate_pct"] == 0.0
    assert empty["availability"]["filler_rate_pct"] is False
    assert empty["vocabulary_diversity"]["type_token_ratio"] is None


async def test_legacy_detect_emotions_disabled_by_default() -> None:
    res = await detect_emotions("missing.mp4")
    assert res["enabled"] is False
    assert res["contributes_to_score"] is False
    assert res["emotion_profile"]["primary_emotion"] == "disabled"
