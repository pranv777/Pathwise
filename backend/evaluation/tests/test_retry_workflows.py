import pytest

from evaluation.retry_workflows import history, select_failed


def source():
    return {
        "workflow": {
            "cohorts": {
                "1": {
                    "rows": [{"success": True}, {"success": False}],
                    "agent_execution": {"failure_types": {"RateLimitError": 1}},
                },
                "2": {
                    "rows": [{"success": False}, {"success": False}],
                    "agent_execution": {"failure_types": {"RateLimitError": 2}},
                },
            }
        }
    }


def test_only_confirmed_quota_failures_are_selected():
    selected = select_failed(source())
    assert [task["original_index"] for task in selected["1"]] == [1]
    assert [task["original_index"] for task in selected["2"]] == [0, 1]


def test_mixed_failure_causes_cannot_silently_be_called_quota_retries():
    report = source()
    report["workflow"]["cohorts"]["2"]["agent_execution"]["failure_types"] = {
        "BadRequestError": 2
    }
    with pytest.raises(ValueError, match="exclusively"):
        select_failed(report)


def test_successful_retries_do_not_erase_original_failures():
    retries = {
        "1": {"rows": [{"original_index": 1, "success": True}]},
        "2": {
            "rows": [
                {"original_index": 0, "success": True},
                {"original_index": 1, "success": True},
            ]
        },
    }
    result = history(source(), retries)
    assert result["original_failures"] == 3
    assert result["retry_successes"] == 3
    assert result["all_successes"] == 4
    assert result["all_attempts"] == 7
    assert result["all_attempt_success_rate"] == pytest.approx(4 / 7)
    assert result["eventually_completed_scenarios"] == result["distinct_scenarios"] == 4
