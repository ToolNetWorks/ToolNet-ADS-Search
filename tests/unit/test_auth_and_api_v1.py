"""Offline unit tests for Auth security, rate limiting, and /api/v1 boundaries (TASK 15)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.api.v1 import deps
from backend.app.core.config import Settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.main import create_app
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.auth import (
    AuthRateLimitExceededError,
    InMemoryRateLimiter,
    InvalidCredentialsError,
    RateLimitPolicy,
    SessionRevokedError,
    decode_access_token,
    enforce_rate_limit,
    hash_password,
    issue_access_token,
    verify_password,
)
from backend.app.services.history_favorites import SearchHistoryPage

FIXED_NOW = datetime(2026, 12, 2, 14, 0, 0, tzinfo=UTC)


def test_argon2_password_hash_and_fail_closed_verify() -> None:
    hashed = hash_password("StrongPass123!")
    assert hashed != "StrongPass123!"
    assert hashed.startswith("$argon2")
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass", hashed) is False
    assert verify_password("StrongPass123!", "corrupt-hash") is False


def test_jwt_issue_decode_expiry_and_fail_closed_secret() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    uid, tid, sid = uuid4(), uuid4(), uuid4()

    with pytest.raises(ConfigurationError):
        issue_access_token(
            settings=settings,
            user_id=uid,
            tenant_id=tid,
            session_id=sid,
            role="customer",
            now=FIXED_NOW,
        )

    secret = "test-only-jwt-signing-key-at-least-32-bytes"
    token, ttl_secs = issue_access_token(
        settings=settings,
        explicit_secret=secret,
        user_id=uid,
        tenant_id=tid,
        session_id=sid,
        role="admin",
        now=FIXED_NOW,
        ttl_minutes=15,
    )
    assert ttl_secs == 900

    claims = decode_access_token(
        token, settings=settings, explicit_secret=secret, now=FIXED_NOW + timedelta(minutes=5)
    )
    assert claims == {
        "user_id": str(uid),
        "tenant_id": str(tid),
        "session_id": str(sid),
        "role": "admin",
    }

    with pytest.raises(SessionRevokedError):
        decode_access_token(
            token,
            settings=settings,
            explicit_secret=secret,
            now=FIXED_NOW + timedelta(minutes=16),
        )

    with pytest.raises(InvalidCredentialsError):
        decode_access_token(
            token + "tamper",
            settings=settings,
            explicit_secret=secret,
            now=FIXED_NOW,
        )


@pytest.mark.asyncio
async def test_in_memory_rate_limiter_enforces_fixed_window() -> None:
    limiter = InMemoryRateLimiter()
    policy = RateLimitPolicy(scope_prefix="login", limit=2, window_seconds=60)
    r1 = await enforce_rate_limit(limiter, policy=policy, subject_key="user-a", now=FIXED_NOW)
    r2 = await enforce_rate_limit(limiter, policy=policy, subject_key="user-a", now=FIXED_NOW)
    assert r1.remaining == 1
    assert r2.remaining == 0

    with pytest.raises(AuthRateLimitExceededError):
        await enforce_rate_limit(limiter, policy=policy, subject_key="user-a", now=FIXED_NOW)

    # Window reset allows fresh request cleanly
    r_next = await enforce_rate_limit(
        limiter, policy=policy, subject_key="user-a", now=FIXED_NOW + timedelta(seconds=61)
    )
    assert r_next.allowed is True
    assert r_next.remaining == 1


def test_api_v1_requires_authentication_for_protected_routes_offline() -> None:
    app = create_app()
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["database"] == "not_checked"

        protected = [
            ("GET", "/api/v1/users/me"),
            ("GET", "/api/v1/history"),
            ("GET", "/api/v1/favorites"),
            ("GET", "/api/v1/campaigns/drafts"),
            ("POST", "/api/v1/search/local"),
            ("GET", "/api/v1/discovery/library"),
            ("GET", "/api/v1/analytics/growth-overview"),
            ("POST", "/api/v1/media/ads/inspect"),
        ]
        for method, path in protected:
            resp = client.request(method, path)
            assert resp.status_code == 401, (method, path, resp.text)
            assert resp.json()["error"]["code"] == "AUTHENTICATION_ERROR"
            assert resp.headers["X-Request-ID"]


def test_api_v1_authenticated_dependency_delegates_cleanly() -> None:
    app = create_app()
    actor = AuthenticatedActor(
        tenant_id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        role="customer",
        email="customer@example.com",
        full_name="Customer Test",
    )
    mock_history = AsyncMock()
    mock_history.list_history = AsyncMock(
        return_value=SearchHistoryPage(items=(), returned_count=0, has_more=False)
    )

    app.dependency_overrides[deps.get_current_actor] = lambda: actor
    app.dependency_overrides[deps.get_actor_entitlements] = (
        lambda: deps.ActorEntitlementBundle()
    )
    app.dependency_overrides[deps.get_history_service] = lambda: mock_history
    try:
        with TestClient(app) as client:
            resp = client.get("/api/v1/history")
            assert resp.status_code == 200
            body = resp.json()
            assert body["returned_count"] == 0
            assert body["api_requests_made"] == 0
            assert body["ai_requests_made"] == 0
    finally:
        app.dependency_overrides.clear()
