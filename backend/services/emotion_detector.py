"""Emotion estimation module — disabled by default in Phase 5 (`P5-T3`).

Removed deprecated `google.generativeai` usage and temporary-directory leaks.
Per Phase 5 architecture guardrails, emotion, facial expression, accent, and inferred
personality are disabled by default and never contribute to employment suitability scores.
"""

import os
from typing import Any


async def detect_emotions(file_path: str) -> dict[str, Any]:
    """Return a neutral disabled payload unless explicitly enabled in configuration."""
    enabled = os.getenv("ENABLE_EMOTION_DETECTION", "false").strip().lower() == "true"
    _ = file_path  # Explicit unused reference; never leaks frames/media when disabled.
    if not enabled:
        return {
            "enabled": False,
            "source": [],
            "contributes_to_score": False,
            "emotion_profile": {
                "enabled": False,
                "primary_emotion": "disabled",
                "energy_level": "not_evaluated",
                "overall_confidence_signal": "not_evaluated",
                "contributes_to_score": False,
            },
            "timeline": [],
            "note": (
                "Emotion detection is disabled by default and excluded from scoring decisions."
            ),
        }

    return {
        "enabled": True,
        "source": [],
        "contributes_to_score": False,
        "emotion_profile": {
            "enabled": True,
            "primary_emotion": "not_evaluated",
            "energy_level": "not_evaluated",
            "overall_confidence_signal": "not_evaluated",
            "contributes_to_score": False,
        },
        "timeline": [],
        "note": (
            "Advisory emotion cues are informational only and never used in suitability scores."
        ),
    }
