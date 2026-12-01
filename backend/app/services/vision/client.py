import asyncio
import json
from collections.abc import Sequence
from hashlib import sha256
from math import isfinite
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
    VisionVideoFrameBudgetError,
    VisionVideoFramesError,
)
from backend.app.services.vision.prompts import (
    PRODUCT_RECOGNITION_SYSTEM_PROMPT,
    PRODUCT_RECOGNITION_USER_PROMPT,
    VIDEO_PRODUCT_RECOGNITION_SYSTEM_PROMPT,
    VIDEO_PRODUCT_RECOGNITION_USER_PROMPT,
)
from backend.app.services.vision.schemas import (
    PreparedImage,
    PreparedVideoFrame,
    ProductRecognition,
)


class OpenAICompatibleVisionClient:
    """Single-request OpenAI-compatible multimodal JSON client. Never retries."""

    MAX_RESPONSE_BYTES = 1_048_576
    MAX_VIDEO_FRAMES = 4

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
        return await self._analyze(
            PRODUCT_RECOGNITION_SYSTEM_PROMPT,
            [
                {"type": "text", "text": PRODUCT_RECOGNITION_USER_PROMPT},
                self._image_content(image),
            ],
        )

    async def analyze_frames(
        self, frames: Sequence[PreparedVideoFrame]
    ) -> ProductRecognition:
        """One joint request, never one request per frame. No preprocessing/search."""
        self._validate_frames(frames)
        content = [{"type": "text", "text": VIDEO_PRODUCT_RECOGNITION_USER_PROMPT}]
        for index, frame in enumerate(frames, 1):
            content.append(
                {
                    "type": "text",
                    "text": (
                        f"Frame {index}/{len(frames)}; "
                        f"seek target {frame.timestamp_seconds} seconds."
                    ),
                }
            )
            content.append(self._image_content(frame.image))
        try:
            # Bound the entire AI phase, including a slowly streaming response.
            async with asyncio.timeout(self.settings.vision_timeout):
                return await self._analyze(
                    VIDEO_PRODUCT_RECOGNITION_SYSTEM_PROMPT, content
                )
        except TimeoutError:
            raise VisionTimeoutError() from None

    def _validate_frames(self, frames: Sequence[PreparedVideoFrame]) -> None:
        if not frames or len(frames) > self.MAX_VIDEO_FRAMES:
            raise VisionVideoFramesError()
        previous = -1.0
        seen: set[str] = set()
        total_bytes = 0
        for frame in frames:
            if not isinstance(frame, PreparedVideoFrame):
                raise VisionVideoFramesError()
            timestamp = frame.timestamp_seconds
            if (
                type(timestamp) not in (int, float)
                or not isfinite(timestamp)
                or timestamp <= previous
                or timestamp < 0
            ):
                raise VisionVideoFramesError()
            image = frame.image
            if (
                not isinstance(image, PreparedImage)
                or not isinstance(image.data, bytes)
                or not image.data
                or image.mime_type not in {"image/jpeg", "image/png"}
                or type(image.width) is not int
                or type(image.height) is not int
                or not 1 <= image.width <= self.settings.vision_max_image_dimension
                or not 1 <= image.height <= self.settings.vision_max_image_dimension
                or image.width * image.height > self.settings.vision_max_image_pixels
            ):
                raise VisionVideoFramesError()
            total_bytes += len(image.data)
            if total_bytes > self.settings.vision_max_image_bytes:
                raise VisionVideoFrameBudgetError()
            if image.sha256 != sha256(image.data).hexdigest() or image.sha256 in seen:
                raise VisionVideoFramesError()
            previous = timestamp
            seen.add(image.sha256)

    @classmethod
    def _image_content(cls, image: PreparedImage) -> dict[str, Any]:
        return {
            "type": "image_url",
            "image_url": {
                "url": f"data:{image.mime_type};base64,{cls._base64(image.data)}",
                "detail": "high",
            },
        }

    async def _analyze(
        self, system_prompt: str, content: list[dict[str, Any]]
    ) -> ProductRecognition:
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
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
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
            response_content = self._content(json.loads(response_body))
            result = ProductRecognition.model_validate(json.loads(response_content))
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
