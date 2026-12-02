"""Offline HTTP Mock tests for Facebook & Instagram media source providers."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import LiveRequestsDisabledError
from backend.app.providers.media import (
    FacebookMediaProvider,
    InstagramMediaProvider,
    MediaProviderAuthError,
    MediaProviderConfigurationError,
    MediaProviderNotFoundError,
    MediaProviderPrivateError,
    MediaProviderRateLimitError,
    MediaProviderResponseError,
    MediaProviderTimeoutError,
    MediaProviderUnavailableError,
)


def _facebook_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "facebook_api_base_url": "https://facebook.test",
        "facebook_api_token": "offline-fb-token",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _instagram_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "instagram_api_base_url": "https://instagram.test",
        "instagram_api_token": "offline-ig-token",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_facebook_provider_verified_endpoints_and_api_key_header():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "service": "facebook-data-api"})
        if request.url.path == "/ready":
            return httpx.Response(200, json={"status": "ready", "engine": "http-only"})
        assert request.headers.get("X-API-Key") == "offline-fb-token"
        if request.url.path == "/v1/facebook/uid":
            return httpx.Response(
                200,
                json={
                    "source": "facebook",
                    "uid": "100064512345678",
                    "kind": "page",
                    "method": "html_meta",
                    "resolved_url": "https://www.facebook.com/examplepage",
                },
            )
        if request.url.path == "/page/details":
            return httpx.Response(
                200,
                json={
                    "uid": "100064512345678",
                    "reels_page_id": "ZmFrZV9yZWVsc19wYWdl",
                    "name": "Example Store",
                    "username": "examplestore",
                    "profile_url": "https://www.facebook.com/examplestore",
                    "profile_picture": None,
                    "followers": 1200,
                    "description": None,
                    "category": "Shopping & retail",
                    "resolved": True,
                    "status": "ok",
                },
            )
        if request.url.path == "/v1/facebook/reels":
            body = json.loads(request.content) if request.method == "POST" else None
            assert body is None or body["url"] == "https://www.facebook.com/examplestore"
            return httpx.Response(
                200,
                json={
                    "source": "facebook",
                    "uid": "100064512345678",
                    "uid_method": "html_meta",
                    "total": 1,
                    "reels": ["https://www.facebook.com/reel/123456789/"],
                    "scan": {
                        "scrolls": 1,
                        "elapsed_ms": 42,
                        "stop_reason": "limit_reached",
                        "complete": True,
                    },
                    "warnings": [],
                },
            )
        if request.url.path == "/page/reels":
            return httpx.Response(
                200,
                json={
                    "reels_page_id": "ZmFrZV9yZWVsc19wYWdl",
                    "total": 1,
                    "items": [
                        {
                            "id": "123456789",
                            "url": "https://www.facebook.com/reel/123456789/",
                            "caption": "Demo reel",
                            "owner_uid": "100064512345678",
                            "created_at": "2026-12-01T00:00:00Z",
                            "thumbnail": None,
                        }
                    ],
                    "pagination": {
                        "has_more": False,
                        "next_cursor": None,
                        "complete": True,
                        "stop_reason": "end",
                    },
                },
            )
        raise AssertionError(f"Unexpected path {request.url.path}")

    provider = FacebookMediaProvider(_facebook_settings(), httpx.MockTransport(handler))
    assert provider.SUPPORTS_SINGLE_VIDEO_DOWNLOAD is False
    assert "single_video_media_url_resolution" in provider.MISSING_CAPABILITIES
    assert (await provider.health())["status"] == "ok"
    assert (await provider.ready())["status"] == "ready"
    assert "X-API-Key" not in requests[0].headers
    uid = await provider.get_uid("https://www.facebook.com/examplestore")
    assert uid.uid == "100064512345678"
    details = await provider.get_page_details("https://www.facebook.com/examplestore")
    assert details.reels_page_id == "ZmFrZV9yZWVsc19wYWdl"
    reels = await provider.get_reels(
        "https://www.facebook.com/examplestore", limit=10, method="POST"
    )
    assert reels.reels == ["https://www.facebook.com/reel/123456789/"]
    page_reels = await provider.get_page_reels("ZmFrZV9yZWVsc19wYWdl", limit=5)
    assert page_reels.items[0].id == "123456789"


@pytest.mark.asyncio
async def test_instagram_provider_verified_endpoints_and_header():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/ready":
            return httpx.Response(200, json={"status": "ready", "provider_mode": "session"})
        assert request.headers.get("x-api-key") == "offline-ig-token"
        if request.url.path == "/reel/details":
            assert request.url.params["url"] == "https://www.instagram.com/reel/AbC_123/"
            return httpx.Response(
                200,
                json={"media_id": "9988", "video_url": "https://cdn.test/reel.mp4"},
            )
        if request.url.path == "/v1/instagram/media/9988":
            return httpx.Response(200, json={"id": "9988", "media_type": "VIDEO"})
        if request.url.path == "/v1/instagram/session/status":
            return httpx.Response(200, json={"healthy": True})
        raise AssertionError(f"Unexpected path {request.url.path}")

    provider = InstagramMediaProvider(_instagram_settings(), httpx.MockTransport(handler))
    assert provider.RESPONSE_SCHEMA_VERIFIED_IN_OPENAPI is False
    assert (await provider.ready())["provider_mode"] == "session"
    assert (await provider.get_session_status(probe=True))["healthy"] is True
    detail = await provider.get_reel_details(
        url="https://www.instagram.com/reel/AbC_123/"
    )
    assert detail["video_url"] == "https://cdn.test/reel.mp4"
    media = await provider.get_media_detail("9988")
    assert media["media_type"] == "VIDEO"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,body,expected",
    [
        (401, {"detail": "Invalid API key"}, MediaProviderAuthError),
        (403, {"detail": "invalid_api_key"}, MediaProviderAuthError),
        (403, {"detail": "Private reel requires login"}, MediaProviderPrivateError),
        (404, {"detail": "Reel not found"}, MediaProviderNotFoundError),
        (429, {"detail": "Rate limit exceeded"}, MediaProviderRateLimitError),
        (503, {"detail": "Upstream unavailable"}, MediaProviderUnavailableError),
        (504, {"detail": "Gateway timeout"}, MediaProviderTimeoutError),
        (200, {"is_private": True}, MediaProviderPrivateError),
        (200, {"requires_login": True}, MediaProviderPrivateError),
        (200, {"resolved": False, "status": "not_found"}, MediaProviderNotFoundError),
        (200, {"ok": False, "error": "rate_limited", "retry_after": "30"}, MediaProviderRateLimitError),
    ],
)
async def test_instagram_provider_error_classification_and_sanitization(
    status, body, expected
):
    provider = InstagramMediaProvider(
        _instagram_settings(),
        httpx.MockTransport(lambda _: httpx.Response(status, json=body)),
    )
    with pytest.raises(expected) as caught:
        await provider.get_reel_details(
            url="https://www.instagram.com/reel/Secret_123/?token=leaked"
        )
    assert "offline-ig-token" not in str(caught.value)
    assert "Secret_123" not in str(caught.value)
    assert "Private reel" not in str(caught.value)


@pytest.mark.asyncio
async def test_facebook_provider_domain_errors_and_network_failures():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/page/details":
            return httpx.Response(
                200,
                json={
                    "uid": "",
                    "reels_page_id": None,
                    "name": None,
                    "username": None,
                    "profile_url": "https://www.facebook.com/privatepage",
                    "profile_picture": None,
                    "followers": None,
                    "description": None,
                    "category": None,
                    "resolved": False,
                    "status": "private_or_login_required",
                },
            )
        if request.url.path == "/v1/facebook/reels":
            return httpx.Response(
                200,
                json={
                    "source": "facebook",
                    "total": 0,
                    "reels": [],
                    "scan": {"scrolls": 0, "elapsed_ms": 5, "stop_reason": "rate_limited"},
                    "warnings": ["throttled"],
                    "upstream_status": 429,
                    "retry_after": "60",
                },
            )
        raise httpx.ConnectError("upstream down", request=request)

    provider = FacebookMediaProvider(_facebook_settings(), httpx.MockTransport(handler))
    with pytest.raises(MediaProviderPrivateError):
        await provider.get_page_details("https://www.facebook.com/privatepage")
    with pytest.raises(MediaProviderRateLimitError):
        await provider.get_reels("https://www.facebook.com/somepage")
    with pytest.raises(MediaProviderUnavailableError):
        await provider.get_uid("https://www.facebook.com/somepage")


@pytest.mark.asyncio
async def test_provider_configuration_path_safety_and_live_gate():
    live_blocked = InstagramMediaProvider(_instagram_settings(), transport=None)
    with pytest.raises(LiveRequestsDisabledError):
        await live_blocked.get_reel_details(url="https://www.instagram.com/reel/AbC/")

    missing_token = InstagramMediaProvider(
        _instagram_settings(instagram_api_token=None),
        httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    with pytest.raises(MediaProviderConfigurationError):
        await missing_token.get_reel_details(url="https://www.instagram.com/reel/AbC/")

    bad_url = FacebookMediaProvider(
        _facebook_settings(facebook_api_base_url="http://insecure.test"),
        httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    with pytest.raises(MediaProviderConfigurationError):
        await bad_url.get_uid("https://www.facebook.com/somepage")

    traversal_guard = InstagramMediaProvider(
        _instagram_settings(),
        httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    with pytest.raises(MediaProviderResponseError):
        await traversal_guard.get_media_detail("../secret")


def test_settings_and_env_example_preserve_safe_defaults_without_secrets():
    defaults = Settings(_env_file=None)
    assert defaults.video_source_live_requests_enabled is False
    assert defaults.facebook_api_base_url == ""
    assert defaults.facebook_api_token is None
    assert defaults.instagram_api_base_url == ""
    assert defaults.instagram_api_token is None
    assert defaults.tiktok_api_base_url == ""
    assert defaults.tiktok_api_token is None
    assert defaults.has_facebook_api_token is False
    assert defaults.has_instagram_api_token is False
    assert defaults.has_tiktok_api_token is False

    env_example = (Path(__file__).resolve().parents[2] / ".env.example").read_text(
        encoding="utf-8"
    )
    assert "VISION_API_BASE_URL=https://api.toolnet.tech/v1" in env_example
    assert "VISION_MODEL=toolnet-ads-search" in env_example
    assert "VIDEO_SELECTED_FRAMES=3" in env_example
    assert "FACEBOOK_API_BASE_URL=https://facebook-data-api.onrender.com" in env_example
    assert "INSTAGRAM_API_BASE_URL=https://instagram-api-27y8.onrender.com" in env_example
    assert "FACEBOOK_API_TOKEN=\n" in env_example
    assert "INSTAGRAM_API_TOKEN=\n" in env_example
    assert "TIKTOK_API_TOKEN=\n" in env_example
    assert "VIDEO_SOURCE_LIVE_REQUESTS_ENABLED=false" in env_example
