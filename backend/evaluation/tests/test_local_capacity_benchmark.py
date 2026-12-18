import httpx

from evaluation.local_capacity_benchmark import UsageObserver


def test_observer_counts_reported_usage_without_retaining_model_content():
    observer = UsageObserver()
    observer.observe(
        httpx.Response(
            200,
            json={
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                },
                "choices": [{"message": {"content": "private resume content"}}],
            },
        )
    )
    snapshot = observer.snapshot()
    assert snapshot["tokens"]["total_tokens"] == 15
    assert snapshot["provider_http_statuses"] == {"200": 1}
    assert "private resume content" not in str(snapshot)


def test_minute_limit_does_not_trigger_daily_stop_but_daily_limit_does():
    observer = UsageObserver()
    for message, expected in (
        ("tokens per minute: busy", False),
        ("tokens per day: account identifier private", True),
    ):
        observer.observe(httpx.Response(429, json={"error": {"message": message}}))
        assert observer.snapshot()["daily_limit_seen"] is expected
    assert "account identifier" not in str(observer.snapshot())


def test_invalid_or_missing_usage_remains_absent_instead_of_inventing_tokens():
    observer = UsageObserver()
    observer.observe(httpx.Response(502, text="Upstream unavailable"))
    observer.observe(httpx.Response(200, json={"usage": {"total_tokens": None}}))
    assert observer.snapshot()["tokens"] == {}
