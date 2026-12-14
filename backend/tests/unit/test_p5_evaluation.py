from evaluation.run_evaluation import run_synthetic_evaluation


def test_synthetic_ai_evaluation_harness() -> None:
    report = run_synthetic_evaluation()
    assert report.case_count == 3
    assert report.mean_wer == 0.0
    assert report.metric_exact_match_rate == 1.0
    assert report.schema_compliance_rate == 1.0
    assert report.evidence_grounding_rate == 1.0
    assert report.determinism_repeat_rate == 1.0
    assert report.injection_fence_pass_rate == 1.0
