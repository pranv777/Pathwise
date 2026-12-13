import pytest

from evaluation.resume_benchmark import (
    classification_metrics,
    keyword_search,
    percentile,
    retrieval_metrics,
    skill_metrics,
)
from evaluation.workflow_benchmark import summarize


def test_resume_macro_f1_includes_failed_attempts():
    result = skill_metrics(
        [
            {"success": True, "precision": 0.5, "recall": 1, "f1": 2 / 3},
            {"success": False},
        ]
    )
    assert result["successes"] == 1
    assert result["precision"] == 0.25
    assert result["recall"] == 0.5
    assert result["f1"] == pytest.approx(1 / 3)


def test_confusion_matrix_and_macro_f1_include_failed_predictions():
    result = classification_metrics(
        [
            {"success": False, "expected": "low"},
            {"success": True, "expected": "medium", "predicted": "high"},
            {"success": True, "expected": "high", "predicted": "high"},
        ]
    )
    assert result["accuracy"] == pytest.approx(1 / 3)
    assert result["macro_f1"] == pytest.approx(2 / 9)
    assert result["confusion_matrix"]["low"]["failed"] == 1
    assert result["per_class"]["low"]["support"] == 1


def test_recall_counts_all_relevant_sources_and_empty_queries():
    result = retrieval_metrics(
        [
            {"expected_sources": ["a", "b"], "hits": ["wrong", "a", "a"]},
            {"expected_sources": ["c"], "hits": []},
        ],
        "hits",
    )
    assert result["hit_rate@3"] == 0.5
    assert result["recall@3"] == 0.25
    assert result["mrr"] == 0.25
    assert result["empty_results"] == 1


def test_keyword_baseline_filters_document_types():
    docs = [
        {"source": "a", "doc_type": "career_guide", "text": "python python"},
        {"source": "b", "doc_type": "interview_prep", "text": "python interview"},
    ]
    assert keyword_search("python", docs, "interview_prep") == ["b"]
    assert keyword_search("unseen", docs, None) == []


def test_workflow_latency_does_not_hide_failures_or_mix_denominators():
    rows = [
        {"success": True, "seconds": 10, "checkpoint_verified": True},
        {"success": True, "seconds": 20},
        {"success": False, "seconds": 1},
    ]
    result = summarize(rows)
    assert result["success_rate"] == pytest.approx(2 / 3)
    assert result["median_successful_seconds"] == 15
    assert result["p95_successful_seconds"] == 19.5
    assert result["median_all_attempts_seconds"] == 10
    assert result["checkpoint_read_and_replay_checks_passed"] == 1
    assert (
        summarize([{"success": False, "seconds": 1}])["p95_successful_seconds"] is None
    )


def test_percentiles_are_interpolated_and_empty_samples_are_undefined():
    assert percentile([4, 1, 3, 2], 0.5) == 2.5
    assert percentile([4, 1, 3, 2], 0.95) == 3.85
    assert percentile([], 0.95) is None
