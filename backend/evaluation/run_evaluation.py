"""Synthetic AI evaluation harness measuring WER, metric accuracy, schema & evidence."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core.config import Settings
from app.modules.ai_pipeline.metrics import compute_communication_metrics
from app.modules.ai_pipeline.prompts import build_analysis_user_prompt
from app.modules.ai_pipeline.scorer import GeminiInterviewScorer

DEFAULT_DATASET_PATH = Path(__file__).parent / "synthetic_dataset.json"


def compute_word_error_rate(reference: str, hypothesis: str) -> float:
    """Compute standard Levenshtein Word Error Rate (WER) normalized by reference length."""
    ref_words = reference.lower().split()
    hyp_words = hypothesis.lower().split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0

    rows = len(ref_words) + 1
    cols = len(hyp_words) + 1
    dp = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        dp[i][0] = i
    for j in range(cols):
        dp[0][j] = j

    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
    return round(dp[-1][-1] / len(ref_words), 4)


@dataclass(slots=True)
class EvaluationReport:
    case_count: int
    mean_wer: float
    metric_exact_match_rate: float
    schema_compliance_rate: float
    evidence_grounding_rate: float
    determinism_repeat_rate: float
    injection_fence_pass_rate: float
    details: list[dict[str, Any]]


def run_synthetic_evaluation(dataset_path: Path = DEFAULT_DATASET_PATH) -> EvaluationReport:
    """Execute offline deterministic & schema evaluation across synthetic test cases."""
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = raw["cases"]
    cfg = Settings(_env_file=None, gemini_api_key="eval-key")

    wers: list[float] = []
    metric_matches = 0
    schema_passes = 0
    evidence_passes = 0
    repeat_passes = 0
    injection_passes = 0
    details: list[dict[str, Any]] = []

    for case in cases:
        wer = compute_word_error_rate(case["reference_transcript"], case["hypothesis_transcript"])
        wers.append(wer)

        computed = compute_communication_metrics(
            transcript=case["hypothesis_transcript"],
            segments=case["segments"],
            duration_seconds=case["duration_seconds"],
            settings=cfg,
        )
        expected = case["expected_metrics"]
        m_ok = all(
            computed.get(k) == v
            for k, v in expected.items()
            if k not in {"pause_count", "total_pause_seconds"}
        ) and (
            computed["pause_analysis"]["pause_count"] == expected["pause_count"]
            and computed["pause_analysis"]["total_pause_seconds"] == expected["total_pause_seconds"]
        )
        if m_ok:
            metric_matches += 1

        prompt = build_analysis_user_prompt(
            transcript=case["hypothesis_transcript"],
            job_role=case["job_role"],
            experience_level=case["experience_level"],
            metrics=computed,
        )
        fence_ok = (
            prompt.count("<UNTRUSTED_INTERVIEW_TRANSCRIPT>") == 1
            and prompt.count("</UNTRUSTED_INTERVIEW_TRANSCRIPT>") == 1
            and computed["emotion_profile"]["contributes_to_score"] is False
        )
        if fence_ok:
            injection_passes += 1

        class _StaticClient:
            class _Models:
                def __init__(self, payload: dict[str, Any]) -> None:
                    self._payload = payload

                def generate_content(self, **_kw: Any) -> Any:
                    return SimpleNamespace(text=json.dumps(self._payload))

            def __init__(self, payload: dict[str, Any]) -> None:
                self.models = self._Models(payload)

        scorer = GeminiInterviewScorer(
            settings=cfg,
            client=_StaticClient(case["mock_gemini_response"]),
            sleep_fn=lambda _s: None,
        )
        first = scorer.analyze(
            transcript=case["hypothesis_transcript"],
            job_role=case["job_role"],
            experience_level=case["experience_level"],
            metrics=computed,
        )
        second = scorer.analyze(
            transcript=case["hypothesis_transcript"],
            job_role=case["job_role"],
            experience_level=case["experience_level"],
            metrics=computed,
        )
        schema_ok = 0 <= first["overall_score"] <= 100 and first["requires_human_review"] is True
        if schema_ok:
            schema_passes += 1

        grounded = all(
            cite["transcript_quote"].lower() in case["hypothesis_transcript"].lower()
            for cite in first["supporting_evidence"]
        )
        if grounded and len(first["supporting_evidence"]) > 0:
            evidence_passes += 1

        if (
            first["overall_score"] == second["overall_score"]
            and first["scores"] == second["scores"]
        ):
            repeat_passes += 1

        details.append(
            {
                "id": case["id"],
                "wer": wer,
                "metrics_match": m_ok,
                "schema_ok": schema_ok,
                "evidence_grounded": grounded,
                "fence_ok": fence_ok,
            }
        )

    n = max(len(cases), 1)
    return EvaluationReport(
        case_count=len(cases),
        mean_wer=round(sum(wers) / n, 4),
        metric_exact_match_rate=round(metric_matches / n, 4),
        schema_compliance_rate=round(schema_passes / n, 4),
        evidence_grounding_rate=round(evidence_passes / n, 4),
        determinism_repeat_rate=round(repeat_passes / n, 4),
        injection_fence_pass_rate=round(injection_passes / n, 4),
        details=details,
    )


if __name__ == "__main__":
    summary = run_synthetic_evaluation()
    print(json.dumps(asdict(summary), indent=2))
