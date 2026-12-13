import httpx
import pytest

from evaluation import workflow_benchmark as benchmark


def simulate(monkeypatch, *, wait=5, fail=False, deadline=180):
    clock = [0.0]
    monkeypatch.setattr(benchmark.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(
        benchmark.time,
        "sleep",
        lambda seconds: clock.__setitem__(0, clock[0] + seconds),
    )
    real_client = httpx.Client
    resumes = []
    checkpoints = []
    upload_calls = 0
    stage = 0

    def handler(request):
        nonlocal upload_calls, stage
        assert request.headers["Authorization"] == "Bearer dedicated-test-token"
        clock[0] += 0.1
        if request.url.path == "/api/resume/upload":
            upload_calls += 1
            if upload_calls == 1:
                return httpx.Response(429, headers={"retry-after": "2"})
            return httpx.Response(200, json={"profile": {"skills": ["Python"]}})
        if request.url.path.endswith("/resume"):
            import json

            checkpoints.append(json.loads(request.content)["checkpoint_id"])
            resumes.append(request)
            stage += 1
        steps = ["job_analysis", "skill_gaps", "learning", "interview"]
        state = {
            "id": "saved-plan",
            "checkpoint_id": str(max(0, stage - 1)),
            "completed_steps": steps[: max(0, stage - 1)],
            "next_step": steps[min(3, max(0, stage - 1))],
            "status": "ready",
        }
        if stage == 1:
            state.update(status="waiting", retry_after_seconds=wait)
        elif stage >= 5:
            state.update(status="completed", completed_steps=steps)
        elif stage == 2 and fail:
            state.update(status="failed", error="Saved step failed")
        return httpx.Response(200, json=state)

    monkeypatch.setattr(
        benchmark.httpx,
        "Client",
        lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)),
    )
    row = benchmark.run_case(
        {"id": "r1", "text": "Synthetic"},
        {"id": "j1"},
        "https://pathwise.example",
        bearer_token="dedicated-test-token",
        deadline_seconds=deadline,
    )
    return row, checkpoints


def test_quota_waits_count_in_elapsed_and_saved_checkpoint_reused(monkeypatch):
    row, checkpoints = simulate(monkeypatch)
    assert row["success"]
    assert row["wait_seconds"] == 7
    assert row["seconds"] > 7
    assert checkpoints[:3] == ["0", "0", "1"]
    assert "dedicated-test-token" not in str(row)


def test_waiting_past_deadline_is_failed_attempt(monkeypatch):
    row, checkpoints = simulate(monkeypatch, wait=500, deadline=20)
    assert row["success"] is False
    assert row["seconds"] == pytest.approx(20)
    assert row["error_type"] == "TimeoutError"
    assert len(checkpoints) == 1


def test_failed_stage_not_replaced_by_later_success(monkeypatch):
    row, checkpoints = simulate(monkeypatch, fail=True)
    assert not row["success"]
    assert row["error_type"] == "WorkflowStageFailed"
    assert len(checkpoints) == 2


def test_summary_keeps_failures_and_distinguishes_twenty_second_slo():
    result = benchmark.summarize(
        [
            {"success": True, "seconds": 10},
            {"success": True, "seconds": 30},
            {"success": False, "seconds": 180},
        ]
    )
    assert result["attempts"] == 3
    assert result["success_rate"] == pytest.approx(2 / 3)
    assert result["success_within_20_seconds_rate"] == pytest.approx(1 / 3)
    assert result["p95_all_attempts_seconds"] > result["p95_successful_seconds"]


def test_remote_run_never_uses_local_jwt_signing():
    with pytest.raises(ValueError, match="dedicated test-account"):
        benchmark.run_case({"id": "r"}, {"id": "j"}, "https://pathwise.example")
