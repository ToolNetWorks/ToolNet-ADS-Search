import asyncio
import json
from collections.abc import Sequence
from hashlib import sha256
from math import isfinite
from typing import Any

import httpx
from pydantic import ValidationError as PydanticValidationError

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import (
    ConfigurationError,
    LiveRequestsDisabledError,
    ProviderAuthenticationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from backend.app.providers.vision import OpenAICompatibleVisionProvider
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
    """Build Vision use-case payloads and validate provider responses."""

    MAX_RESPONSE_BYTES = OpenAICompatibleVisionProvider.MAX_RESPONSE_BYTES
    MAX_VIDEO_FRAMES = 4

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        provider: OpenAICompatibleVisionProvider | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider = provider or OpenAICompatibleVisionProvider(transport)

    def ensure_available(self) -> None:
        """Fail closed when live Vision requests are disabled or misconfigured."""
        try:
            self.provider.ensure_available(self.settings)
        except ConfigurationError:
            raise VisionConfigurationError() from None
        except LiveRequestsDisabledError:
            raise VisionLiveRequestsDisabledError() from None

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
        try:
            payload = await self.provider.chat_completion(
                system_prompt,
                content,
                settings=self.settings,
            )
        except ConfigurationError:
            raise VisionConfigurationError() from None
        except LiveRequestsDisabledError:
            raise VisionLiveRequestsDisabledError() from None
        except ProviderAuthenticationError:
            raise VisionAuthenticationError() from None
        except RateLimitError:
            raise VisionRateLimitError() from None
        except ProviderTimeoutError:
            raise VisionTimeoutError() from None
        except ProviderUnavailableError:
            raise VisionUnavailableError() from None
        except ProviderResponseError:
            raise VisionResponseError() from None

        try:
            response_content = self._content(payload)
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
