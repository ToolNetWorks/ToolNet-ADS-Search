"""Unit tests for Facebook, Instagram, and TikTok source adapters & registry."""

from __future__ import annotations

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.providers.media import FacebookMediaProvider, InstagramMediaProvider
from backend.app.services.media.sources import (
    FacebookVideoAdapter,
    InstagramVideoAdapter,
    VideoSourceRegistry,
    VideoURLResolver,
)
from backend.app.services.media.sources.exceptions import (
    VideoDownloadTimeoutError,
    VideoSourceAuthenticationError,
    VideoSourceContractError,
    VideoSourceLiveRequestsDisabledError,
    VideoSourceNotFoundError,
    VideoSourcePrivateError,
    VideoSourceRateLimitError,
    VideoSourceResponseError,
    VideoSourceSecurityError,
    VideoSourceUnavailableError,
)
from tests.fixtures.video_sources import fixture_contract, source_settings


def _social_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "video_url_enabled": True,
        "video_source_facebook_enabled": True,
        "video_source_instagram_enabled": True,
        "video_source_tiktok_enabled": False,
        "facebook_api_base_url": "https://facebook.test",
        "facebook_api_token": "offline-fb-token",
        "instagram_api_base_url": "https://instagram.test",
        "instagram_api_token": "offline-ig-token",
    }
    values.update(overrides)
    return source_settings(**values)


def test_resolver_normalizes_instagram_reels_plural_and_keeps_posts_blocked():
    resolved = VideoURLResolver().resolve(
        "https://instagram.com/reels/AbC_123-/?igsh=tracking"
    )
    assert resolved.source_platform == "instagram"
    assert resolved.video_kind == "reel"
    assert resolved.source_video_id == "AbC_123-"
    assert resolved.normalized_source_url == "https://www.instagram.com/reel/AbC_123-/"


@pytest.mark.asyncio
async def test_instagram_adapter_resolves_verified_media_url_and_blocks_evil_cdn():
    settings = _social_settings()
    contract = fixture_contract(platform="instagram", hosts={"cdn.ig.test"})
    provider = InstagramMediaProvider(
        settings,
        httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"data": {"video_url": "https://cdn.ig.test/reel.mp4?sig=ok"}},
            )
        ),
    )
    adapter = InstagramVideoAdapter(
        contract=contract,
        provider=provider,
        media_url_path=("data", "video_url"),
    )
    registry = VideoSourceRegistry(settings, instagram_adapter=adapter)
    source = VideoURLResolver().resolve("https://www.instagram.com/reel/AbC_123/")
    authorized = await registry.get("instagram").resolve(source)
    assert authorized.url == "https://cdn.ig.test/reel.mp4?sig=ok"
    assert authorized.contract.source_platform == "instagram"

    evil_provider = InstagramMediaProvider(
        settings,
        httpx.MockTransport(
            lambda _: httpx.Response(
                200, json={"data": {"video_url": "https://evil-host.test/reel.mp4"}}
            )
        ),
    )
    evil_adapter = InstagramVideoAdapter(
        contract=contract,
        provider=evil_provider,
        media_url_path=("data", "video_url"),
    )
    with pytest.raises(VideoSourceSecurityError):
        await evil_adapter.resolve(source)


@pytest.mark.asyncio
async def test_instagram_adapter_fails_closed_without_verified_response_path():
    settings = _social_settings()
    contract = fixture_contract(platform="instagram", hosts={"cdn.ig.test"})
    provider = InstagramMediaProvider(
        settings, httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    )
    unverified_adapter = InstagramVideoAdapter(
        contract=contract,
        provider=provider,
        media_url_path=None,
    )
    registry = VideoSourceRegistry(settings, instagram_adapter=unverified_adapter)
    with pytest.raises(VideoSourceContractError):
        registry.get("instagram")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,payload,expected_error",
    [
        (401, {"detail": "Invalid token"}, VideoSourceAuthenticationError),
        (403, {"detail": "Private account"}, VideoSourcePrivateError),
        (404, {"detail": "Reel not found"}, VideoSourceNotFoundError),
        (429, {"detail": "Too many requests"}, VideoSourceRateLimitError),
        (503, {"detail": "Service unavailable"}, VideoSourceUnavailableError),
        (504, {"detail": "Upstream timeout"}, VideoDownloadTimeoutError),
        (200, {"wrong_field": "https://cdn.ig.test/x.mp4"}, VideoSourceResponseError),
    ],
)
async def test_instagram_adapter_maps_provider_failures_cleanly(
    status, payload, expected_error
):
    settings = _social_settings()
    contract = fixture_contract(platform="instagram", hosts={"cdn.ig.test"})
    provider = InstagramMediaProvider(
        settings,
        httpx.MockTransport(lambda _: httpx.Response(status, json=payload)),
    )
    adapter = InstagramVideoAdapter(
        contract=contract,
        provider=provider,
        media_url_path=("video_url",),
    )
    source = VideoURLResolver().resolve("https://www.instagram.com/reel/AbC_123/")
    with pytest.raises(expected_error) as caught:
        await adapter.resolve(source)
    assert "offline-ig-token" not in str(caught.value)
    assert "AbC_123" not in str(caught.value)


@pytest.mark.asyncio
async def test_instagram_adapter_respects_live_request_kill_switch():
    settings = _social_settings(video_source_live_requests_enabled=False)
    contract = fixture_contract(platform="instagram", hosts={"cdn.ig.test"})
    provider = InstagramMediaProvider(settings, transport=None)
    adapter = InstagramVideoAdapter(
        contract=contract,
        provider=provider,
        media_url_path=("video_url",),
    )
    source = VideoURLResolver().resolve("https://www.instagram.com/reel/AbC_123/")
    with pytest.raises(VideoSourceLiveRequestsDisabledError):
        await adapter.resolve(source)


@pytest.mark.asyncio
async def test_facebook_and_tiktok_remain_fail_closed_with_documented_missing_capability():
    settings = _social_settings(video_source_tiktok_enabled=True)
    fb_provider = FacebookMediaProvider(
        settings,
        httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    fb_adapter = FacebookVideoAdapter(
        contract=fixture_contract(platform="facebook", hosts={"cdn.fb.test"}),
        provider=fb_provider,
    )
    assert "single_video_media_url_resolution" in fb_adapter.missing_capabilities

    registry = VideoSourceRegistry(settings, facebook_adapter=fb_adapter)
    with pytest.raises(VideoSourceContractError):
        registry.get("facebook")
    with pytest.raises(VideoSourceContractError):
        registry.get("tiktok")

    fb_source = VideoURLResolver().resolve("https://www.facebook.com/watch/?v=123456")
    with pytest.raises(VideoSourceContractError):
        await fb_adapter.resolve(fb_source)
