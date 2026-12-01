import asyncio
import base64
import json
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from backend.app.providers.gateway.client import GatewayClient
from backend.app.services.media import VideoProductRecognitionService, video
from backend.app.services.media.exceptions import (
    VideoNoUsableFramesError,
    VideoTimeoutError,
    VideoValidationError,
)
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.search.service import SearchService
from backend.app.services.vision import OpenAICompatibleVisionClient
from backend.app.services.vision.exceptions import VisionResponseError
from tests.fixtures.video import make_static_video, make_video
from tests.fixtures.video_recognition import processed_video, video_vision_settings
from tests.fixtures.vision import openai_response, recognition_payload


def recognition_service(*, body=None, processor=None, **config):
    calls = []

    def handler(request):
        assert request.url.host == "vision.test"
        calls.append(request)
        return httpx.Response(200, json=openai_response() if body is None else body)

    settings = video_vision_settings(**config)
    return (
        VideoProductRecognitionService(
            settings=settings,
            processor=processor,
            client=OpenAICompatibleVisionClient(settings, httpx.MockTransport(handler)),
        ),
        calls,
    )


@pytest.fixture(autouse=True)
def forbid_ads_calls(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("Video recognition must only prepare queries, never call ADS")

    monkeypatch.setattr(GatewayClient, "search_ads", forbidden)
    monkeypatch.setattr(SearchService, "search", forbidden)


@pytest.fixture
def working_directory(tmp_path, monkeypatch):
    directory = tmp_path / "working"
    directory.mkdir()
    original = video.TemporaryDirectory

    def temporary_directory(**kwargs):
        return original(dir=directory, **kwargs)

    monkeypatch.setattr(video, "TemporaryDirectory", temporary_directory)
    return directory


@pytest.mark.asyncio
async def test_service_reuses_selected_payloads_and_returns_only_metadata(
    monkeypatch, caplog
):
    prepared = processed_video()
    processor = AsyncMock()
    processor.process.return_value = prepared
    service, calls = recognition_service(processor=processor)

    def forbidden(*args, **kwargs):
        pytest.fail("Selected frames must not be preprocessed again")

    monkeypatch.setattr(service.processor, "preprocessor", None)
    monkeypatch.setattr(
        "backend.app.services.vision.preprocessor.ImagePreprocessor.prepare", forbidden
    )
    result = await service.recognize(Path("private-customer-video.mp4"), country=" vn ")
    processor.process.assert_awaited_once_with(Path("private-customer-video.mp4"))
    assert len(calls) == 1
    assert result.video_sha256 == prepared.video_sha256
    assert result.duration_seconds == prepared.duration_seconds
    assert result.analyzed_frame_count == 4
    assert result.elapsed_ms > 0
    assert result.recognition.confidence == 0.82
    assert result.recognition.brand is None and result.recognition.model_name is None
    assert all(isinstance(query, SearchQuery) for query in result.search_queries)
    assert all(
        query.mode == "product" and query.country == "VN"
        for query in result.search_queries
    )
    assert result.search_queries[0].keyword == result.keywords.primary_keyword
    assert len(result.search_queries) <= 11
    assert len(result.keywords.alternative_keywords_vi) <= 5
    assert len(result.keywords.alternative_keywords_en) <= 5
    assert len({query.keyword for query in result.search_queries}) == len(
        result.search_queries
    )
    payload = json.loads(calls[0].content)
    images = [
        part
        for part in payload["messages"][1]["content"]
        if part["type"] == "image_url"
    ]
    for summary, original, sent in zip(
        result.analyzed_frames, prepared.selected_frames, images, strict=True
    ):
        assert summary.sha256 == original.sha256
        assert summary.timestamp_seconds == original.timestamp_seconds
        assert summary.quality == original.quality
        assert (
            base64.b64decode(sent["image_url"]["url"].split(",", 1)[1])
            == original.image.data
        )
    public = repr(result) + result.model_dump_json() + caplog.text
    assert "private-customer-video" not in public
    assert (
        "base64" not in public and '"image":' not in public and '"data":' not in public
    )
    assert "offline-video-test-key" not in public
    for frame in prepared.selected_frames:
        assert not hasattr(result.analyzed_frames[0], "image")
        assert base64.b64encode(frame.image.data).decode() not in public


@pytest.mark.asyncio
async def test_no_primary_product_suppresses_overlay_keywords():
    processor = AsyncMock()
    processor.process.return_value = processed_video(2)
    body = openai_response(
        recognition_payload(product_name=None, primary_keyword="overlay brand")
    )
    service, calls = recognition_service(body=body, processor=processor)
    result = await service.recognize("video.mp4")
    assert len(calls) == 1
    assert result.keywords.primary_keyword is None
    assert result.keywords.alternative_keywords_vi == []
    assert result.keywords.alternative_keywords_en == []
    assert result.search_queries == []
    assert result.recognition.uncertainties


@pytest.mark.asyncio
@pytest.mark.parametrize("country", ["", "vietnam", "12", "VN1"])
async def test_invalid_country_is_rejected_before_processing_or_ai(country):
    processor = AsyncMock()
    service, calls = recognition_service(processor=processor)
    with pytest.raises(ValidationError):
        await service.recognize("private-video.mp4", country=country)
    processor.process.assert_not_awaited()
    assert calls == []


@pytest.mark.asyncio
async def test_default_country_uses_shared_search_contract():
    processor = AsyncMock()
    processor.process.return_value = processed_video(1)
    service, calls = recognition_service(processor=processor, default_country="US")
    result = await service.recognize("video.mp4")
    assert result.search_queries and all(
        query.country == "US" for query in result.search_queries
    )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_processor_error_or_no_frames_does_not_call_ai():
    for output in (VideoTimeoutError(), processed_video(0)):
        processor = AsyncMock()
        if isinstance(output, Exception):
            processor.process.side_effect = output
            error = VideoTimeoutError
        else:
            processor.process.return_value = output
            error = VideoNoUsableFramesError
        service, calls = recognition_service(processor=processor)
        with pytest.raises(error):
            await service.recognize("video.mp4")
        assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suffix,size", [(".mp4", "320x180"), (".mov", "180x320"), (".webm", "320x180")]
)
async def test_real_video_to_joint_recognition_and_prepared_queries(
    tmp_path, working_directory, suffix, size
):
    source = make_video(tmp_path / f"local{suffix}", size=size)
    original_hash = sha256(source.read_bytes()).hexdigest()
    service, calls = recognition_service()
    result = await service.recognize(source)
    assert len(calls) == 1
    assert 1 <= result.analyzed_frame_count <= 4
    assert result.video_sha256 == original_hash
    assert sha256(source.read_bytes()).hexdigest() == original_hash
    assert result.search_queries
    assert list(working_directory.iterdir()) == []
    targets = [frame.timestamp_seconds for frame in result.analyzed_frames]
    assert targets == sorted(set(targets))
    assert all(0 <= timestamp < result.duration_seconds for timestamp in targets)


@pytest.mark.asyncio
async def test_real_duplicate_frames_produce_one_image_in_one_request(
    tmp_path, working_directory
):
    source = make_static_video(tmp_path / "static.mp4")
    service, calls = recognition_service()
    result = await service.recognize(source)
    assert result.analyzed_frame_count == 1
    assert len(calls) == 1
    content = json.loads(calls[0].content)["messages"][1]["content"]
    assert sum(part["type"] == "image_url" for part in content) == 1
    assert list(working_directory.iterdir()) == []


@pytest.mark.asyncio
async def test_real_black_video_has_zero_ai_requests_and_no_leftovers(
    tmp_path, working_directory
):
    source = make_video(tmp_path / "black.mp4", pattern="black")
    service, calls = recognition_service()
    with pytest.raises(VideoNoUsableFramesError):
        await service.recognize(source)
    assert calls == []
    assert source.is_file() and list(working_directory.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source",
    [
        "https://facebook.com/reel/123",
        "https://tiktok.com/video/123",
        "file:///video.mp4",
        "/nonexistent/video.mp4",
    ],
)
async def test_url_or_missing_file_is_rejected_without_ai(source):
    service, calls = recognition_service()
    with pytest.raises(VideoValidationError):
        await service.recognize(source)
    assert calls == []


@pytest.mark.asyncio
async def test_ai_error_does_not_reprocess_or_retry_and_input_remains(
    tmp_path, working_directory
):
    source = make_video(tmp_path / "local.mp4", duration=0.5)
    service, calls = recognition_service(body=openai_response("malformed JSON"))
    with pytest.raises(VisionResponseError):
        await service.recognize(source)
    assert len(calls) == 1
    assert source.is_file() and list(working_directory.iterdir()) == []


@pytest.mark.asyncio
async def test_cancellation_during_processing_propagates_without_ai():
    entered = asyncio.Event()

    async def wait(*args):
        entered.set()
        await asyncio.Event().wait()

    processor = AsyncMock()
    processor.process.side_effect = wait
    service, calls = recognition_service(processor=processor)
    task = asyncio.create_task(service.recognize("video.mp4"))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == []


@pytest.mark.asyncio
async def test_cancellation_during_ai_has_no_working_files_and_keeps_source(
    tmp_path, working_directory
):
    source = make_video(tmp_path / "local.mp4", duration=0.5)
    entered = asyncio.Event()
    calls = []

    async def handler(request):
        calls.append(request)
        # Video Processing completed and cleaned up before the Vision request.
        assert list(working_directory.iterdir()) == []
        entered.set()
        await asyncio.Event().wait()

    settings = video_vision_settings()
    service = VideoProductRecognitionService(
        settings=settings,
        client=OpenAICompatibleVisionClient(settings, httpx.MockTransport(handler)),
    )
    task = asyncio.create_task(service.recognize(source))
    await asyncio.wait_for(entered.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(calls) == 1
    assert source.is_file() and list(working_directory.iterdir()) == []
