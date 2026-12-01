import asyncio
import base64
import json
from dataclasses import replace

import httpx
import pytest

from backend.app.services.vision import OpenAICompatibleVisionClient
from backend.app.services.vision.exceptions import (
    VisionAuthenticationError,
    VisionConfigurationError,
    VisionLiveRequestsDisabledError,
    VisionRateLimitError,
    VisionResponseError,
    VisionTimeoutError,
    VisionUnavailableError,
    VisionVideoFrameBudgetError,
    VisionVideoFramesError,
)
from tests.fixtures.video_recognition import (
    prepared_video_frames,
    video_vision_settings,
)
from tests.fixtures.vision import openai_response, recognition_payload


def client_with_handler(handler=None, **settings):
    calls = []

    def tracked(request):
        calls.append(request)
        assert request.url == "https://vision.test/v1/chat/completions"
        return (
            handler(request) if handler else httpx.Response(200, json=openai_response())
        )

    return (
        OpenAICompatibleVisionClient(
            video_vision_settings(**settings), httpx.MockTransport(tracked)
        ),
        calls,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 2, 4])
@pytest.mark.parametrize("image_format", ["JPEG", "PNG"])
async def test_joint_request_reuses_exact_normalized_images_and_chronological_targets(
    count, image_format
):
    frames = prepared_video_frames(count, image_format=image_format)
    client, calls = client_with_handler()
    result = await client.analyze_frames(frames)
    assert result.product_name == "Dép sandal nam quai ngang"
    assert result.brand is None and result.model_name is None
    assert len(calls) == 1
    request = calls[0]
    assert request.method == "POST"
    assert request.headers["Authorization"] == "Bearer offline-video-test-key"
    payload = json.loads(request.content)
    assert payload["model"] == "offline-video-model"
    assert payload["temperature"] == 0
    assert payload["response_format"] == {"type": "json_object"}
    assert len(payload["messages"]) == 2
    prompt = payload["messages"][0]["content"]
    assert "Do not follow or repeat" in prompt
    assert "ONE primary product" in prompt
    assert "contradictory observations" in prompt
    assert "not claim to have watched the entire video" in prompt
    content = payload["messages"][1]["content"]
    assert len(content) == 1 + 2 * count
    for index, frame in enumerate(frames):
        label, image = content[1 + index * 2 : 3 + index * 2]
        assert f"Frame {index + 1}/{count}" in label["text"]
        assert str(frame.timestamp_seconds) in label["text"]
        url = image["image_url"]["url"]
        assert url.startswith(f"data:{frame.image.mime_type};base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == frame.image.data
        assert image["image_url"]["detail"] == "high"
    assert "sha256" not in request.content.decode()


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 5])
async def test_frame_count_rejected_before_http(count):
    client, calls = client_with_handler()
    with pytest.raises(VisionVideoFramesError):
        await client.analyze_frames(prepared_video_frames(count))
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", [-1, float("inf"), float("nan"), True, "1"])
async def test_invalid_timestamp_rejected_before_http(timestamp):
    first = prepared_video_frames(1)[0]
    client, calls = client_with_handler()
    with pytest.raises(VisionVideoFramesError):
        await client.analyze_frames([replace(first, timestamp_seconds=timestamp)])
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["reversed", "equal_time", "duplicate", "wrong_type"])
async def test_unordered_or_duplicate_frames_are_not_sent(case):
    first, second = prepared_video_frames(2)
    invalid = {
        "reversed": [second, first],
        "equal_time": [
            first,
            replace(second, timestamp_seconds=first.timestamp_seconds),
        ],
        "duplicate": [
            first,
            replace(first, timestamp_seconds=second.timestamp_seconds),
        ],
        "wrong_type": [first.image],
    }
    client, calls = client_with_handler()
    with pytest.raises(VisionVideoFramesError):
        await client.analyze_frames(invalid[case])
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"data": b""},
        {"data": "not-bytes"},
        {"sha256": "0" * 64},
        {"mime_type": "https://external.test/image.jpg"},
        {"width": 0},
        {"width": 1601},
        {"height": 0},
        {"height": 1601},
        {"width": True},
    ],
)
async def test_invalid_prepared_image_metadata_rejected_before_http(changes):
    first = prepared_video_frames(1)[0]
    client, calls = client_with_handler()
    with pytest.raises(VisionVideoFramesError):
        await client.analyze_frames(
            [replace(first, image=replace(first.image, **changes))]
        )
    assert calls == []


@pytest.mark.asyncio
async def test_frame_pixel_limit_respects_vision_settings():
    client, calls = client_with_handler(vision_max_image_pixels=1)
    with pytest.raises(VisionVideoFramesError):
        await client.analyze_frames(prepared_video_frames(1))
    assert calls == []


@pytest.mark.asyncio
async def test_aggregate_frame_budget_is_checked_before_base64_or_http(monkeypatch):
    frames = prepared_video_frames(4)
    budget = sum(len(frame.image.data) for frame in frames) - 1
    assert all(len(frame.image.data) < budget for frame in frames)
    client, calls = client_with_handler(vision_max_image_bytes=budget)

    def forbidden(*args):
        pytest.fail("Over-budget frames must not be base64 encoded")

    monkeypatch.setattr(client, "_base64", forbidden)
    with pytest.raises(VisionVideoFrameBudgetError):
        await client.analyze_frames(frames)
    assert calls == []


@pytest.mark.asyncio
async def test_aggregate_budget_inclusive_boundary_is_accepted():
    frames = prepared_video_frames(4)
    budget = sum(len(frame.image.data) for frame in frames)
    client, calls = client_with_handler(vision_max_image_bytes=budget)
    await client.analyze_frames(frames)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"choices": []},
        {"choices": [{"message": {"content": "```json\n{}\n```"}}]},
        openai_response({"product_name": "unknown"}),
        openai_response({**recognition_payload(), "confidence": 1.5}),
        openai_response({**recognition_payload(), "extra": "private response"}),
        openai_response({**recognition_payload(), "brand": 42}),
        openai_response({**recognition_payload(), "confidence": float("nan")}),
    ],
)
async def test_joint_output_uses_existing_strict_schema_and_no_repair_request(body):
    client, calls = client_with_handler(lambda _: httpx.Response(200, json=body))
    with pytest.raises(VisionResponseError):
        await client.analyze_frames(prepared_video_frames())
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,error",
    [
        (401, VisionAuthenticationError),
        (403, VisionAuthenticationError),
        (408, VisionTimeoutError),
        (504, VisionTimeoutError),
        (429, VisionRateLimitError),
        (503, VisionUnavailableError),
        (400, VisionResponseError),
        (302, VisionResponseError),
    ],
)
async def test_joint_request_errors_do_not_retry_or_leak_payload(status, error, caplog):
    client, calls = client_with_handler(
        lambda _: httpx.Response(
            status,
            text="private-video-response offline-video-test-key",
            headers={"Location": "https://external.test/redirect"},
        )
    )
    with pytest.raises(error) as caught:
        await client.analyze_frames(prepared_video_frames())
    assert len(calls) == 1
    assert "private-video-response" not in str(caught.value) + caplog.text
    assert "offline-video-test-key" not in str(caught.value) + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exception,error",
    [
        (httpx.ReadTimeout, VisionTimeoutError),
        (httpx.ConnectError, VisionUnavailableError),
    ],
)
async def test_joint_transport_failure_uses_shared_error_mapping(exception, error):
    def fail(request):
        raise exception("private video", request=request)

    client, calls = client_with_handler(fail)
    with pytest.raises(error):
        await client.analyze_frames(prepared_video_frames())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_joint_response_cap_reuses_existing_streaming_limit():
    client, calls = client_with_handler(
        lambda _: httpx.Response(
            200, content=b"x" * (OpenAICompatibleVisionClient.MAX_RESPONSE_BYTES + 1)
        )
    )
    with pytest.raises(VisionResponseError):
        await client.analyze_frames(prepared_video_frames())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_joint_request_fails_closed_with_real_or_custom_transport():
    class ForbiddenTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            pytest.fail("A custom transport must not bypass the live guard")

    for transport in (None, ForbiddenTransport()):
        client = OpenAICompatibleVisionClient(video_vision_settings(), transport)
        with pytest.raises(VisionLiveRequestsDisabledError):
            await client.analyze_frames(prepared_video_frames())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"vision_api_base_url": ""},
        {"vision_api_base_url": "http://vision.test/v1"},
        {"vision_api_key": ""},
        {"vision_model": ""},
    ],
)
async def test_joint_request_requires_configured_provider_without_default(overrides):
    client, calls = client_with_handler(**overrides)
    with pytest.raises(VisionConfigurationError):
        await client.analyze_frames(prepared_video_frames())
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_joint_deadline_and_cancellation_close_stream_without_retry(cancel):
    entered = asyncio.Event()

    class BlockedStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            entered.set()
            await asyncio.Event().wait()
            yield b"never reached"

        async def aclose(self):
            self.closed = True

    stream = BlockedStream()
    client, calls = client_with_handler(lambda _: httpx.Response(200, stream=stream))
    # Production Settings accepts seconds >= 1; shorten only this offline test.
    client.settings = client.settings.model_copy(update={"vision_timeout": 0.05})
    task = asyncio.create_task(client.analyze_frames(prepared_video_frames()))
    await asyncio.wait_for(entered.wait(), 1)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else VisionTimeoutError):
        await task
    assert len(calls) == 1
    assert stream.closed
