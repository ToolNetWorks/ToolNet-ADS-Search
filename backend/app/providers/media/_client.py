"""Shared bounded HTTPS transport and sanitized error mapping for media providers."""

from __future__ import annotations

import json
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from backend.app.core.config import Settings
from backend.app.core.exceptions import LiveRequestsDisabledError
from backend.app.providers.media.exceptions import (
    MediaProviderAuthError,
    MediaProviderConfigurationError,
    MediaProviderError,
    MediaProviderNotFoundError,
    MediaProviderPrivateError,
    MediaProviderRateLimitError,
    MediaProviderResponseError,
    MediaProviderTimeoutError,
    MediaProviderUnavailableError,
)

_AUTH_MARKERS = (
    "invalid_token",
    "invalid token",
    "invalid_api_key",
    "invalid api key",
    "expired_token",
    "token_expired",
    "missing_api_key",
    "missing api key",
    "bad_token",
    "api_key",
)
_PRIVATE_MARKERS = (
    "private",
    "login_required",
    "requires_login",
    "restricted",
    "age_restricted",
    "checkpoint",
    "challenge_required",
    "consent_required",
    "forbidden",
)
_NOT_FOUND_MARKERS = (
    "not_found",
    "not found",
    "does_not_exist",
    "media_not_found",
    "reel_not_found",
    "video_not_found",
    "deleted",
    "removed",
)
_RATE_LIMIT_MARKERS = (
    "rate_limit",
    "rate limit",
    "rate_limited",
    "too_many_requests",
    "throttled",
    "quota_exceeded",
)
_UNAVAILABLE_MARKERS = (
    "unavailable",
    "upstream_unavailable",
    "session_unavailable",
    "backend_unavailable",
    "service_unavailable",
)


def _extract_signal_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    fragments: list[str] = []
    for key in ("error_code", "code", "error", "status", "detail", "reason", "message"):
        value = payload.get(key)
        if isinstance(value, str):
            fragments.append(value)
        elif isinstance(value, dict):
            for nested_key in ("code", "error_code", "status", "message", "reason"):
                nested_val = value.get(nested_key)
                if isinstance(nested_val, str):
                    fragments.append(nested_val)
    return " ".join(fragments).casefold()


def raise_for_signal_text(
    signal_text: str,
    *,
    default_error: type[MediaProviderError] | None = None,
) -> None:
    if any(marker in signal_text for marker in _AUTH_MARKERS):
        raise MediaProviderAuthError()
    if any(marker in signal_text for marker in _RATE_LIMIT_MARKERS):
        raise MediaProviderRateLimitError()
    if any(marker in signal_text for marker in _PRIVATE_MARKERS):
        raise MediaProviderPrivateError()
    if any(marker in signal_text for marker in _NOT_FOUND_MARKERS):
        raise MediaProviderNotFoundError()
    if any(marker in signal_text for marker in _UNAVAILABLE_MARKERS):
        raise MediaProviderUnavailableError()
    if default_error is not None:
        raise default_error()


def classify_upstream_status(status_code: int, payload: Any = None) -> None:
    if 200 <= status_code < 300:
        return
    signal_text = _extract_signal_text(payload)
    if status_code == 401:
        raise MediaProviderAuthError()
    if status_code == 403:
        if any(marker in signal_text for marker in _AUTH_MARKERS):
            raise MediaProviderAuthError()
        raise MediaProviderPrivateError()
    if status_code in (404, 410):
        raise MediaProviderNotFoundError()
    if status_code in (408, 504):
        raise MediaProviderTimeoutError()
    if status_code == 429:
        raise MediaProviderRateLimitError()
    if status_code >= 500:
        raise MediaProviderUnavailableError()
    if signal_text:
        raise_for_signal_text(signal_text, default_error=MediaProviderResponseError)
    raise MediaProviderResponseError()


class MediaBackendClient:
    """Shared HTTPS JSON client for external social media resolver backends."""

    AUTH_HEADER_NAME: str
    MAX_RESPONSE_BYTES = 2_097_152

    def __init__(
        self,
        settings: Settings,
        *,
        base_url: str,
        api_token: SecretStr | None,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._raw_base_url = base_url
        self._api_token = api_token
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def _validated_base_url(self) -> str:
        value = self._raw_base_url.strip()
        if not value:
            raise MediaProviderConfigurationError()
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (None, 443)
            or parts.query
            or parts.fragment
        ):
            raise MediaProviderConfigurationError()
        return value.rstrip("/")

    def _validated_token(self) -> str:
        if self._api_token is None:
            raise MediaProviderConfigurationError()
        token = self._api_token.get_secret_value().strip()
        if (
            not token
            or len(token) > 4096
            or any(ord(char) < 32 or ord(char) > 126 for char in token)
        ):
            raise MediaProviderConfigurationError()
        return token

    async def _request_json(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        require_auth: bool = True,
    ) -> dict[str, Any]:
        if (
            not self.settings.video_source_live_requests_enabled
            and not isinstance(self._transport, httpx.MockTransport)
        ):
            raise LiveRequestsDisabledError()
        base_url = self._validated_base_url()
        headers = {"Accept": "application/json"}
        if require_auth:
            headers[self.AUTH_HEADER_NAME] = self._validated_token()
        url = f"{base_url}{path}"
        body_bytes = bytearray()
        status_code: int
        try:
            async with (
                httpx.AsyncClient(
                    headers=headers,
                    timeout=httpx.Timeout(self._timeout_seconds),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream(
                    method,
                    url,
                    params=params,
                    json=json_body,
                ) as response,
            ):
                status_code = response.status_code
                async for chunk in response.aiter_bytes():
                    if len(body_bytes) + len(chunk) > self.MAX_RESPONSE_BYTES:
                        raise MediaProviderResponseError()
                    body_bytes.extend(chunk)
        except httpx.TimeoutException:
            raise MediaProviderTimeoutError() from None
        except httpx.RequestError:
            raise MediaProviderUnavailableError() from None

        parsed: Any = None
        if body_bytes:
            try:
                parsed = json.loads(body_bytes)
            except (ValueError, TypeError):
                classify_upstream_status(status_code)
                raise MediaProviderResponseError() from None

        classify_upstream_status(status_code, parsed)
        if not isinstance(parsed, dict):
            raise MediaProviderResponseError()
        return parsed
