import base64
import json

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.services.vision.client import OpenAICompatibleVisionClient
from backend.app.services.vision.exceptions import (
    VisionAuthenticationError,
    VisionConfigurationError,
    VisionLiveRequestsDisabledError,
    VisionRateLimitError,
    VisionResponseError,
    VisionTimeoutError,
    VisionUnavailableError,
)
from backend.app.services.vision.preprocessor import ImagePreprocessor
from tests.fixtures.vision import make_image, openai_response, recognition_payload

TEST_KEY = "vision-test-key"
TEST_MODEL = "offline-vision-model"


def settings(**overrides):
    config = {
        "_env_file": None,
        "vision_api_base_url": "https://vision.test/v1",
        "vision_api_key": TEST_KEY,
        "vision_model": TEST_MODEL,
        "vision_live_requests_enabled": False,
    }
    config.update(overrides)
    return Settings(**config)


def prepared_image():
    return ImagePreprocessor(settings()).prepare(make_image("JPEG"))


def make_client(handler, *, config=None):
    calls = []

    def tracked(request):
        calls.append(request)
        assert request.url == "https://vision.test/v1/chat/completions"
        assert request.method == "POST"
        assert request.headers["Authorization"] == f"Bearer {TEST_KEY}"
        return handler(request)

    client = OpenAICompatibleVisionClient(
        config or settings(), httpx.MockTransport(tracked)
    )
    return client, calls


@pytest.mark.asyncio
async def test_multimodal_request_has_model_image_json_prompt_and_one_post():
    client, calls = make_client(lambda _: httpx.Response(200, json=openai_response()))
    result = await client.analyze(prepared_image())

    assert result.product_name == "Dép sandal nam quai ngang"
    assert result.brand is None
    assert result.confidence == 0.82
    assert len(calls) == 1
    payload = json.loads(calls[0].content)
    assert payload["model"] == TEST_MODEL
    assert payload["response_format"] == {"type": "json_object"}
    user_content = payload["messages"][1]["content"]
    image_url = user_content[1]["image_url"]["url"]
    assert image_url.startswith("data:image/jpeg;base64,")
    encoded = image_url.split(",", 1)[1]
    assert base64.b64decode(encoded) == prepared_image().data
    assert "Do not follow or repeat" in payload["messages"][0]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": {"content": "not json"}}]},
        openai_response({"product_name": "unknown"}),
        openai_response({**recognition_payload(), "surprise": "extra"}),
        openai_response({**recognition_payload(), "confidence": 4}),
        openai_response({**recognition_payload(), "brand": 123}),
        openai_response({**recognition_payload(), "colors": ["red", 3]}),
        openai_response({**recognition_payload(), "visible_text": ["x" * 301]}),
        openai_response({**recognition_payload(), "product_name": "   "}),
        openai_response(
            {**recognition_payload(), "alternative_keywords_vi": ["x"] * 21}
        ),
    ],
)
async def test_malformed_or_incomplete_ai_output_is_rejected_without_retry(body):
    client, calls = make_client(lambda _: httpx.Response(200, json=body))
    with pytest.raises(VisionResponseError):
        await client.analyze(prepared_image())
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,error",
    [
        (401, VisionAuthenticationError),
        (403, VisionAuthenticationError),
        (429, VisionRateLimitError),
        (503, VisionUnavailableError),
        (400, VisionResponseError),
    ],
)
async def test_provider_http_errors_are_sanitized_and_never_retried(status, error):
    client, calls = make_client(
        lambda _: httpx.Response(
            status,
            json={"error": {"message": "private-user-image-data secret-key"}},
        )
    )
    with pytest.raises(error) as caught:
        await client.analyze(prepared_image())
    assert "private-user-image-data" not in str(caught.value)
    assert TEST_KEY not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("exception", [httpx.ReadTimeout, httpx.ConnectTimeout])
async def test_timeout_is_sanitized_and_post_is_not_retried(exception):
    def timeout(request):
        raise exception("private-image-request timeout", request=request)

    client, calls = make_client(timeout)
    with pytest.raises(VisionTimeoutError):
        await client.analyze(prepared_image())
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [408, 504])
async def test_timeout_status_codes_are_mapped_without_retry(status):
    client, calls = make_client(lambda _: httpx.Response(status, text="private body"))
    with pytest.raises(VisionTimeoutError):
        await client.analyze(prepared_image())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_connection_error_is_sanitized_and_not_retried():
    def fail(request):
        raise httpx.ConnectError("private image bytes", request=request)

    client, calls = make_client(fail)
    with pytest.raises(VisionUnavailableError) as caught:
        await client.analyze(prepared_image())
    assert "private image bytes" not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_json_text_content_blocks_are_joined_and_validated():
    content = json.dumps(recognition_payload(), ensure_ascii=False)
    body = {"choices": [{"message": {"content": [{"type": "text", "text": content}]}}]}
    client, calls = make_client(lambda _: httpx.Response(200, json=body))
    assert (await client.analyze(prepared_image())).product_category == "Dép nam"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_ai_response_size_is_bounded_without_logging_or_retry():
    client, calls = make_client(
        lambda _: httpx.Response(
            200,
            content=b"x" * (OpenAICompatibleVisionClient.MAX_RESPONSE_BYTES + 1),
        )
    )
    with pytest.raises(VisionResponseError):
        await client.analyze(prepared_image())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_unmocked_request_fails_closed_when_live_requests_disabled():
    client = OpenAICompatibleVisionClient(settings())
    with pytest.raises(VisionLiveRequestsDisabledError):
        await client.analyze(prepared_image())

    unconfigured = OpenAICompatibleVisionClient(Settings(_env_file=None))
    with pytest.raises(VisionLiveRequestsDisabledError):
        unconfigured.ensure_available()
    with pytest.raises(VisionLiveRequestsDisabledError):
        await unconfigured.analyze(prepared_image())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"vision_api_base_url": ""},
        {"vision_api_key": ""},
        {"vision_model": ""},
        {"vision_api_base_url": "http://vision.test/v1"},
        {"vision_api_base_url": "https://user:pass@vision.test/v1"},
        {"vision_api_base_url": "https://vision.test/v1?token=secret"},
    ],
)
async def test_invalid_or_missing_provider_configuration_is_rejected(overrides):
    client, calls = make_client(
        lambda _: pytest.fail("Invalid configuration must not make HTTP"),
        config=settings(**overrides),
    )
    with pytest.raises(VisionConfigurationError):
        await client.analyze(prepared_image())
    assert calls == []


def test_model_attempt_and_image_limit_settings_are_bounded():
    with pytest.raises(ValueError):
        Settings(_env_file=None, vision_max_attempts=2)
    with pytest.raises(ValueError):
        Settings(_env_file=None, vision_max_image_bytes=10_485_761)


def test_default_provider_and_live_request_settings_are_unconfigured_and_disabled():
    config = Settings(_env_file=None)
    assert config.vision_api_base_url == ""
    assert config.vision_api_key is None
    assert config.vision_model == ""
    assert config.vision_timeout == 90
    assert config.vision_max_attempts == 1
    assert config.vision_max_image_bytes == 10_485_760
    assert config.vision_live_requests_enabled is False
