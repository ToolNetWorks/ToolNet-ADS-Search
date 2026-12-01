import json
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError as PydanticValidationError

from backend.app.core.config import Settings, get_settings
from backend.app.services.vision.exceptions import (
    VisionAuthenticationError,
    VisionConfigurationError,
    VisionLiveRequestsDisabledError,
    VisionRateLimitError,
    VisionResponseError,
    VisionTimeoutError,
    VisionUnavailableError,
)
from backend.app.services.vision.prompts import (
    PRODUCT_RECOGNITION_SYSTEM_PROMPT,
    PRODUCT_RECOGNITION_USER_PROMPT,
)
from backend.app.services.vision.schemas import PreparedImage, ProductRecognition


class OpenAICompatibleVisionClient:
    """Single-request OpenAI-compatible multimodal JSON client. Never retries."""

    MAX_RESPONSE_BYTES = 1_048_576

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._transport = transport

    def _endpoint(self) -> str:
        value = self.settings.vision_api_base_url.strip()
        if not value:
            raise VisionConfigurationError()
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or parts.path.endswith("/chat/completions")
        ):
            raise VisionConfigurationError()
        return f"{value.rstrip('/')}/chat/completions"

    def _api_key(self) -> str:
        api_key = self.settings.vision_api_key
        if api_key is None or not self.settings.has_vision_api_key:
            raise VisionConfigurationError()
        return api_key.get_secret_value().strip()

    async def analyze(self, image: PreparedImage) -> ProductRecognition:
        endpoint = self._endpoint()
        api_key = self._api_key()
        if not self.settings.vision_live_requests_enabled and not isinstance(
            self._transport, httpx.MockTransport
        ):
            raise VisionLiveRequestsDisabledError()

        model = self.settings.vision_model.strip()
        if not model or self.settings.vision_max_attempts != 1:
            raise VisionConfigurationError()

        payload = {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": PRODUCT_RECOGNITION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PRODUCT_RECOGNITION_USER_PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": (
                                    f"data:{image.mime_type};base64,"
                                    f"{self._base64(image.data)}"
                                ),
                                "detail": "high",
                            },
                        },
                    ],
                },
            ],
        }

        response_body = bytearray()
        try:
            async with (
                httpx.AsyncClient(
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=httpx.Timeout(self.settings.vision_timeout),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", endpoint, json=payload) as response,
            ):
                self._check_status(response)
                async for chunk in response.aiter_bytes():
                    if len(response_body) + len(chunk) > self.MAX_RESPONSE_BYTES:
                        raise VisionResponseError()
                    response_body.extend(chunk)
        except httpx.TimeoutException:
            raise VisionTimeoutError() from None
        except httpx.RequestError:
            raise VisionUnavailableError() from None

        try:
            content = self._content(json.loads(response_body))
            result = ProductRecognition.model_validate(json.loads(content))
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            PydanticValidationError,
        ):
            raise VisionResponseError() from None
        return result

    @staticmethod
    def _base64(image: bytes) -> str:
        import base64

        return base64.b64encode(image).decode("ascii")

    @staticmethod
    def _content(payload: Any) -> str:
        if not isinstance(payload, dict):
            raise TypeError
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise TypeError
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content
        if isinstance(content, list):
            chunks = [
                item["text"]
                for item in content
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            ]
            if chunks:
                return "".join(chunks)
        raise ValueError

    @staticmethod
    def _check_status(response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        if response.status_code in (401, 403):
            raise VisionAuthenticationError()
        if response.status_code in (408, 504):
            raise VisionTimeoutError()
        if response.status_code == 429:
            raise VisionRateLimitError()
        if response.status_code >= 500:
            raise VisionUnavailableError()
        raise VisionResponseError()
