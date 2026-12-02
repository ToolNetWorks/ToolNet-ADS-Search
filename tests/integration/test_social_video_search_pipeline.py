"""Offline integration tests for URL -> Resolver -> Download -> FFmpeg (<=3 frames) -> Vision -> Matching -> ADS Search."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from backend.app.providers.gateway.client import GatewayClient
from backend.app.providers.media import FacebookMediaProvider, InstagramMediaProvider
from backend.app.services.media import VideoProductRecognitionService, video
from backend.app.services.media.sources import (
    FacebookVideoAdapter,
    InstagramVideoAdapter,
    VideoSearchPipelineService,
    VideoSourceRegistry,
)
from backend.app.services.media.sources import downloader as downloader_module
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.media.sources.exceptions import (
    VideoSourceAuthenticationError,
    VideoSourceContractError,
    VideoSourceNotFoundError,
    VideoSourcePrivateError,
    VideoSourceRateLimitError,
    VideoSourceUnavailableError,
    VideoURLDisabledError,
)
from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    FreshnessAssessment,
    LocalFirstSearchResponse,
    LocalSearchAd,
)
from backend.app.services.search.service import SearchService
from backend.app.services.vision import OpenAICompatibleVisionClient
from tests.fixtures.video import make_video
from tests.fixtures.video_sources import (
    fixture_contract,
    public_security,
    source_settings,
    video_response,
)
from tests.fixtures.vision import openai_response, recognition_payload


@pytest.fixture
def isolated_temp_dirs(tmp_path, monkeypatch):
    working = tmp_path / "pipeline_working"
    working.mkdir()
    dl_orig = downloader_module.TemporaryDirectory
    vid_orig = video.TemporaryDirectory
    monkeypatch.setattr(
        downloader_module,
        "TemporaryDirectory",
        lambda **kwargs: dl_orig(dir=working, **kwargs),
    )
    monkeypatch.setattr(
        video,
        "TemporaryDirectory",
        lambda **kwargs: vid_orig(dir=working, **kwargs),
    )
    return working


def _build_pipeline(
    *,
    video_bytes: bytes | None = None,
    ig_status: int = 200,
    ig_payload: dict | None = None,
    vision_payload: dict | None = None,
    gateway_ads: list[dict] | None = None,
):
    settings = source_settings(
        video_url_enabled=True,
        video_source_instagram_enabled=True,
        video_source_facebook_enabled=True,
        instagram_api_base_url="https://instagram.test",
        instagram_api_token="offline-ig-token",
        facebook_api_base_url="https://facebook.test",
        facebook_api_token="offline-fb-token",
        vision_api_base_url="https://api.toolnet.tech/v1",
        vision_api_key="offline-vision-token",
        vision_model="toolnet-ads-search",
        video_candidate_frames=12,
        video_selected_frames=4,
    )
    ig_calls: list[httpx.Request] = []
    cdn_calls: list[httpx.Request] = []
    vision_calls: list[httpx.Request] = []
    gateway_calls: list[httpx.Request] = []

    def ig_handler(request: httpx.Request) -> httpx.Response:
        ig_calls.append(request)
        assert request.headers.get("x-api-key") == "offline-ig-token"
        payload = (
            ig_payload
            if ig_payload is not None
            else {"video_url": "https://cdn.ig.test/reel-999.mp4?sig=mock"}
        )
        return httpx.Response(ig_status, json=payload)

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        cdn_calls.append(request)
        assert request.url.host == "cdn.ig.test"
        body = video_bytes or b""
        return video_response(body, headers={"Content-Length": str(len(body))})

    def vision_handler(request: httpx.Request) -> httpx.Response:
        vision_calls.append(request)
        assert str(request.url) == "https://api.toolnet.tech/v1/chat/completions"
        return httpx.Response(
            200,
            json=vision_payload if vision_payload is not None else openai_response(),
        )

    def gateway_handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append(request)
        assert request.url.path == "/api/v1/ads/search"
        items = gateway_ads if gateway_ads is not None else []
        return httpx.Response(
            200,
            json={
                "success": True,
                "provider": "toolzerhub",
                "cache": "miss",
                "data": {
                    "schema_version": "1.0",
                    "provider": "toolzerhub",
                    "count": len(items),
                    "items": items,
                    "has_more": False,
                    "next_cursor": None,
                },
            },
        )

    ig_adapter = InstagramVideoAdapter(
        contract=fixture_contract(platform="instagram", hosts={"cdn.ig.test"}),
        provider=InstagramMediaProvider(settings, httpx.MockTransport(ig_handler)),
        media_url_path=("video_url",),
    )
    fb_adapter = FacebookVideoAdapter(
        provider=FacebookMediaProvider(
            settings, httpx.MockTransport(lambda _: httpx.Response(200, json={}))
        )
    )
    registry = VideoSourceRegistry(
        settings, facebook_adapter=fb_adapter, instagram_adapter=ig_adapter
    )
    # Use bounded_settings inside pipeline (max 3 frames extracted by FFmpeg)
    bounded = settings.model_copy(update={"video_selected_frames": 3})
    pipeline = VideoSearchPipelineService.with_components(
        settings=settings,
        registry=registry,
        downloader=VideoDownloadService(
            bounded,
            security=public_security(),
            transport=httpx.MockTransport(cdn_handler),
        ),
        recognizer=VideoProductRecognitionService(
            settings=bounded,
            client=OpenAICompatibleVisionClient(
                bounded, httpx.MockTransport(vision_handler)
            ),
        ),
    )
    gw_settings = settings.model_copy(
        update={"ads_api_internal_key": SecretStr("offline-gw-key")}
    )
    search_service = SearchService(
        GatewayClient(gw_settings, httpx.MockTransport(gateway_handler))
    )
    return pipeline, search_service, ig_calls, cdn_calls, vision_calls, gateway_calls


@pytest.mark.asyncio
async def test_full_mock_instagram_url_to_matching_and_ads_search_pipeline(
    tmp_path, isolated_temp_dirs
):
    video_bytes = make_video(tmp_path / "reel.mp4", duration=2.5).read_bytes()
    ads = [
        {
            "provider": "toolzerhub",
            "library_id": "200",
            "title": "Bình giữ nhiệt inox 500ml",
            "body": "Bình giữ nhiệt nắp bật màu đen",
            "media": [],
        },
        {
            "provider": "toolzerhub",
            "library_id": "100",
            "title": "Dép sandal nam quai ngang màu xanh navy",
            "body": "Dép nam đế dày đi mùa hè",
            "media": [],
        },
    ]
    pipeline, search_service, ig_calls, cdn_calls, vision_calls, gateway_calls = (
        _build_pipeline(video_bytes=video_bytes, gateway_ads=ads)
    )

    result = await pipeline.search_by_url(
        "https://www.instagram.com/reel/AbC_123/?igsh=stripme",
        country="vn",
        search_service=search_service,
    )

    assert len(ig_calls) == 1
    assert len(cdn_calls) == 1
    assert len(vision_calls) == 1
    assert len(gateway_calls) == 1

    vision_req = json.loads(vision_calls[0].content)
    assert vision_req["model"] == "toolnet-ads-search"
    sent_images = [
        item for item in vision_req["messages"][1]["content"] if item["type"] == "image_url"
    ]
    assert 1 <= len(sent_images) <= 3

    assert pipeline.settings.video_selected_frames == 3
    assert result.url_recognition.source_platform == "instagram"
    assert (
        result.url_recognition.normalized_source_url
        == "https://www.instagram.com/reel/AbC_123/"
    )
    assert result.search_source == "search_service"
    assert result.executed_query is not None
    assert result.executed_query.country == "VN"
    assert [item.library_id for item in result.matching.items] == ["100", "200"]
    assert list(isolated_temp_dirs.iterdir()) == []


@pytest.mark.asyncio
async def test_pipeline_clamps_max_frames_to_3_and_supports_local_search(
    tmp_path, isolated_temp_dirs
):
    unbounded = source_settings(video_selected_frames=4)
    default_pipeline = VideoSearchPipelineService(settings=unbounded)
    assert default_pipeline.settings.video_selected_frames == 3

    video_bytes = make_video(tmp_path / "reel.mp4", duration=1.5).read_bytes()
    pipeline, _, _, _, _, _ = _build_pipeline(video_bytes=video_bytes)
    now = datetime.now(UTC)
    local_ad = LocalSearchAd(
        provider="toolzerhub",
        library_id="300",
        title="Dép sandal nam quai ngang",
        platform="meta",
        status="active",
        first_seen_at=now,
        last_seen_at=now,
    )
    local_response = LocalFirstSearchResponse(
        items=[local_ad],
        returned_count=1,
        has_more=False,
        search_mode="local_only",
        data_source="local",
        freshness_status="fresh",
        coverage_status="partial_observed",
        upstream_attempted=False,
        upstream_status="local_sufficient",
        partial_result=False,
        query_fingerprint=sha256(b"local").hexdigest(),
        freshness=FreshnessAssessment(
            status="fresh", freshness_threshold_seconds=86400, note="ok"
        ),
        coverage=CoverageAssessment(
            status="partial_observed",
            returned_count=1,
            has_more=False,
            min_results_threshold=10,
            effective_min_results=10,
            scope_description="local",
        ),
    )
    local_search = AsyncMock()
    local_search.search.return_value = local_response

    result = await pipeline.search_by_url(
        "https://instagram.com/reel/Local_1/",
        country="VN",
        local_search_service=local_search,
    )
    assert result.search_source == "local_search"
    assert len(result.matching.items) == 1
    assert result.matching.items[0].library_id == "300"
    assert list(isolated_temp_dirs.iterdir()) == []


@pytest.mark.asyncio
async def test_no_primary_product_skips_ads_search_and_cleans_temp(
    tmp_path, isolated_temp_dirs
):
    video_bytes = make_video(tmp_path / "reel.mp4", duration=1.5).read_bytes()
    pipeline, search_service, ig_calls, cdn_calls, vision_calls, gateway_calls = (
        _build_pipeline(
            video_bytes=video_bytes,
            vision_payload=openai_response(
                recognition_payload(product_name=None, primary_keyword="overlay only")
            ),
        )
    )

    result = await pipeline.search_by_url(
        "https://www.instagram.com/reels/NoProd_1/",
        search_service=search_service,
    )
    assert len(ig_calls) == len(cdn_calls) == len(vision_calls) == 1
    assert gateway_calls == []
    assert result.executed_query is None
    assert result.search_source == "none"
    assert result.matching.items == ()
    assert list(isolated_temp_dirs.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ig_status,ig_payload,expected_exc",
    [
        (401, {"detail": "Invalid API token"}, VideoSourceAuthenticationError),
        (403, {"detail": "Private reel"}, VideoSourcePrivateError),
        (404, {"detail": "Video does not exist"}, VideoSourceNotFoundError),
        (429, {"detail": "Rate limit exceeded"}, VideoSourceRateLimitError),
        (503, {"detail": "Backend unavailable"}, VideoSourceUnavailableError),
    ],
)
async def test_provider_errors_abort_before_download_vision_and_search(
    ig_status, ig_payload, expected_exc, isolated_temp_dirs
):
    pipeline, search_service, ig_calls, cdn_calls, vision_calls, gateway_calls = (
        _build_pipeline(ig_status=ig_status, ig_payload=ig_payload)
    )
    with pytest.raises(expected_exc):
        await pipeline.search_by_url(
            "https://www.instagram.com/reel/Err_1/",
            search_service=search_service,
        )
    assert len(ig_calls) == 1
    assert cdn_calls == [] and vision_calls == [] and gateway_calls == []
    assert list(isolated_temp_dirs.iterdir()) == []


@pytest.mark.asyncio
async def test_facebook_and_tiktok_urls_fail_closed_in_pipeline():
    pipeline, search_service, _, cdn_calls, vision_calls, gateway_calls = (
        _build_pipeline()
    )
    search_mock = AsyncMock(side_effect=AssertionError("Must not call ADS search"))
    search_service.search = search_mock  # type: ignore[method-assign]

    for url in (
        "https://www.facebook.com/reel/123456/",
        "https://www.facebook.com/watch/?v=123456",
    ):
        with pytest.raises(VideoSourceContractError):
            await pipeline.search_by_url(url, search_service=search_service)

    with pytest.raises(VideoURLDisabledError):
        await pipeline.search_by_url(
            "https://www.tiktok.com/@creator/video/123456",
            search_service=search_service,
        )

    assert cdn_calls == [] and vision_calls == [] and gateway_calls == []
    search_mock.assert_not_awaited()
