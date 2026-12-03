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
    hash_password_async,
    issue_access_token,
    verify_password,
    verify_password_async,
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


@pytest.mark.asyncio
async def test_argon2_async_helpers_roundtrip_without_blocking_loop() -> None:
    import asyncio

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        for _ in range(5):
            ticks += 1
            await asyncio.sleep(0.001)

    ticker_task = asyncio.create_task(ticker())
    hashed = await hash_password_async("StrongPass123!")
    assert await verify_password_async("StrongPass123!", hashed) is True
    assert await verify_password_async("WrongPass123!", hashed) is False
    await ticker_task
    assert ticks == 5


@pytest.mark.asyncio
async def test_proxy_headers_isolate_rate_limits_across_docker_nginx_bridge() -> None:
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    limiter = InMemoryRateLimiter()
    trusted = "172.31.254.2"

    async def echo_client_app(scope, receive, send):
        client_host = scope.get("client", ("", 0))[0]
        body = client_host.encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    wrapped = ProxyHeadersMiddleware(echo_client_app, trusted_hosts=trusted)

    # Only the isolated nginx proxy-network address may supply forwarded client IPs.
    async def call_via_peer(peer_ip: str, forwarded_for: str) -> str:
        captured: list[bytes] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.body":
                captured.append(message["body"])

        await wrapped(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/auth/register",
                "headers": [(b"x-forwarded-for", forwarded_for.encode("ascii"))],
                "client": (peer_ip, 54321),
                "scheme": "http",
            },
            receive,
            send,
        )
        return b"".join(captured).decode("utf-8")

    # Trusted Docker bridge proxy preserves real client IPs
    ip_a = await call_via_peer("172.31.254.2", "203.0.113.10")
    ip_b = await call_via_peer("172.31.254.2", "198.51.100.22")
    assert ip_a == "203.0.113.10"
    assert ip_b == "198.51.100.22"

    # Untrusted external IP cannot spoof X-Forwarded-For
    untrusted_ip = await call_via_peer("198.51.100.99", "203.0.113.10")
    assert untrusted_ip == "198.51.100.99"
    untrusted_container = await call_via_peer("172.18.0.5", "203.0.113.10")
    assert untrusted_container == "172.18.0.5"

    # Register policy per resolved IP allows separate users independently
    reg_policy = RateLimitPolicy(scope_prefix="auth_register", limit=1, window_seconds=3600)
    await enforce_rate_limit(limiter, policy=reg_policy, subject_key=ip_a, now=FIXED_NOW)
    with pytest.raises(AuthRateLimitExceededError):
        await enforce_rate_limit(limiter, policy=reg_policy, subject_key=ip_a, now=FIXED_NOW)
    res_b = await enforce_rate_limit(limiter, policy=reg_policy, subject_key=ip_b, now=FIXED_NOW)
    assert res_b.allowed is True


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


def test_api_v1_requires_authentication_for_protected_routes_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.core.config import get_settings

    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:3001"
    )
    get_settings.cache_clear()
    app = create_app()
    try:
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
                headers = None
                if method == "POST":
                    csrf = "valid-offline-csrf-test-value"
                    headers = {
                        "Origin": "http://localhost:3000",
                        "X-CSRF-Token": csrf,
                        "Cookie": f"__Host-toolnet-customer-csrf={csrf}",
                    }
                resp = client.request(method, path, headers=headers)
                assert resp.status_code == 401, (method, path, resp.text)
                assert resp.json()["error"]["code"] == "AUTHENTICATION_ERROR"
                assert resp.headers["X-Request-ID"]

            bearer = client.get(
                "/api/v1/users/me",
                headers={"Authorization": "Bearer not-a-cookie-session"},
            )
            assert bearer.status_code == 401
    finally:
        get_settings.cache_clear()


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
