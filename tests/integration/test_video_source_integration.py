import asyncio
import json
from hashlib import sha256
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.app.providers.gateway.client import GatewayClient
from backend.app.providers.gateway.schemas import AdMedia
from backend.app.services.media import VideoProductRecognitionService, video
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoNoUsableFramesError,
    VideoTooLongError,
)
from backend.app.services.media.sources import (
    VideoSourceRegistry,
    VideoURLRecognitionService,
)
from backend.app.services.media.sources import downloader as downloader_module
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.media.sources.exceptions import (
    VideoSourceContractError,
    VideoURLDisabledError,
    VideoURLValidationError,
)
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.search.service import SearchService
from backend.app.services.vision import OpenAICompatibleVisionClient
from backend.app.services.vision.exceptions import VisionResponseError
from tests.fixtures.video import make_video
from tests.fixtures.video_sources import (
    MP4_HEADER,
    fixture_contract,
    public_security,
    source_settings,
    video_response,
)
from tests.fixtures.vision import openai_response


@pytest.fixture(autouse=True)
def forbid_ads_requests(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("URL recognition must never execute ADS search")

    monkeypatch.setattr(GatewayClient, "search_ads", forbidden)
    monkeypatch.setattr(GatewayClient, "get_ad_details", forbidden)
    monkeypatch.setattr(GatewayClient, "get_page_ads", forbidden)
    monkeypatch.setattr(SearchService, "search", forbidden)


@pytest.fixture
def all_working_files(tmp_path, monkeypatch):
    directory = tmp_path / "working"
    directory.mkdir()
    original = downloader_module.TemporaryDirectory

    def temporary(**kwargs):
        return original(dir=directory, **kwargs)

    monkeypatch.setattr(downloader_module, "TemporaryDirectory", temporary)
    monkeypatch.setattr(video, "TemporaryDirectory", temporary)
    return directory


def url_service(
    body, *, platform="direct", vision_body=None, vision_handler=None, **overrides
):
    config = source_settings(**overrides)
    downloads, vision_calls = [], []

    def media_handler(request):
        downloads.append(request)
        assert request.method == "GET" and request.url.host == "media.test"
        return video_response(body, headers={"Content-Length": str(len(body))})

    async def ai_handler(request):
        vision_calls.append(request)
        assert request.method == "POST" and request.url.host == "vision.test"
        if vision_handler is not None:
            return await vision_handler(request)
        return httpx.Response(
            200, json=openai_response() if vision_body is None else vision_body
        )

    registry = VideoSourceRegistry(
        config, contracts=[fixture_contract(platform=platform)]
    )
    service = VideoURLRecognitionService(
        settings=config,
        registry=registry,
        downloader=VideoDownloadService(
            config,
            security=public_security(),
            transport=httpx.MockTransport(media_handler),
        ),
        recognizer=VideoProductRecognitionService(
            settings=config,
            client=OpenAICompatibleVisionClient(
                config, httpx.MockTransport(ai_handler)
            ),
        ),
    )
    return service, downloads, vision_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suffix,content_type",
    [(".mp4", "video/mp4"), (".mov", "video/quicktime"), (".webm", "video/webm")],
)
async def test_mock_url_to_existing_video_vision_pipeline_returns_queries_only(
    tmp_path, all_working_files, suffix, content_type, caplog
):
    source = make_video(tmp_path / f"fixture{suffix}")
    body = source.read_bytes()
    service, downloads, vision_calls = url_service(body)
    original_transport = service.downloader.transport

    async def media_handler(request):
        response = await original_transport.handle_async_request(request)
        response.headers["Content-Type"] = content_type
        return response

    service.downloader.transport = httpx.MockTransport(media_handler)
    result = await service.recognize(
        "https://media.test/private-path/video?sig=private-signature&expires=1",
        country="vn",
    )
    assert len(downloads) == 1 and len(vision_calls) == 1
    assert downloads[0].url.query == b"sig=private-signature&expires=1"
    assert result.source_platform == "direct" and result.source_video_id is None
    assert result.normalized_source_url == "https://media.test/[media]"
    assert result.video_sha256 == sha256(body).hexdigest()
    assert result.duration_seconds > 0 and result.processing_time_ms > 0
    assert result.search_queries and all(
        isinstance(query, SearchQuery) for query in result.search_queries
    )
    assert all(
        query.mode == "product" and query.country == "VN"
        for query in result.search_queries
    )
    request_payload = json.loads(vision_calls[0].content)
    frame_count = sum(
        item["type"] == "image_url"
        for item in request_payload["messages"][1]["content"]
    )
    assert 1 <= frame_count <= 4
    public = repr(result) + result.model_dump_json() + caplog.text
    for forbidden in [
        "private-signature",
        "private-path",
        "offline-video-test-key",
        str(all_working_files),
        "base64",
        '"url":',
        '"data":',
    ]:
        assert forbidden not in public
    assert set(result.model_dump()) == {
        "source_platform",
        "source_video_id",
        "normalized_source_url",
        "video_sha256",
        "duration_seconds",
        "recognition",
        "keywords",
        "search_queries",
        "processing_time_ms",
    }
    assert list(all_working_files.iterdir()) == []
    assert source.read_bytes() == body


@pytest.mark.asyncio
async def test_already_obtained_ads_media_record_requires_its_own_grant(
    tmp_path, all_working_files
):
    body = make_video(tmp_path / "fixture.mp4", duration=0.5).read_bytes()
    service, downloads, vision_calls = url_service(body, platform="ads_api")
    result = await service.recognize_ad_media(
        AdMedia(type="video", url="https://media.test/ad.mp4?sig=private")
    )
    assert result.source_platform == "ads_api" and result.source_video_id is None
    assert result.normalized_source_url == "https://media.test/[media]"
    assert len(downloads) == len(vision_calls) == 1
    assert list(all_working_files.iterdir()) == []
    with pytest.raises(VideoURLValidationError):
        await service.recognize_ad_media(
            AdMedia(type="image", url="https://media.test/image.jpg")
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "https://facebook.com/reel/123",
        "https://facebook.com/watch/?v=123",
        "https://instagram.com/reel/AbC123/",
        "https://tiktok.com/@fixture/video/123",
    ],
)
async def test_social_sources_are_blocked_without_contract_even_with_flags(url):
    config = source_settings(
        video_source_facebook_enabled=True,
        video_source_instagram_enabled=True,
        video_source_tiktok_enabled=True,
    )
    downloader, recognizer = AsyncMock(), AsyncMock()
    service = VideoURLRecognitionService(
        settings=config, downloader=downloader, recognizer=recognizer
    )
    with pytest.raises(VideoSourceContractError):
        await service.recognize(url)
    downloader.download.assert_not_called()
    recognizer.recognize.assert_not_awaited()


@pytest.mark.asyncio
async def test_master_flag_disables_before_any_parsing_or_download():
    service = VideoURLRecognitionService(
        settings=source_settings(video_url_enabled=False),
        downloader=AsyncMock(),
        recognizer=AsyncMock(),
    )
    with pytest.raises(VideoURLDisabledError):
        await service.recognize("not a URL")
    service.downloader.download.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["corrupt", "black", "over_duration"])
async def test_invalid_video_is_rejected_by_existing_processor_without_ai(
    kind, tmp_path, all_working_files
):
    if kind == "corrupt":
        body = MP4_HEADER
        error, config = VideoInvalidStreamError, {}
    else:
        body = make_video(
            tmp_path / "fixture.mp4",
            duration=0.5,
            pattern="black" if kind == "black" else "testsrc2",
        ).read_bytes()
        error = VideoNoUsableFramesError if kind == "black" else VideoTooLongError
        config = {"video_max_duration": 0.1} if kind == "over_duration" else {}
    service, downloads, vision_calls = url_service(body, **config)
    with pytest.raises(error):
        await service.recognize("https://media.test/video.mp4")
    assert len(downloads) == 1 and vision_calls == []
    assert list(all_working_files.iterdir()) == []


@pytest.mark.asyncio
async def test_bad_ai_json_never_retries_post_or_restarts_download(
    tmp_path, all_working_files
):
    body = make_video(tmp_path / "fixture.mp4", duration=0.5).read_bytes()
    service, downloads, vision_calls = url_service(
        body, vision_body=openai_response("not JSON")
    )
    with pytest.raises(VisionResponseError):
        await service.recognize("https://media.test/video.mp4")
    assert len(downloads) == len(vision_calls) == 1
    assert list(all_working_files.iterdir()) == []


@pytest.mark.asyncio
async def test_cancel_during_vision_cleans_both_download_and_processing_files(
    tmp_path, all_working_files
):
    body = make_video(tmp_path / "fixture.mp4", duration=0.5).read_bytes()
    entered = asyncio.Event()

    async def waiting(request):
        # Processing temp dir is gone; only the owned download remains until exit.
        assert len(list(all_working_files.iterdir())) == 1
        entered.set()
        await asyncio.Event().wait()

    service, downloads, vision_calls = url_service(body, vision_handler=waiting)
    task = asyncio.create_task(service.recognize("https://media.test/video.mp4"))
    await asyncio.wait_for(entered.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(downloads) == len(vision_calls) == 1
    assert list(all_working_files.iterdir()) == []
