"""Offline tests for Ultra-Lightweight ADS Media Downloader (TASK 04.4)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Response

from backend.app.api.error_handlers import register_error_handlers
from backend.app.core.config import Settings
from backend.app.providers.gateway.client import GatewayClient
from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.schemas.media_download import (
    MediaDownloadActorContext,
    MediaDownloadEntitlementSpec,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.media import _runtime as media_runtime
from backend.app.services.media.downloads import (
    AdMediaDownloadService,
    CdnHostGrant,
    InMemoryMediaDownloadLedger,
    MediaDownloadConcurrencyError,
    MediaDownloadEntitlementError,
    MediaDownloadQuotaExceededError,
    MediaDownloadRequest,
    MediaDownloadSizeLimitError,
    MediaDownloadUnavailableError,
)
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.vision.client import OpenAICompatibleVisionClient

FIXED_NOW = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def forbid_proxy_ffmpeg_ai_and_gateway(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Ultra-lightweight downloader must never proxy, run FFmpeg, AI, or Gateway")

    monkeypatch.setattr(media_runtime, "run_process", forbidden)
    monkeypatch.setattr(VideoDownloadService, "download", forbidden)
    monkeypatch.setattr(OpenAICompatibleVisionClient, "analyze", forbidden)
    monkeypatch.setattr(OpenAICompatibleVisionClient, "analyze_frames", forbidden)
    monkeypatch.setattr(GatewayClient, "search_ads", forbidden)


def _policy(provider: str = "toolzerhub", **overrides: object) -> SourceStoragePolicy:
    values: dict[str, object] = {
        "provider": provider,
        "storage_right": "storable",
        "retention_policy": "until_expiry",
        "retention_period_days": 30,
        "permission_status": "verified",
        "permission_reference": f"fixture-permission-{provider}",
        "allow_creative_urls": True,
        "allowed_countries": frozenset({"VN"}),
    }
    values.update(overrides)
    return SourceStoragePolicy(**values)  # type: ignore[arg-type]


def _grant(provider: str = "toolzerhub", **overrides: object) -> CdnHostGrant:
    values: dict[str, object] = {
        "provider": provider,
        "allowed_media_hosts": frozenset({"video.cdn.test", "img.cdn.test"}),
        "allows_media_download": True,
        "supports_direct_cdn_download": True,
        "supports_http_302_redirect": True,
        "supports_url_refresh": False,
        "contract_reference": f"fixture-cdn-contract-{provider}",
        "permission_reference": f"fixture-cdn-permission-{provider}",
    }
    values.update(overrides)
    return CdnHostGrant(**values)  # type: ignore[arg-type]


def _actor(**entitlement_overrides: object) -> MediaDownloadActorContext:
    return MediaDownloadActorContext(
        tenant_id=uuid4(),
        user_id=uuid4(),
        entitlements=MediaDownloadEntitlementSpec(**entitlement_overrides),  # type: ignore[arg-type]
    )


def _service(
    *,
    provider: str = "toolzerhub",
    policy: SourceStoragePolicy | None = None,
    grant: CdnHostGrant | None = None,
    refresh_callback=None,
) -> AdMediaDownloadService:
    policies = {provider: policy or _policy(provider)}
    grants = {provider: grant or _grant(provider)}
    return AdMediaDownloadService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        policy_registry=SourcePolicyRegistry(policies),
        cdn_grants=grants,
        ledger=InMemoryMediaDownloadLedger(),
        refresh_callback=refresh_callback,
        clock=lambda: FIXED_NOW,
    )


def _rich_ad(provider: str = "toolzerhub") -> NormalizedAd:
    return NormalizedAd(
        provider=provider,
        library_id="../evil/123456?raw=1",
        media=[
            AdMedia.model_validate(
                {
                    "type": "video",
                    "url": "https://video.cdn.test/sd.mp4",
                    "thumbnail_url": "https://img.cdn.test/thumb.jpg",
                    "video_hd_url": "https://video.cdn.test/hd_original.mp4?oe=70000000",
                    "video_sd_url": "https://video.cdn.test/sd.mp4",
                }
            ),
            AdMedia.model_validate(
                {
                    "type": "image",
                    "url": "https://img.cdn.test/resized.jpg",
                    "original_image_url": "https://img.cdn.test/full.png",
                }
            ),
        ],
    )


@pytest.mark.asyncio
async def test_direct_cdn_download_prioritizes_hd_and_selected_creatives():
    service = _service()
    actor = _actor(daily_download_request_limit=10)
    ad = _rich_ad()

    video_res = await service.resolve_download(
        ad,
        MediaDownloadRequest(
            source_surface="ad_card",
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="video",
        ),
        actor=actor,
        country_code="VN",
    )
    assert video_res.delivery_method == "DIRECT_CDN_DOWNLOAD"
    assert video_res.http_status == 200
    assert video_res.target_url == "https://video.cdn.test/hd_original.mp4?oe=70000000"
    assert video_res.quality_label == "hd"
    assert video_res.preserves_original_quality is True
    assert video_res.watermark_applied is False
    assert video_res.vps_proxy_used is False
    assert video_res.gateway_requests_made == 0
    assert video_res.safe_filename == "toolzerhub_evil_123456_raw_1_video_0.mp4"
    assert video_res.quota_remaining == 9

    img_res = await service.resolve_download(
        ad,
        MediaDownloadRequest(
            source_surface="favorites",
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="image",
        ),
        actor=actor,
        country_code="VN",
    )
    assert img_res.target_url == "https://img.cdn.test/full.png"
    assert img_res.quality_label == "original"
    assert img_res.safe_filename.endswith(".png")

    thumb_res = await service.resolve_download(
        ad,
        MediaDownloadRequest(
            source_surface="ad_detail",
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="thumbnail",
        ),
        actor=actor,
        country_code="VN",
    )
    assert thumb_res.target_url == "https://img.cdn.test/thumb.jpg"
    assert thumb_res.asset_kind == "thumbnail"

    # Multi-creative selection by exact creative_index (SD video at index 1)
    sd_res = await service.resolve_download(
        ad,
        MediaDownloadRequest(
            source_surface="ad_detail",
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="video",
            creative_index=1,
        ),
        actor=actor,
        country_code="VN",
    )
    assert sd_res.target_url == "https://video.cdn.test/sd.mp4"
    assert sd_res.creative_index == 1


@pytest.mark.asyncio
async def test_http_302_redirect_returns_302_location_without_proxy_or_tokens():
    service = _service()
    actor = _actor(daily_download_request_limit=5)
    ad = _rich_ad()

    app = FastAPI()
    register_error_handlers(app)

    @app.get("/ads/{library_id}/download")
    async def download_endpoint(library_id: str, fail: bool = False) -> Response:
        target_ad = (
            ad
            if not fail
            else NormalizedAd.model_validate(
                {
                    "provider": "toolzerhub",
                    "library_id": library_id,
                    "media": [],
                    "ad_snapshot_url": "https://www.facebook.com/ads/archive/render_ad/?id=123",
                }
            )
        )
        resolution = await service.resolve_download(
            target_ad,
            MediaDownloadRequest(
                source_surface="ad_detail",
                delivery_method="HTTP_302_REDIRECT",
                asset_kind="video",
            ),
            actor=actor,
            country_code="VN",
        )
        return Response(status_code=302, headers=resolution.build_http_302_headers())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://backend.test",
        follow_redirects=False,
    ) as client:
        ok_resp = await client.get("/ads/123456/download")
        assert ok_resp.status_code == 302
        assert ok_resp.content == b""
        assert (
            ok_resp.headers["location"]
            == "https://video.cdn.test/hd_original.mp4?oe=70000000"
        )
        assert ok_resp.headers["cache-control"] == "no-store"
        assert ok_resp.headers["referrer-policy"] == "no-referrer"
        assert ok_resp.headers["x-toolnet-delivery-method"] == "HTTP_302_REDIRECT"

        err_resp = await client.get("/ads/123456/download?fail=true")
        assert err_resp.status_code == 422
        assert err_resp.json()["error"]["code"] == "DOWNLOAD_UNAVAILABLE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider",
    [
        "meta",
        "toolzerhub",
        "rapidapi",
        "serpapi",
        "facebook_data_api",
        "instagram_api",
        "tiktok_api",
    ],
)
async def test_multi_source_cdn_resolution_requires_explicit_grant_and_policy(provider):
    service = _service(provider=provider, policy=_policy(provider), grant=_grant(provider))
    actor = _actor()
    ad = NormalizedAd(
        provider=provider,
        library_id="lib-1",
        media=[AdMedia(type="video", url="https://video.cdn.test/source.mp4")],
    )
    res = await service.resolve_download(
        ad,
        MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
        actor=actor,
        country_code="VN",
    )
    assert res.provider == provider and res.target_host == "video.cdn.test"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_ad,expected_reason",
    [
        (
            NormalizedAd.model_validate(
                {
                    "provider": "toolzerhub",
                    "library_id": "snap-only",
                    "media": [],
                    "ad_snapshot_url": "https://www.facebook.com/ads/archive/render_ad/?id=999",
                }
            ),
            "SNAPSHOT_URL_NOT_DIRECT_MEDIA",
        ),
        (
            NormalizedAd(
                provider="toolzerhub",
                library_id="snap-in-media",
                media=[
                    AdMedia(
                        type="video",
                        url="https://www.facebook.com/ads/archive/render_ad/?id=999",
                    )
                ],
            ),
            "SNAPSHOT_URL_NOT_DIRECT_MEDIA",
        ),
        (
            NormalizedAd(
                provider="toolzerhub",
                library_id="social-reel",
                media=[AdMedia(type="video", url="https://www.instagram.com/reel/AbC_123/")],
            ),
            "SOCIAL_PERMALINK_NOT_DIRECT_MEDIA",
        ),
        (
            NormalizedAd(
                provider="toolzerhub",
                library_id="http-open-redirect",
                media=[AdMedia(type="video", url="http://video.cdn.test/insecure.mp4")],
            ),
            "UNSAFE_OR_OPEN_REDIRECT_URL",
        ),
        (
            NormalizedAd(
                provider="toolzerhub",
                library_id="token-leak",
                media=[
                    AdMedia(
                        type="video",
                        url="https://video.cdn.test/v.mp4?access_token=leaked-secret",
                    )
                ],
            ),
            "UNSAFE_OR_OPEN_REDIRECT_URL",
        ),
        (
            NormalizedAd(
                provider="toolzerhub",
                library_id="unlisted-host",
                media=[AdMedia(type="video", url="https://evil.test/v.mp4")],
            ),
            "CDN_HOST_NOT_ALLOWED",
        ),
    ],
)
async def test_unsafe_snapshot_permalink_and_unlisted_cdn_return_download_unavailable(
    bad_ad, expected_reason
):
    service = _service()
    actor = _actor(daily_download_request_limit=3)
    with pytest.raises(MediaDownloadUnavailableError) as caught:
        await service.resolve_download(
            bad_ad,
            MediaDownloadRequest(delivery_method="HTTP_302_REDIRECT", asset_kind="video"),
            actor=actor,
            country_code="VN",
        )
    assert caught.value.code == "DOWNLOAD_UNAVAILABLE"
    assert caught.value.reason_code == expected_reason
    assert (
        await service.ledger.count_daily_authorized(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            usage_day_utc=FIXED_NOW.date(),
        )
        == 0
    )


@pytest.mark.asyncio
async def test_no_proxy_fallback_when_cdn_blocks_direct_or_redirect():
    service = _service(
        grant=_grant(supports_direct_cdn_download=True, supports_http_302_redirect=False)
    )
    actor = _actor()
    ad = _rich_ad()
    with pytest.raises(MediaDownloadUnavailableError) as caught:
        await service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="HTTP_302_REDIRECT", asset_kind="video"),
            actor=actor,
            country_code="VN",
        )
    assert caught.value.code == "DOWNLOAD_UNAVAILABLE"
    assert caught.value.reason_code == "CDN_DIRECT_OR_REDIRECT_UNSUPPORTED"


@pytest.mark.asyncio
async def test_source_policy_denial_country_scope_and_retention_expiry():
    ad = _rich_ad()
    actor = _actor(daily_download_request_limit=5)

    denied_service = _service(
        policy=_policy(storage_right="denied", allow_creative_urls=False)
    )
    with pytest.raises(MediaDownloadUnavailableError) as caught:
        await denied_service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=actor,
            country_code="VN",
        )
    assert caught.value.reason_code == "SOURCE_POLICY_DENIED"

    service = _service()
    with pytest.raises(MediaDownloadUnavailableError) as country_err:
        await service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=actor,
            country_code="US",
        )
    assert country_err.value.reason_code == "SOURCE_COUNTRY_OUT_OF_SCOPE"

    with pytest.raises(MediaDownloadUnavailableError) as expiry_err:
        await service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=actor,
            country_code="VN",
            retention_expires_at=FIXED_NOW - timedelta(seconds=1),
        )
    assert expiry_err.value.reason_code == "SOURCE_RETENTION_EXPIRED"


@pytest.mark.asyncio
async def test_expired_url_refreshes_only_when_permitted_and_provider_supports_it():
    expired_ts = int((FIXED_NOW - timedelta(minutes=5)).timestamp())
    fresh_ts = int((FIXED_NOW + timedelta(hours=2)).timestamp())
    expired_ad = NormalizedAd(
        provider="toolzerhub",
        library_id="exp-1",
        media=[
            AdMedia(
                type="video",
                url=f"https://video.cdn.test/v.mp4?expires={expired_ts}",
            )
        ],
    )
    refreshed_ad = NormalizedAd(
        provider="toolzerhub",
        library_id="exp-1",
        media=[
            AdMedia(
                type="video",
                url=f"https://video.cdn.test/v.mp4?expires={fresh_ts}",
            )
        ],
    )
    refresh_mock = AsyncMock(return_value=refreshed_ad)

    # Blocked in DEV / default when live_refresh_permitted=False
    service = _service(
        grant=_grant(supports_url_refresh=True), refresh_callback=refresh_mock
    )
    actor = _actor(can_refresh_expired_media_url=True, daily_download_request_limit=5)
    with pytest.raises(MediaDownloadUnavailableError) as caught:
        await service.resolve_download(
            expired_ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=actor,
            country_code="VN",
            live_refresh_permitted=False,
        )
    assert caught.value.reason_code == "URL_EXPIRED_REFRESH_REQUIRED"
    refresh_mock.assert_not_awaited()

    res = await service.resolve_download(
        expired_ad,
        MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
        actor=actor,
        country_code="VN",
        live_refresh_permitted=True,
    )
    assert res.used_refresh is True
    assert res.gateway_requests_made == 1
    assert res.target_url == f"https://video.cdn.test/v.mp4?expires={fresh_ts}"
    refresh_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_entitlement_size_concurrency_quota_and_admin_stats_separation():
    ad = _rich_ad()
    service = _service()

    # Plan denies video, quota untouched
    img_only_actor = _actor(
        can_download_video=False,
        can_download_image=True,
        daily_download_request_limit=2,
        max_declared_bytes=1024,
    )
    with pytest.raises(MediaDownloadEntitlementError):
        await service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=img_only_actor,
            country_code="VN",
        )
    with pytest.raises(MediaDownloadSizeLimitError):
        await service.resolve_download(
            ad,
            MediaDownloadRequest(
                delivery_method="DIRECT_CDN_DOWNLOAD",
                asset_kind="image",
                declared_size_bytes=2048,
            ),
            actor=img_only_actor,
            country_code="VN",
        )
    assert (
        await service.ledger.count_daily_authorized(
            tenant_id=img_only_actor.tenant_id,
            user_id=img_only_actor.user_id,
            usage_day_utc=FIXED_NOW.date(),
        )
        == 0
    )

    # Daily quota limit = 2 -> 3rd fails
    res1 = await service.resolve_download(
        ad,
        MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="image"),
        actor=img_only_actor,
        country_code="VN",
    )
    res2 = await service.resolve_download(
        ad,
        MediaDownloadRequest(delivery_method="HTTP_302_REDIRECT", asset_kind="image"),
        actor=img_only_actor,
        country_code="VN",
    )
    assert res1.quota_remaining == 1 and res2.quota_remaining == 0
    with pytest.raises(MediaDownloadQuotaExceededError):
        await service.resolve_download(
            ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="image"),
            actor=img_only_actor,
            country_code="VN",
        )

    # Mark only 1 client completion -> authorized_requests_granted != reported_client_completions
    other_actor = _actor()
    assert (
        await service.ledger.mark_client_completed(
            request_id=res1.request_id,
            tenant_id=other_actor.tenant_id,
            user_id=other_actor.user_id,
        )
        is False
    )
    assert (
        await service.ledger.mark_client_completed(
            request_id=res1.request_id,
            tenant_id=img_only_actor.tenant_id,
            user_id=img_only_actor.user_id,
        )
        is True
    )
    stats = await service.ledger.get_usage_stats(tenant_id=img_only_actor.tenant_id)
    assert stats.authorized_requests_granted == 2
    assert stats.reported_client_completions == 1
    assert stats.by_delivery_method == {
        "DIRECT_CDN_DOWNLOAD": 1,
        "HTTP_302_REDIRECT": 1,
    }


@pytest.mark.asyncio
async def test_concurrent_request_limit_rejects_second_inflight_refresh_without_quota_charge():
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_refresh(ad, req):
        del req
        entered.set()
        await release.wait()
        return NormalizedAd(
            provider="toolzerhub",
            library_id=ad.library_id,
            media=[
                AdMedia(
                    type="video",
                    url=f"https://video.cdn.test/v.mp4?expires={int((FIXED_NOW + timedelta(hours=1)).timestamp())}",
                )
            ],
        )

    service = _service(
        grant=_grant(supports_url_refresh=True),
        refresh_callback=slow_refresh,
    )
    actor = _actor(
        can_refresh_expired_media_url=True,
        daily_download_request_limit=5,
        max_concurrent_requests=1,
    )
    expired_ad = NormalizedAd(
        provider="toolzerhub",
        library_id="conc-1",
        media=[
            AdMedia(
                type="video",
                url=f"https://video.cdn.test/v.mp4?expires={int((FIXED_NOW - timedelta(minutes=1)).timestamp())}",
            )
        ],
    )
    task = asyncio.create_task(
        service.resolve_download(
            expired_ad,
            MediaDownloadRequest(delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"),
            actor=actor,
            country_code="VN",
            live_refresh_permitted=True,
        )
    )
    await asyncio.wait_for(entered.wait(), 2)
    try:
        with pytest.raises(MediaDownloadConcurrencyError):
            await service.resolve_download(
                _rich_ad(),
                MediaDownloadRequest(
                    delivery_method="DIRECT_CDN_DOWNLOAD", asset_kind="video"
                ),
                actor=actor,
                country_code="VN",
            )
    finally:
        release.set()
    first = await task
    assert first.used_refresh is True
    assert (
        await service.ledger.count_daily_authorized(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            usage_day_utc=FIXED_NOW.date(),
        )
        == 1
    )


def test_task17_capabilities_expose_required_buttons_and_clear_reasons():
    service = _service()
    caps = service.inspect_ad_capabilities(_rich_ad(), country_code="VN")
    assert caps.has_video_download is True
    assert caps.has_image_download is True
    assert caps.has_thumbnail_download is True
    assert caps.can_copy_library_id is True
    assert caps.can_find_similar_ads is True
    assert caps.can_analyze_ad is True
    assert caps.can_save_ad is True
    assert "authorizing" in caps.ui_states

    snap_caps = service.inspect_ad_capabilities(
        NormalizedAd.model_validate(
            {
                "provider": "toolzerhub",
                "library_id": "snap-only",
                "media": [],
                "ad_snapshot_url": "https://www.facebook.com/ads/archive/render_ad/?id=123",
            }
        ),
        country_code="VN",
    )
    assert not snap_caps.has_video_download
    assert not snap_caps.has_image_download
    assert any("ad_snapshot_url" in reason for reason in snap_caps.unavailable_reasons)
