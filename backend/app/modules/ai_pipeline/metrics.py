"""P5-T3: Deterministic communication metrics and disabled-by-default emotion guardrails."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.modules.ai_pipeline.interfaces import MetricsCalculatorPort
from app.modules.ai_pipeline.media import MediaProcessorService, load_prepared_manifest

logger = get_logger(__name__)

# Common English conversational filler expressions matched on word boundaries.
FILLER_WORDS: tuple[str, ...] = (
    "um",
    "uh",
    "like",
    "you know",
    "basically",
    "literally",
    "actually",
    "sort of",
    "kind of",
    "i mean",
    "right",
    "okay so",
    "so yeah",
    "you see",
    "well",
    "hmm",
    "er",
    "ah",
)

DEFAULT_PAUSE_THRESHOLD_SECONDS = 0.5

# Unicode-aware word matcher (excludes pure digits/underscores/punctuation).
_LEXICAL_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?।。！？]+")

METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "speech_pace_wpm": {
        "unit": "words_per_minute",
        "formula": "(word_count / total_recording_duration_seconds) * 60",
        "limitation": "Includes silence gaps; relies on accurate media duration.",
    },
    "speaking_pace_wpm": {
        "unit": "words_per_minute",
        "formula": "(word_count / speaking_duration_seconds) * 60",
        "limitation": "Unavailable when segment timestamps are absent or empty.",
    },
    "filler_rate_pct": {
        "unit": "percent_of_words",
        "formula": "(total_filler_words / word_count) * 100",
        "limitation": (
            "Lexicon-based English filler list; context words like 'like'/'right' may over-count."
        ),
    },
    "filler_frequency_per_min": {
        "unit": "fillers_per_minute",
        "formula": "(total_filler_words / total_recording_duration_seconds) * 60",
        "limitation": "Unavailable if total recording duration <= 0.",
    },
    "pause_count": {
        "unit": "count",
        "formula": "count(gap >= 0.5s between consecutive timestamped Whisper segments)",
        "limitation": (
            "Requires >= 2 segments with start/end timestamps; never estimated from punctuation."
        ),
    },
    "avg_pause_duration_seconds": {
        "unit": "seconds",
        "formula": "total_pause_seconds / pause_count",
        "limitation": (
            "Unavailable without timestamped segments; inter-segment gaps reflect ASR segmentation."
        ),
    },
    "vocabulary_ttr": {
        "unit": "ratio_0_to_1",
        "formula": "unique_lexical_words / total_lexical_words",
        "limitation": "Type-Token Ratio naturally decreases on longer transcripts.",
    },
}


def _merge_voiced_intervals(segments: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Extract and merge sorted `(start, end)` timestamp intervals from Whisper segments."""
    raw_intervals: list[tuple[float, float]] = []
    for seg in segments:
        start = seg.get("start")
        end = seg.get("end")
        if start is None or end is None:
            continue
        try:
            s_val = float(start)
            e_val = float(end)
        except (TypeError, ValueError):
            continue
        if e_val > s_val and s_val >= 0.0:
            raw_intervals.append((s_val, e_val))

    if not raw_intervals:
        return []

    raw_intervals.sort(key=lambda item: item[0])
    merged: list[tuple[float, float]] = [raw_intervals[0]]
    for s_val, e_val in raw_intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s_val <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e_val))
        else:
            merged.append((s_val, e_val))
    return merged


def _resolve_recording_duration(
    *,
    audio_path: str,
    duration_seconds: float,
    settings: Settings,
) -> float:
    if duration_seconds > 0.0:
        return round(float(duration_seconds), 3)
    if audio_path:
        manifest = load_prepared_manifest(audio_path)
        if manifest is not None and manifest.duration_seconds > 0.0:
            return round(float(manifest.duration_seconds), 3)
        try:
            meta = MediaProcessorService(settings=settings).validate_and_probe(audio_path)
            if meta.duration_seconds > 0.0:
                return round(float(meta.duration_seconds), 3)
        except Exception:
            pass
    return 0.0


def compute_communication_metrics(
    *,
    transcript: str,
    segments: list[dict[str, Any]],
    duration_seconds: float,
    audio_path: str = "",
    pause_threshold_seconds: float = DEFAULT_PAUSE_THRESHOLD_SECONDS,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Deterministically compute speech, pause, filler, and lexical metrics without fabrication."""
    cfg = settings or get_settings()
    clean_text = (transcript or "").strip()
    total_duration = _resolve_recording_duration(
        audio_path=audio_path,
        duration_seconds=duration_seconds,
        settings=cfg,
    )

    tokens = clean_text.split() if clean_text else []
    word_count = len(tokens)
    lexical_words = [w.lower() for w in _LEXICAL_WORD_RE.findall(clean_text)]
    lexical_count = len(lexical_words)

    raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean_text) if s.strip()]
    sentence_count = len(raw_sentences) if raw_sentences else (1 if word_count > 0 else 0)
    avg_sentence_length: float | None = (
        round(word_count / sentence_count, 2) if sentence_count > 0 and word_count > 0 else None
    )

    # Filler word breakdown (word-boundary matches)
    lowered = clean_text.lower()
    filler_breakdown: dict[str, int] = {}
    total_fillers = 0
    if lowered:
        for filler in FILLER_WORDS:
            pattern = r"\b" + re.escape(filler) + r"\b"
            hits = len(re.findall(pattern, lowered))
            if hits > 0:
                filler_breakdown[filler] = hits
                total_fillers += hits

    filler_rate_pct: float | None = (
        round((total_fillers / word_count) * 100.0, 2) if word_count > 0 else None
    )
    filler_freq_per_min: float | None = (
        round((total_fillers / total_duration) * 60.0, 2) if total_duration > 0.0 else None
    )

    # Vocabulary diversity (Unicode-safe)
    unique_words = set(lexical_words)
    vocabulary_ttr: float | None = (
        round(len(unique_words) / lexical_count, 4) if lexical_count > 0 else None
    )
    top_words = dict(Counter(lexical_words).most_common(10))

    # Timestamp-based speaking duration & pause analysis (never fabricated)
    intervals = _merge_voiced_intervals(segments)
    has_timestamps = len(intervals) > 0
    speaking_duration: float | None = (
        round(sum(end - start for start, end in intervals), 3) if has_timestamps else None
    )

    pause_available = len(intervals) >= 2
    pause_gaps: list[float] = []
    if pause_available:
        for idx in range(len(intervals) - 1):
            gap = intervals[idx + 1][0] - intervals[idx][1]
            if gap >= pause_threshold_seconds:
                pause_gaps.append(round(gap, 3))

    pause_count: int | None = len(pause_gaps) if pause_available else None
    total_pause_seconds: float | None = round(sum(pause_gaps), 3) if pause_available else None
    avg_pause_duration: float | None = (
        round(sum(pause_gaps) / len(pause_gaps), 3)
        if pause_available and len(pause_gaps) > 0
        else (0.0 if pause_available else None)
    )
    max_pause_duration: float | None = (
        round(max(pause_gaps), 3)
        if pause_available and len(pause_gaps) > 0
        else (0.0 if pause_available else None)
    )

    # Pace metrics (overall recording vs active speaking time)
    overall_wpm: float | None = (
        round((word_count / total_duration) * 60.0, 2) if total_duration > 0.0 else None
    )
    speaking_wpm: float | None = (
        round((word_count / speaking_duration) * 60.0, 2)
        if speaking_duration is not None and speaking_duration > 0.0
        else None
    )

    emotion_profile = {
        "enabled": bool(cfg.enable_emotion_detection),
        "primary_emotion": "disabled" if not cfg.enable_emotion_detection else "not_evaluated",
        "confidence_signal": "not_evaluated",
        "contributes_to_score": False,
        "note": (
            "Emotion, accent, and personality inference are disabled by default and strictly "
            "excluded from suitability scores."
        ),
    }

    return {
        "algorithm_version": cfg.metrics_algorithm_version,
        # Non-null summary scalar equivalents for PostgreSQL float/int columns:
        "duration_seconds": total_duration,
        "total_recording_duration_seconds": total_duration,
        "speaking_duration_seconds": speaking_duration,
        "speech_pace_wpm": overall_wpm if overall_wpm is not None else 0.0,
        "overall_speech_pace_wpm": overall_wpm,
        "speaking_pace_wpm": speaking_wpm,
        "word_count": word_count,
        "sentence_count": sentence_count,
        "avg_sentence_length_words": avg_sentence_length,
        "total_filler_words": total_fillers,
        "filler_rate_pct": filler_rate_pct if filler_rate_pct is not None else 0.0,
        "filler_frequency_per_min": filler_freq_per_min,
        "filler_word_analysis": {
            "total_filler_words": total_fillers,
            "filler_rate": filler_rate_pct,
            "filler_frequency_per_min": filler_freq_per_min,
            "breakdown": dict(
                sorted(filler_breakdown.items(), key=lambda x: (-x[1], x[0]))
            ),
        },
        "pause_count": pause_count if pause_count is not None else 0,
        "total_pause_seconds": total_pause_seconds if total_pause_seconds is not None else 0.0,
        "pause_analysis": {
            "available": pause_available,
            "pause_threshold_seconds": pause_threshold_seconds,
            "pause_count": pause_count,
            "total_pause_seconds": total_pause_seconds,
            "avg_pause_duration_seconds": avg_pause_duration,
            "max_pause_duration_seconds": max_pause_duration,
        },
        "vocabulary_ttr": vocabulary_ttr if vocabulary_ttr is not None else 0.0,
        "vocabulary_diversity": {
            "available": vocabulary_ttr is not None,
            "total_words": lexical_count,
            "unique_words": len(unique_words),
            "type_token_ratio": vocabulary_ttr,
            "top_10_words": top_words,
        },
        "availability": {
            "total_recording_duration": total_duration > 0.0,
            "speaking_duration": speaking_duration is not None,
            "overall_speech_pace_wpm": overall_wpm is not None,
            "speaking_pace_wpm": speaking_wpm is not None,
            "filler_rate_pct": filler_rate_pct is not None,
            "filler_frequency_per_min": filler_freq_per_min is not None,
            "pause_metrics": pause_available,
            "avg_sentence_length_words": avg_sentence_length is not None,
            "vocabulary_ttr": vocabulary_ttr is not None,
        },
        "primary_emotion": emotion_profile["primary_emotion"],
        "confidence_signal": emotion_profile["confidence_signal"],
        "emotion_profile": emotion_profile,
        "metric_definitions": METRIC_DEFINITIONS,
    }


class DeterministicMetricsService(MetricsCalculatorPort):
    """MetricsCalculatorPort adapter computing deterministic, non-fabricated speech metrics."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def compute_metrics(
        self,
        *,
        audio_path: str,
        transcript: str,
        segments: list[dict[str, Any]],
        duration_seconds: float,
    ) -> dict[str, Any]:
        result = compute_communication_metrics(
            audio_path=audio_path,
            transcript=transcript,
            segments=segments,
            duration_seconds=duration_seconds,
            settings=self._settings,
        )
        logger.info(
            "communication_metrics_computed",
            algorithm_version=result["algorithm_version"],
            word_count=result["word_count"],
            total_recording_duration_seconds=result["total_recording_duration_seconds"],
            speaking_duration_seconds=result["speaking_duration_seconds"],
            pause_available=result["pause_analysis"]["available"],
        )
        return result
