"""Evaluation arithmetic uses mocked agents/retrieval, without a database or API."""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.documents import Document

from evaluation import run_eval as evaluation


@pytest.fixture()
def llm_data(monkeypatch, tmp_path):
    datasets = {
        "resumes.json": [
            {
                "id": "r1",
                "text": "resume",
                "expected_skills": ["Python", "SQL"],
                "projects": [],
                "experience": [],
            }
        ],
        "labels.json": {"r1:j1": "high", "r1:j2": "low"},
    }
    monkeypatch.setattr(evaluation, "_load", datasets.__getitem__)
    monkeypatch.setattr(evaluation.settings, "knowledge_base_dir", str(tmp_path))
    monkeypatch.setattr(evaluation.settings, "llm_output_mode", "structured")
    monkeypatch.setattr(evaluation.structured, "stats", Counter())
    (tmp_path / "sample_jobs.json").write_text(
        '[{"id":"j1","title":"A","company":"C","description":"D"},'
        '{"id":"j2","title":"B","company":"C","description":"D"}]'
    )
    return datasets


def test_retrieval_reports_overall_and_nonempty_quality(monkeypatch):
    cases = [
        {"query": query, "expected_sources": ["right"]}
        for query in ("hit", "miss", "empty")
    ]
    monkeypatch.setattr(evaluation, "_load", lambda _: cases)
    wrong = (Document(page_content="wrong", metadata={"source": "wrong"}), 0.9)
    right = (Document(page_content="right", metadata={"source": "right"}), 0.8)
    monkeypatch.setattr(
        evaluation.vector_store,
        "search",
        Mock(side_effect=[[wrong, right], [wrong], []]),
    )
    result = evaluation.eval_retrieval(k=3, sleep=0)
    assert result["queries"] == 3
    assert result["nonempty_results"] == 2
    assert result["empty_results"] == 1
    assert result["empty_result_rate"] == 0.333
    assert result["hit_rate@3"] == 0.333
    assert result["mrr"] == 0.167
    assert result["hit_rate@3_nonempty"] == 0.5
    assert result["mrr_nonempty"] == 0.25
    assert {"query": "empty", "got": []} in result["misses"]


@pytest.mark.parametrize("count", [0, 2])
def test_retrieval_empty_results_and_no_cases(monkeypatch, count):
    monkeypatch.setattr(
        evaluation,
        "_load",
        lambda _: [{"query": "q", "expected_sources": ["right"]} for _ in range(count)],
    )
    monkeypatch.setattr(evaluation.vector_store, "search", lambda *a, **kw: [])
    result = evaluation.eval_retrieval(k=3, sleep=0)
    assert result["hit_rate@3"] == (0.0 if count else None)
    assert result["mrr"] == (0.0 if count else None)
    assert result["hit_rate@3_nonempty"] is None
    assert result["mrr_nonempty"] is None
    assert result["empty_result_rate"] == (1.0 if count else None)


def test_llm_failures_reduce_overall_quality_even_without_parse_stats(
    llm_data, monkeypatch
):
    monkeypatch.setattr(
        evaluation,
        "run_resume_agent",
        Mock(
            side_effect=[
                SimpleNamespace(skills=["Python", "extra"]),
                ConnectionError("API unavailable"),
            ]
        ),
    )
    monkeypatch.setattr(
        evaluation,
        "run_job_matching_agent",
        Mock(
            side_effect=[
                SimpleNamespace(match_score=80),
                TimeoutError("API timeout"),
                SimpleNamespace(match_score=80),
                RuntimeError("execution failed"),
            ]
        ),
    )
    result = evaluation.eval_llm("structured", repeats=2, sleep=0)
    assert result["resume_attempts"] == 2
    assert result["resume_successes"] == result["resume_failures"] == 1
    assert result["resume_success_rate"] == 0.5
    assert result["skill_precision"] == result["skill_recall"] == 0.25
    assert result["skill_precision_successful"] == 0.5
    assert result["skill_recall_successful"] == 0.5
    assert result["match_attempts"] == 4
    assert result["match_successes"] == result["match_failures"] == 2
    assert result["match_success_rate"] == 0.5
    assert result["band_accuracy"] == 0.25
    assert result["band_accuracy_successful"] == 0.5
    assert result["pairs_with_multiple_successes"] == 0
    assert result["score_stdev_mean"] is None
    assert result["llm_calls"] == 0
    assert result["parse_failure_rate_final"] is None


def test_all_failed_llm_calls_have_zero_overall_and_undefined_success_quality(
    llm_data, monkeypatch
):
    monkeypatch.setattr(evaluation, "run_resume_agent", Mock(side_effect=RuntimeError))
    monkeypatch.setattr(
        evaluation, "run_job_matching_agent", Mock(side_effect=TimeoutError)
    )
    result = evaluation.eval_llm("structured", repeats=2, sleep=0)
    assert result["resume_failures"] == 2
    assert result["match_failures"] == 4
    for key in (
        "skill_precision",
        "skill_recall",
        "band_accuracy",
        "resume_success_rate",
        "match_success_rate",
    ):
        assert result[key] == 0.0
    for key in (
        "skill_precision_successful",
        "skill_recall_successful",
        "band_accuracy_successful",
        "score_stdev_mean",
        "pairs_spread_le_10",
    ):
        assert result[key] is None


def test_no_llm_cases_have_undefined_quality(llm_data):
    llm_data["resumes.json"] = []
    llm_data["labels.json"] = {}
    result = evaluation.eval_llm("structured", repeats=2, sleep=0)
    assert result["resume_attempts"] == result["match_attempts"] == 0
    assert result["resume_failures"] == result["match_failures"] == 0
    for key in (
        "skill_precision",
        "skill_recall",
        "band_accuracy",
        "resume_success_rate",
        "match_success_rate",
        "parse_failure_rate_first_attempt",
        "parse_failure_rate_final",
    ):
        assert result[key] is None


def test_successful_runs_preserve_quality_and_parse_metrics(llm_data, monkeypatch):
    def resume(_):
        evaluation.structured.stats.update(calls=1, first_attempt_failures=1, retries=1)
        return SimpleNamespace(skills=["Python", "SQL"])

    def match(*_):
        evaluation.structured.stats.update(calls=1)
        return SimpleNamespace(match_score=80)

    monkeypatch.setattr(evaluation, "run_resume_agent", resume)
    monkeypatch.setattr(evaluation, "run_job_matching_agent", match)
    result = evaluation.eval_llm("structured", repeats=2, sleep=0)
    assert result["resume_success_rate"] == result["match_success_rate"] == 1.0
    assert result["skill_precision"] == result["skill_precision_successful"] == 1.0
    assert result["skill_recall"] == result["skill_recall_successful"] == 1.0
    assert result["band_accuracy"] == result["band_accuracy_successful"] == 0.5
    assert result["pairs_with_multiple_successes"] == 2
    assert result["score_stdev_mean"] == 0.0
    assert result["pairs_spread_le_10"] == 1.0
    assert result["llm_calls"] == 6
    assert result["parse_failure_rate_first_attempt"] == 0.333
    assert result["parse_failure_rate_final"] == 0.0
    assert result["retries"] == 2


def test_evaluation_requires_positive_sample_parameters():
    with pytest.raises(ValueError, match="k"):
        evaluation.eval_retrieval(k=0, sleep=0)
    with pytest.raises(ValueError, match="repeats"):
        evaluation.eval_llm("structured", repeats=0, sleep=0)
