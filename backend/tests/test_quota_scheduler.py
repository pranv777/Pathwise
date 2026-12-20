from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.llm_quota import ProviderQuota, QuotaCoordinator, QuotaDeferred


@pytest.fixture()
def quota(isolated_database, monkeypatch):
    ProviderQuota.__table__.create(isolated_database)
    for name, value in {
        "groq_tokens_per_minute": 100,
        "groq_tokens_per_day": 1000,
        "groq_requests_per_minute": 10,
        "groq_requests_per_day": 100,
    }.items():
        monkeypatch.setattr(settings, name, value)
    clock = [datetime.now(UTC)]
    sessions = sessionmaker(bind=isolated_database)
    return QuotaCoordinator(sessions, lambda: clock[0]), clock


def test_atomic_reservations_across_coordinators(quota):
    coordinator, _ = quota

    def attempt(_):
        other = QuotaCoordinator(coordinator.sessions, coordinator.clock)
        try:
            other.reserve(70)
            return True
        except QuotaDeferred as exc:
            assert exc.retry_after_seconds == 24
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [False, True]


def test_actual_usage_refunded_once_and_refill_persists(quota):
    coordinator, clock = quota
    reservation = coordinator.reserve(90)
    coordinator.settle(reservation, 20)
    coordinator.settle(reservation, 0)
    coordinator.reserve(80)
    with pytest.raises(QuotaDeferred):
        coordinator.reserve(1)
    clock[0] += timedelta(seconds=6)
    QuotaCoordinator(coordinator.sessions, coordinator.clock).reserve(10)


def test_unknown_usage_stays_charged_and_deferred_does_not_charge(quota):
    coordinator, clock = quota
    reservation = coordinator.reserve(100)
    coordinator.settle(reservation, None)
    with pytest.raises(QuotaDeferred):
        coordinator.reserve(50)
    clock[0] += timedelta(seconds=30)
    coordinator.reserve(50)


def test_shared_cooldown_and_daily_headers(quota):
    coordinator, clock = quota
    error = SimpleNamespace(
        response=SimpleNamespace(
            headers={
                "x-ratelimit-remaining-tokens": "80",
                "x-ratelimit-remaining-requests": "0",
            }
        ),
        body={"error": {"message": "tokens per day: Limit 1000 Used 990"}},
    )
    coordinator.observe_limit(error, 15)
    other = QuotaCoordinator(coordinator.sessions, coordinator.clock)
    with pytest.raises(QuotaDeferred) as caught:
        other.reserve(20)
    # RPD header is a daily request balance, not a per-minute request balance.
    assert caught.value.retry_after_seconds == 864
    clock[0] += timedelta(seconds=864)
    other.reserve(20)


def test_oversized_requests_rejected_without_reservation(quota):
    coordinator, _ = quota
    with pytest.raises(ValueError, match="exceeds"):
        coordinator.reserve(101)
    coordinator.reserve(100)


def test_quota_and_provider_cooldowns_are_independent_per_model(quota):
    coordinator, clock = quota
    coordinator.reserve(100, model="primary")
    with pytest.raises(QuotaDeferred):
        coordinator.reserve(1, model="primary")
    reservation = coordinator.reserve(100, model="alternate")
    coordinator.settle(reservation, 5)
    coordinator.reserve(95, model="alternate")

    error = SimpleNamespace(response=SimpleNamespace(headers={}), body={})
    coordinator.observe_limit(error, 120, model="alternate")
    clock[0] += timedelta(seconds=60)
    coordinator.reserve(100, model="primary")
    with pytest.raises(QuotaDeferred) as caught:
        coordinator.reserve(1, model="alternate")
    assert caught.value.retry_after_seconds == 60


def test_shared_block_survives_new_coordinator(quota):
    coordinator, clock = quota
    coordinator.observe_limit(
        SimpleNamespace(
            response=SimpleNamespace(headers={}), body={"error": "unusual"}
        ),
        30,
    )
    with pytest.raises(QuotaDeferred) as caught:
        QuotaCoordinator(coordinator.sessions, coordinator.clock).reserve(1)
    assert caught.value.retry_after_seconds == 30
    clock[0] += timedelta(seconds=30)
    coordinator.reserve(1)
