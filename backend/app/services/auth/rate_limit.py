"""Bounded in-memory and PostgreSQL rate limiters (TASK 15)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.session import session_transaction
from backend.app.repositories.users import RateLimitRepository
from backend.app.services.auth.exceptions import AuthRateLimitExceededError

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class RateLimitPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope_prefix: str = Field(min_length=1, max_length=64)
    limit: int = Field(ge=1, le=100_000)
    window_seconds: int = Field(ge=1, le=86_400)


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    reset_at: datetime


class RateLimiterProtocol(Protocol):
    async def check_and_consume(
        self,
        *,
        policy: RateLimitPolicy,
        subject_key: str,
        now: datetime | None = None,
    ) -> RateLimitResult: ...


class InMemoryRateLimiter(RateLimiterProtocol):
    """Deterministic instance-scoped fixed-window rate limiter for offline tests."""

    def __init__(self) -> None:
        self._windows: dict[tuple[str, int, int], int] = {}

    async def check_and_consume(
        self,
        *,
        policy: RateLimitPolicy,
        subject_key: str,
        now: datetime | None = None,
    ) -> RateLimitResult:
        utc_now = (now or datetime.now(UTC)).astimezone(UTC)
        epoch = int(utc_now.timestamp())
        window_epoch = (epoch // policy.window_seconds) * policy.window_seconds
        reset_at = datetime.fromtimestamp(window_epoch, tz=UTC) + timedelta(
            seconds=policy.window_seconds
        )
        key = (f"{policy.scope_prefix}:{subject_key}", policy.window_seconds, window_epoch)
        next_count = self._windows.get(key, 0) + 1
        self._windows[key] = next_count
        allowed = next_count <= policy.limit
        remaining = max(0, policy.limit - next_count)
        retry_after = max(1, int((reset_at - utc_now).total_seconds()))
        return RateLimitResult(
            allowed=allowed,
            limit=policy.limit,
            remaining=remaining,
            retry_after_seconds=retry_after,
            reset_at=reset_at,
        )


class PostgresRateLimiter(RateLimiterProtocol):
    """Atomic PostgreSQL-backed fixed-window rate limiter."""

    def __init__(self, *, session_factory: SessionFactory | None = None) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction

    async def check_and_consume(
        self,
        *,
        policy: RateLimitPolicy,
        subject_key: str,
        now: datetime | None = None,
    ) -> RateLimitResult:
        utc_now = (now or datetime.now(UTC)).astimezone(UTC)
        scope_key = f"{policy.scope_prefix}:{subject_key}"
        async with self._session_factory() as session:
            count, reset_at = await RateLimitRepository(session).increment_window(
                scope_key=scope_key,
                window_seconds=policy.window_seconds,
                now=utc_now,
            )
        allowed = count <= policy.limit
        remaining = max(0, policy.limit - count)
        retry_after = max(1, int((reset_at - utc_now).total_seconds()))
        return RateLimitResult(
            allowed=allowed,
            limit=policy.limit,
            remaining=remaining,
            retry_after_seconds=retry_after,
            reset_at=reset_at,
        )


async def enforce_rate_limit(
    limiter: RateLimiterProtocol,
    *,
    policy: RateLimitPolicy,
    subject_key: str,
    now: datetime | None = None,
) -> RateLimitResult:
    result = await limiter.check_and_consume(
        policy=policy, subject_key=subject_key, now=now
    )
    if not result.allowed:
        raise AuthRateLimitExceededError()
    return result
