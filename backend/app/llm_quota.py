"""Database-coordinated admission control; never sleep inside an HTTP request."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, Float, String, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.db import Base, SessionLocal
from app.config import settings


class QuotaDeferred(Exception):
    def __init__(self, retry_after_seconds: float):
        self.retry_after_seconds = max(1, math.ceil(retry_after_seconds))
        super().__init__("Model request is waiting for provider capacity")


class ProviderQuota(Base):
    __tablename__ = "provider_quota"
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    minute_tokens: Mapped[float] = mapped_column(Float)
    day_tokens: Mapped[float] = mapped_column(Float)
    minute_requests: Mapped[float] = mapped_column(Float)
    day_requests: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@dataclass
class Reservation:
    key: str
    tokens: int
    settled: bool = False


class QuotaCoordinator:
    def __init__(self, sessions: Any = None, clock: Any = None):
        self.sessions = sessions or SessionLocal
        self.clock = clock

    def _now(self, db):
        return self.clock() if self.clock else db.scalar(select(func.clock_timestamp()))

    def _limits(self):
        return {
            "minute_tokens": (settings.groq_tokens_per_minute, 60),
            "day_tokens": (settings.groq_tokens_per_day, 86400),
            "minute_requests": (settings.groq_requests_per_minute, 60),
            "day_requests": (settings.groq_requests_per_day, 86400),
        }

    def _row(self, db, key):
        now = self._now(db)
        db.execute(
            insert(ProviderQuota)
            .values(
                key=key,
                updated_at=now,
                **{name: capacity for name, (capacity, _) in self._limits().items()},
            )
            .on_conflict_do_nothing(index_elements=[ProviderQuota.key])
        )
        row = db.scalar(
            select(ProviderQuota).where(ProviderQuota.key == key).with_for_update()
        )
        now = self._now(db)
        elapsed = max(0, (now - row.updated_at).total_seconds())
        for name, (capacity, period) in self._limits().items():
            setattr(
                row,
                name,
                min(capacity, getattr(row, name) + elapsed * capacity / period),
            )
        row.updated_at = now
        return row, now

    def reserve(self, tokens: int, *, model: str | None = None) -> Reservation:
        if tokens < 1 or tokens > min(
            settings.groq_tokens_per_minute, settings.groq_tokens_per_day
        ):
            raise ValueError(
                "Model request exceeds the configured token budget; reduce input/output size"
            )
        key = "groq:" + (model or settings.groq_model)
        wait = 0.0
        with self.sessions.begin() as db:
            row, now = self._row(db, key)
            if row.blocked_until and row.blocked_until > now:
                wait = (row.blocked_until - now).total_seconds()
            for name, (capacity, period) in self._limits().items():
                needed = tokens if name.endswith("tokens") else 1
                wait = max(wait, (needed - getattr(row, name)) * period / capacity)
            if wait <= 0:
                for name in self._limits():
                    needed = tokens if name.endswith("tokens") else 1
                    setattr(row, name, getattr(row, name) - needed)
        # Raising outside the transaction preserves refills and shared cooldown.
        if wait > 0:
            raise QuotaDeferred(wait)
        return Reservation(key, tokens)

    def settle(self, reservation: Reservation, actual_tokens: int | None) -> None:
        if reservation.settled:
            return
        # Unknown usage stays charged conservatively (e.g. a lost response).
        actual = reservation.tokens if actual_tokens is None else max(0, actual_tokens)
        with self.sessions.begin() as db:
            row, _ = self._row(db, reservation.key)
            for name in ("minute_tokens", "day_tokens"):
                capacity = self._limits()[name][0]
                setattr(
                    row,
                    name,
                    min(capacity, getattr(row, name) + reservation.tokens - actual),
                )
        reservation.settled = True

    def observe_limit(
        self, error: Any, retry_after: float | None, *, model: str | None = None
    ) -> None:
        key = "groq:" + (model or settings.groq_model)
        with self.sessions.begin() as db:
            row, now = self._row(db, key)
            until = now + timedelta(seconds=max(1, retry_after or 5))
            row.blocked_until = max(row.blocked_until or now, until)
            headers = error.response.headers
            for header, name in (
                ("x-ratelimit-remaining-tokens", "minute_tokens"),
                ("x-ratelimit-remaining-requests", "day_requests"),
            ):
                try:
                    if header in headers:
                        setattr(
                            row,
                            name,
                            min(getattr(row, name), max(0, float(headers[header]))),
                        )
                except ValueError:
                    pass
            # Daily token remaining is not in response headers. Extract numbers
            # from the provider's error, without storing its account identifiers.
            body = error.body if isinstance(error.body, dict) else {}
            detail = body.get("error", body)
            message = str(detail.get("message", "")) if isinstance(detail, dict) else ""
            numbers = re.search(r"Limit\s+([0-9.]+).*?Used\s+([0-9.]+)", message)
            if "tokens per day" in message.lower() and numbers:
                available = max(0, float(numbers[1]) - float(numbers[2]))
                row.day_tokens = min(row.day_tokens, available)


coordinator = QuotaCoordinator()
