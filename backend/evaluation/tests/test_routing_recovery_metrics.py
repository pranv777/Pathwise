import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from evaluation.checkpoint_token_benchmark import summarize_pairs, token_reduction
from evaluation.routing_benchmark import route_metrics, schedule_cases

ROOT = Path(__file__).parents[1] / "data" / "routing_v1"


def test_routing_dataset_is_frozen_balanced_and_covers_conversation_followups():
    content = (ROOT / "cases.json").read_bytes().replace(b"\r\n", b"\n")
    frozen = json.loads((ROOT / "manifest.json").read_text())
    cases = json.loads(content)
    assert hashlib.sha256(content).hexdigest() == frozen["sha256_LF"]
    assert len(cases) == len({case["id"] for case in cases}) == 120
    assert Counter(case["expected"] for case in cases) == frozen["classes"]
    for route in frozen["classes"]:
        group = [case for case in cases if case["expected"] == route]
        assert Counter(case["category"] for case in group) == {
            "direct": 12,
            "contrast": 4,
            "context": 4,
        }
        assert all(
            bool(case["history"]) == (case["category"] == "context") for case in group
        )
    schedule = schedule_cases(cases)
    for offset in range(0, len(schedule), 6):
        assert {case["expected"] for case in schedule[offset : offset + 6]} == set(
            frozen["classes"]
        )


def test_macro_f1_keeps_failed_calls_in_their_class_denominator():
    rows = [
        {"expected": "a", "prediction": "a"},
        {"expected": "a"},
        {"expected": "b", "prediction": "b"},
    ]
    scores = route_metrics(rows, ["a", "b"])
    assert scores["accuracy"] == pytest.approx(2 / 3)
    assert scores["macro_f1"] == pytest.approx((2 / 3 + 1) / 2)
    assert scores["confusion_matrix"]["a"]["failed"] == 1
    assert route_metrics([], ["a", "b"])["macro_f1"] is None


def test_recovery_only_and_whole_attempt_savings_have_distinct_denominators():
    result = token_reduction(100, 150, 300)
    assert result["recovery_only_reduction"] == 0.5
    assert result["including_initial_work_reduction"] == 0.375
    assert token_reduction(100, 400, 300)["recovery_only_reduction"] < 0
    with pytest.raises(ValueError):
        token_reduction(100, 0, 0)


def test_pairs_use_weighted_token_totals_and_exclude_unfinished_comparisons():
    trials = [
        {
            "completed": True,
            "completed_stages_not_repeated": True,
            "phases": {
                "prefix": {"tokens": 100},
                "recovery": {"tokens": 100},
                "restart": {"tokens": 200},
            },
        },
        {
            "completed": True,
            "completed_stages_not_repeated": True,
            "phases": {
                "prefix": {"tokens": 100},
                "recovery": {"tokens": 100},
                "restart": {"tokens": 800},
            },
        },
        {"completed": False},
    ]
    result = summarize_pairs(trials)
    assert result["completed_pairs"] == 2
    assert result["recovery_only_reduction"] == 0.8
    assert summarize_pairs([{"completed": False}]) is None
