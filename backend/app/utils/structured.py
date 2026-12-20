"""Validated provider-native JSON output, bounded retries and failure accounting."""

from __future__ import annotations

import json
import logging
import math
from collections import Counter
from collections.abc import Sequence
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Lock
from typing import Any, TypeVar

from groq import APIConnectionError, APIStatusError
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import BaseMessage, SystemMessage
from pydantic import BaseModel, ValidationError
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from app.config import settings
from app.llm_quota import QuotaDeferred, coordinator
from app.models.llm_outputs import InterviewSetOut, ResumeOut, RoadmapOut
from app.utils.llm import extract_json, get_llm, response_text

logger = logging.getLogger("structured")
T = TypeVar("T", bound=BaseModel)
stats: Counter[str] = Counter()
_stats_lock = Lock()
_OUTPUT_CODES = {"tool_use_failed", "json_validate_failed"}
_OUTPUT_LIMITS = {
    "ResumeOut": 1200,
    "JobMatchOut": 450,
    "JobAnalysisOut": 650,
    "SkillGapOut": 450,
    "RoadmapOut": 1000,
    "InterviewSetOut": 1400,
    "EvaluationOut": 600,
    "RouteOut": 350,
}
_completion_limit: ContextVar[int | None] = ContextVar("completion_limit", default=None)


class StructuredOutputError(Exception):
    """The model returned nothing usable."""


class ModelRefusalError(Exception):
    """The provider declined the request; retries must not bypass refusals."""


def _count(**values: int) -> None:
    with _stats_lock:
        stats.update(values)


def strict_json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """Constrain every nested object, including definitions referenced by $ref."""
    result = schema.model_json_schema()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            node.pop("default", None)
            if node.get("type") == "object" or "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(result)
    return result


def _groq_request(schema, messages, invoke, *, model_name: str):
    cap = min(
        _completion_limit.get() or _OUTPUT_LIMITS.get(schema.__name__, 1000),
        settings.llm_max_output_tokens,
    )
    # This is a conservative estimate, reconciled with returned usage. No prompt
    # text is stored in the shared quota table.
    payload = json.dumps([str(message.content) for message in messages]) + json.dumps(
        strict_json_schema(schema)
    )
    estimate = math.ceil(len(payload.encode("utf-8")) / 3) + cap + 64
    try:
        reservation = (
            coordinator.reserve(estimate, model=model_name)
            if settings.quota_enabled
            else None
        )
    except QuotaDeferred as exc:
        _count(quota_admission_deferrals=1)
        logger.warning(
            "groq_admission_deferred model=%s schema=%s retry_after_seconds=%d estimated_tokens=%d",
            model_name,
            schema.__name__,
            exc.retry_after_seconds,
            estimate,
        )
        raise
    _count(api_attempts=1)
    try:
        response = invoke(cap)
    except APIStatusError as exc:
        if exc.status_code == 429:
            delay = _retry_after(exc)
            _count(provider_throttle_events=1)
            logger.warning(
                "groq_provider_429 model=%s schema=%s retry_after_seconds=%s",
                model_name,
                schema.__name__,
                delay,
            )
            if reservation:
                coordinator.settle(reservation, 0)
                coordinator.observe_limit(exc, delay, model=model_name)
                raise QuotaDeferred(delay or 5) from exc
        raise
    else:
        if reservation:
            usage = response.usage_metadata or response.response_metadata.get(
                "token_usage", {}
            )
            total = usage.get("total_tokens") if isinstance(usage, dict) else None
            coordinator.settle(reservation, total)
        return response
    finally:
        if reservation and not reservation.settled:
            coordinator.settle(reservation, None)


def _call_structured(
    schema: type[T], messages: Sequence[BaseMessage], temperature: float
) -> T:
    if settings.llm_provider == "groq":
        model_name = settings.groq_model
        fast_model = settings.groq_fast_model
        fallback_model = ""
        if schema in (ResumeOut, RoadmapOut) and fast_model:
            model_name = fast_model
            if schema is ResumeOut:
                fallback_model = settings.groq_model
        elif schema is InterviewSetOut:
            fallback_model = fast_model
        # Bind the native API format directly: older langchain-groq versions
        # silently turn method="json_schema" back into function calling.
        if settings.groq_structured_output == "json_schema":
            format_: dict[str, Any] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": strict_json_schema(schema),
                },
            }
            request_messages = list(messages)
        else:
            format_ = {"type": "json_object"}
            request_messages = [
                SystemMessage(
                    content="Return a JSON object matching this schema: "
                    + json.dumps(schema.model_json_schema())
                ),
                *messages,
            ]

        def request(name: str):
            model = get_llm(temperature, model_name=name)
            return _groq_request(
                schema,
                request_messages,
                lambda cap: model.bind(
                    response_format=format_, max_completion_tokens=cap
                ).invoke(request_messages),
                model_name=name,
            )

        try:
            response = request(model_name)
        except QuotaDeferred as primary:
            if not fallback_model or fallback_model == model_name:
                raise
            try:
                response = request(fallback_model)
            except QuotaDeferred as alternate:
                raise min(
                    primary, alternate, key=lambda exc: exc.retry_after_seconds
                ) from None
        if response.additional_kwargs.get("refusal"):
            raise ModelRefusalError("Provider refused structured generation")
        if response.response_metadata.get("finish_reason") == "length":
            raise StructuredOutputError("Structured response was truncated")
        text = response_text(response)
        if not text.strip():
            raise StructuredOutputError("Provider returned empty structured output")
        return schema.model_validate_json(text)
    result = get_llm(temperature).with_structured_output(schema).invoke(messages)
    if result is None:
        raise StructuredOutputError("Provider returned no structured output")
    return result if isinstance(result, schema) else schema.model_validate(result)


def _call_legacy(
    schema: type[T], messages: Sequence[BaseMessage], temperature: float
) -> T:
    request_messages = [
        SystemMessage(
            content="Return only JSON matching "
            + json.dumps(schema.model_json_schema())
        ),
        *messages,
    ]
    model = get_llm(temperature)
    response = (
        _groq_request(
            schema,
            request_messages,
            lambda cap: model.invoke(request_messages, max_completion_tokens=cap),
            model_name=settings.groq_model,
        )
        if settings.llm_provider == "groq"
        else model.invoke(request_messages)
    )
    text = response_text(response)
    try:
        return schema.model_validate(extract_json(text))
    except ValueError as exc:
        raise StructuredOutputError("Could not parse model output") from exc


def _output_error(exc: BaseException) -> bool:
    if isinstance(exc, (StructuredOutputError, OutputParserException, ValidationError)):
        return True
    if isinstance(exc, APIStatusError) and exc.status_code == 400:
        body = exc.body if isinstance(exc.body, dict) else {}
        error = body.get("error", body)
        return isinstance(error, dict) and error.get("code") in _OUTPUT_CODES
    return False


def _retry_after(exc: BaseException) -> float | None:
    if not isinstance(exc, APIStatusError):
        return None
    value = exc.response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(0.0, (date - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _retryable(exc: BaseException) -> bool:
    after = _retry_after(exc)
    if after is not None and after > settings.llm_retry_max_wait_seconds:
        return False  # Surface the limit rather than retrying earlier than allowed.
    return (
        _output_error(exc)
        or isinstance(exc, APIConnectionError)
        or (
            isinstance(exc, APIStatusError)
            and (exc.status_code in {408, 409, 429} or exc.status_code >= 500)
        )
    )


def _wait(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    after = _retry_after(exc) if exc else None
    return (
        after if after is not None else min(0.5 * 2 ** (state.attempt_number - 1), 8.0)
    )


def invoke_json(
    schema: type[T], messages: Sequence[BaseMessage], temperature: float = 0.2
) -> T:
    _count(calls=1)
    structured = settings.llm_output_mode == "structured"
    call = _call_structured if structured else _call_legacy
    attempts = settings.llm_max_attempts if structured else 1
    attempt_no = 0
    output_limit = min(
        _OUTPUT_LIMITS.get(schema.__name__, 1000), settings.llm_max_output_tokens
    )

    def attempt() -> T:
        nonlocal attempt_no, output_limit
        attempt_no += 1
        _count(attempts=1)
        token = _completion_limit.set(output_limit)
        try:
            return call(schema, messages, temperature)
        except QuotaDeferred:
            _count(deferred_calls=1)
            raise
        except Exception as exc:
            if isinstance(exc, StructuredOutputError) and "truncated" in str(exc):
                output_limit = min(output_limit * 2, settings.llm_max_output_tokens)
            output = _output_error(exc)
            _count(
                **{"output_error_attempts" if output else "execution_error_attempts": 1}
            )
            if attempt_no == 1:
                _count(first_attempt_execution_failures=1)
                if output:
                    _count(first_attempt_failures=1)
            raise
        finally:
            _completion_limit.reset(token)

    def before_sleep(state: RetryCallState) -> None:
        _count(retries=1)
        exc = state.outcome.exception() if state.outcome else None
        logger.warning("Retrying model request after %s", type(exc).__name__)

    retryer = Retrying(
        retry=retry_if_exception(_retryable),
        stop=stop_after_attempt(attempts),
        wait=_wait,
        before_sleep=before_sleep,
        reraise=True,
    )
    try:
        result = retryer(attempt)
        _count(successes=1)
        return result
    except QuotaDeferred:
        raise
    except Exception as exc:
        _count(final_execution_failures=1)
        if _output_error(exc):
            _count(final_failures=1)
        raise
