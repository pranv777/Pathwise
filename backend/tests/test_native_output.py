import json
from unittest.mock import MagicMock

import httpx
import pytest
from groq import APIConnectionError, APIStatusError, BadRequestError, RateLimitError
from langchain_core.messages import AIMessage

from app.agents.job_matching_agent import run_job_analysis
from app.config import settings
from app.models.llm_outputs import JobMatchOut, ResumeOut
from app.models.schemas import JobListing, StudentProfile
from app.utils import structured

GOOD = {
    "match_score": 70,
    "matched_skills": [],
    "missing_skills": [],
    "rationale": "Evidence",
}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "groq")
    monkeypatch.setattr(settings, "groq_structured_output", "json_schema")
    monkeypatch.setattr(settings, "llm_output_mode", "structured")
    monkeypatch.setattr(settings, "llm_max_attempts", 2)
    monkeypatch.setattr(structured, "_wait", lambda _: 0)
    structured.stats.clear()
    yield
    structured.stats.clear()


def provider_error(status, code=None, headers=None):
    response = httpx.Response(
        status,
        headers=headers,
        request=httpx.Request("POST", "https://provider.example"),
    )
    cls = (
        BadRequestError
        if status == 400
        else RateLimitError
        if status == 429
        else APIStatusError
    )
    return cls(
        "Provider request failed", response=response, body={"error": {"code": code}}
    )


def test_native_format_bypasses_function_calling_and_validates_json(monkeypatch):
    model = MagicMock()
    model.bind.return_value.invoke.return_value = AIMessage(content=json.dumps(GOOD))
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    assert structured._call_structured(JobMatchOut, [], 0.2) == JobMatchOut(**GOOD)
    model.with_structured_output.assert_not_called()
    format_ = model.bind.call_args.kwargs["response_format"]
    assert format_["type"] == "json_schema"
    assert format_["json_schema"]["strict"] is True
    assert format_["json_schema"]["schema"]["additionalProperties"] is False


def test_combined_job_analysis_uses_one_structured_request(monkeypatch):
    model = MagicMock()
    model.bind.return_value.invoke.return_value = AIMessage(
        content=json.dumps(
            {
                **GOOD,
                "missing_skills": ["Docker", "Redis"],
                "explanation": "Docker is required and Redis is optional.",
            }
        )
    )
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    search = MagicMock(return_value=[])
    monkeypatch.setattr("app.agents.job_matching_agent.search", search)
    job = JobListing(
        id="1",
        title="Intern",
        company="Acme",
        description="Docker required, Redis optional",
    )
    match, gap = run_job_analysis(StudentProfile(skills=["Python"]), job)

    search.assert_called_once()
    model.bind.return_value.invoke.assert_called_once()
    assert model.bind.call_args.kwargs["response_format"]["json_schema"]["name"] == (
        "JobAnalysisOut"
    )
    assert match.match_score == 70
    assert match.missing_skills == gap.priority_order == ["Docker", "Redis"]


def test_nested_schema_is_strict_without_mutating_pydantic_schema():
    schema = structured.strict_json_schema(ResumeOut)
    for obj in (schema, schema["$defs"]["EducationOut"]):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
    assert "additionalProperties" not in ResumeOut.model_json_schema()


@pytest.mark.parametrize(
    "message",
    [
        AIMessage(content=""),
        AIMessage(
            content=json.dumps(GOOD), response_metadata={"finish_reason": "length"}
        ),
    ],
)
def test_empty_or_truncated_outputs_are_recoverable(monkeypatch, message):
    model = MagicMock()
    model.bind.return_value.invoke.return_value = message
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    with pytest.raises(structured.StructuredOutputError):
        structured._call_structured(JobMatchOut, [], 0.2)


def test_refusals_are_not_retried(monkeypatch):
    model = MagicMock()
    model.bind.return_value.invoke.return_value = AIMessage(
        content="", additional_kwargs={"refusal": "Declined"}
    )
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    with pytest.raises(structured.ModelRefusalError):
        structured.invoke_json(JobMatchOut, [])
    assert model.bind.return_value.invoke.call_count == 1
    assert structured.stats["final_execution_failures"] == 1


@pytest.mark.parametrize(
    "error",
    [
        provider_error(400, "tool_use_failed"),
        provider_error(400, "json_validate_failed"),
        provider_error(429, headers={"retry-after": "1"}),
        provider_error(503),
        APIConnectionError(request=httpx.Request("POST", "https://provider.example")),
    ],
)
def test_recognized_output_and_transient_provider_errors_retry(monkeypatch, error):
    call = MagicMock(side_effect=[error, JobMatchOut(**GOOD)])
    monkeypatch.setattr(structured, "_call_structured", call)
    assert structured.invoke_json(JobMatchOut, []).match_score == 70
    assert call.call_count == 2
    assert structured.stats["retries"] == 1
    assert structured.stats["first_attempt_execution_failures"] == 1
    assert structured.stats["final_execution_failures"] == 0


@pytest.mark.parametrize(
    "error", [provider_error(401), provider_error(400, "invalid_request_error")]
)
def test_permanent_provider_errors_are_counted_without_retry(monkeypatch, error):
    call = MagicMock(side_effect=error)
    monkeypatch.setattr(structured, "_call_structured", call)
    with pytest.raises(APIStatusError):
        structured.invoke_json(JobMatchOut, [])
    assert call.call_count == 1
    assert structured.stats["final_execution_failures"] == 1
    assert structured.stats["final_failures"] == 0


def test_long_retry_after_surfaces_limit_instead_of_retrying_too_early(monkeypatch):
    monkeypatch.setattr(settings, "llm_retry_max_wait_seconds", 10)
    error = provider_error(429, headers={"retry-after": "20"})
    call = MagicMock(side_effect=error)
    monkeypatch.setattr(structured, "_call_structured", call)
    with pytest.raises(RateLimitError):
        structured.invoke_json(JobMatchOut, [])
    assert call.call_count == 1


def test_output_failures_are_counted_after_exhausting_retry_budget(monkeypatch):
    monkeypatch.setattr(
        structured,
        "_call_structured",
        MagicMock(side_effect=provider_error(400, "tool_use_failed")),
    )
    with pytest.raises(BadRequestError):
        structured.invoke_json(JobMatchOut, [])
    assert structured.stats["attempts"] == 2
    assert structured.stats["output_error_attempts"] == 2
    assert structured.stats["final_failures"] == 1
    assert structured.stats["final_execution_failures"] == 1


def test_retry_after_is_parsed_for_seconds_and_http_dates():
    assert (
        structured._retry_after(provider_error(429, headers={"retry-after": "2.5"}))
        == 2.5
    )
    assert (
        structured._retry_after(
            provider_error(
                429, headers={"retry-after": "Sat, 01 Jan 2000 00:00:00 GMT"}
            )
        )
        == 0
    )
    assert (
        structured._retry_after(provider_error(429, headers={"retry-after": "invalid"}))
        is None
    )


def test_json_object_compatibility_mode_does_not_enable_tools(monkeypatch):
    monkeypatch.setattr(settings, "groq_structured_output", "json_object")
    model = MagicMock()
    model.bind.return_value.invoke.return_value = AIMessage(content=json.dumps(GOOD))
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    assert structured._call_structured(JobMatchOut, [], 0.2).match_score == 70
    assert model.bind.call_args.kwargs["response_format"] == {"type": "json_object"}
    messages = model.bind.return_value.invoke.call_args.args[0]
    assert "match_score" in messages[0].content


def test_truncated_output_retries_with_larger_completion_budget(monkeypatch):
    model = MagicMock()
    model.bind.return_value.invoke.side_effect = [
        AIMessage(content="{}", response_metadata={"finish_reason": "length"}),
        AIMessage(content=json.dumps(GOOD)),
    ]
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    structured.invoke_json(JobMatchOut, [])
    assert [
        call.kwargs["max_completion_tokens"] for call in model.bind.call_args_list
    ] == [450, 900]


def test_admission_deferral_is_not_an_execution_or_output_failure(monkeypatch):
    from app.llm_quota import QuotaDeferred

    monkeypatch.setattr(settings, "quota_enabled", True)
    admission = MagicMock()
    admission.reserve.side_effect = QuotaDeferred(15)
    monkeypatch.setattr(structured, "coordinator", admission)
    model = MagicMock()
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    with pytest.raises(QuotaDeferred):
        structured.invoke_json(JobMatchOut, [])
    model.bind.assert_not_called()
    assert structured.stats["deferred_calls"] == 1
    assert structured.stats["quota_admission_deferrals"] == 1
    assert structured.stats["provider_throttle_events"] == 0
    assert structured.stats["api_attempts"] == 0
    assert structured.stats["final_execution_failures"] == 0


def test_success_settles_reservation_with_reported_token_usage(monkeypatch):
    from app.llm_quota import Reservation

    monkeypatch.setattr(settings, "quota_enabled", True)
    admission = MagicMock()
    reservation = Reservation("test", 1000)
    admission.reserve.return_value = reservation
    admission.settle.side_effect = lambda r, _: setattr(r, "settled", True)
    monkeypatch.setattr(structured, "coordinator", admission)
    model = MagicMock()
    model.bind.return_value.invoke.return_value = AIMessage(
        content=json.dumps(GOOD),
        usage_metadata={"input_tokens": 80, "output_tokens": 20, "total_tokens": 100},
    )
    monkeypatch.setattr(structured, "get_llm", lambda _: model)
    structured.invoke_json(JobMatchOut, [])
    admission.settle.assert_called_once_with(reservation, 100)
