from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    ConfigurationError,
    LiveRequestsDisabledError,
    ProviderAuthenticationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)


class OpenAICompatibleVisionProvider:
    """HTTP boundary for one OpenAI-compatible Vision completion request."""

    MAX_RESPONSE_BYTES = 1_048_576

    def __init__(
        self, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._transport = transport

    def ensure_available(self, settings: Settings) -> tuple[str, str]:
        """Verify live-request policy before validating provider endpoint/key."""
        if not settings.vision_live_requests_enabled and not isinstance(
            self._transport, httpx.MockTransport
        ):
            raise LiveRequestsDisabledError()
        endpoint = self._endpoint(settings)
        api_key = self._api_key(settings)
        model = settings.vision_model.strip()
        if not model or settings.vision_max_attempts != 1:
            raise ConfigurationError()
        return endpoint, api_key

    async def chat_completion(
        self,
        system_prompt: str,
        content: list[dict[str, Any]],
        *,
        settings: Settings,
    ) -> Any:
        endpoint, api_key = self.ensure_available(settings)
        model = settings.vision_model.strip()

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
                    timeout=httpx.Timeout(settings.vision_timeout),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", endpoint, json=payload) as response,
            ):
                self._check_status(response)
                async for chunk in response.aiter_bytes():
                    if len(response_body) + len(chunk) > self.MAX_RESPONSE_BYTES:
                        raise ProviderResponseError()
                    response_body.extend(chunk)
        except httpx.TimeoutException:
            raise ProviderTimeoutError() from None
        except httpx.RequestError:
            raise ProviderUnavailableError() from None

        try:
            return json.loads(response_body)
        except (ValueError, TypeError):
            raise ProviderResponseError() from None

    @staticmethod
    def _endpoint(settings: Settings) -> str:
        value = settings.vision_api_base_url.strip()
        if not value:
            raise ConfigurationError()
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
            raise ConfigurationError()
        return f"{value.rstrip('/')}/chat/completions"

    @staticmethod
    def _api_key(settings: Settings) -> str:
        api_key = settings.vision_api_key
        if api_key is None or not settings.has_vision_api_key:
            raise ConfigurationError()
        return api_key.get_secret_value().strip()

    @staticmethod
    def _check_status(response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        if response.status_code in (401, 403):
            raise ProviderAuthenticationError()
        if response.status_code in (408, 504):
            raise ProviderTimeoutError()
        if response.status_code == 429:
            raise RateLimitError()
        if response.status_code >= 500:
            raise ProviderUnavailableError()
        raise ProviderResponseError()
