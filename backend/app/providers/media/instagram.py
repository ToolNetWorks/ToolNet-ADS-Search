"""Client for Instagram Data API v2.1.0 verified against /openapi.json.

Verified authentication contract:
- HTTP header parameter `x-api-key` on functional routes.

Verified OpenAPI endpoints:
- `GET /health`
- `GET /ready`
- `GET /v1/instagram/session/status`
- `GET /v1/instagram/uid` and `POST /v1/instagram/uid`
- `GET /user/details`, `GET /v1/instagram/me/details`
- `GET /user/reels`, `GET /v1/instagram/reels`, `POST /v1/instagram/reels`,
  `GET /v1/instagram/me/reels`
- `GET /reel/details` (tag: `media`; params: `url`, `username`, `media_id`, `provider`)
- `GET /v1/instagram/media/{media_id}` (tag: `media`)

Missing/unverified schema items in /openapi.json v2.1.0:
- `200` response schemas for `/reel/details` and `/v1/instagram/media/{media_id}` are
  empty (`{}`) in OpenAPI, so exact downloadable video URL field keys, CDN hostname
  allowlists, and provider-specific error schemas are not verified from OpenAPI alone.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar, Literal

import httpx
from pydantic import ValidationError as PydanticValidationError

from backend.app.core.config import Settings, get_settings
from backend.app.providers.media._client import (
    MediaBackendClient,
    classify_upstream_status,
    raise_for_signal_text,
)
from backend.app.providers.media.exceptions import (
    MediaProviderNotFoundError,
    MediaProviderPrivateError,
    MediaProviderRateLimitError,
    MediaProviderResponseError,
)
from backend.app.providers.media.schemas import (
    InstagramInput,
    InstagramProviderMode,
    InstagramReelsInput,
)

_MEDIA_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class InstagramMediaProvider(MediaBackendClient):
    """HTTP client for verified Instagram Data API endpoints."""

    AUTH_HEADER_NAME = "x-api-key"
    API_VERSION: ClassVar[str] = "2.1.0"
    RESPONSE_SCHEMA_VERIFIED_IN_OPENAPI: ClassVar[bool] = False
    MISSING_CAPABILITIES: ClassVar[tuple[str, ...]] = (
        "typed_reel_details_response_schema",
        "typed_media_detail_response_schema",
        "declared_error_response_schema",
        "allowed_media_hosts_declaration",
    )

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        resolved = settings or get_settings()
        super().__init__(
            resolved,
            base_url=resolved.instagram_api_base_url,
            api_token=resolved.instagram_api_token,
            timeout_seconds=resolved.instagram_api_timeout,
            transport=transport,
        )

    async def health(self) -> dict[str, Any]:
        return await self._request_json("GET", "/health", require_auth=False)

    async def ready(self) -> dict[str, Any]:
        return await self._request_json("GET", "/ready", require_auth=False)

    async def get_session_status(self, *, probe: bool = False) -> dict[str, Any]:
        payload = await self._request_json(
            "GET",
            "/v1/instagram/session/status",
            params={"probe": probe},
        )
        self._check_domain_payload(payload)
        return payload

    async def get_uid(
        self,
        *,
        url: str | None = None,
        username: str | None = None,
        provider: InstagramProviderMode | None = None,
        method: Literal["GET", "POST"] = "GET",
    ) -> dict[str, Any]:
        if url is None and username is None:
            raise MediaProviderResponseError()
        try:
            request = InstagramInput(url=url, username=username, provider=provider)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        body = request.model_dump(exclude_none=True)
        if method == "POST":
            payload = await self._request_json("POST", "/v1/instagram/uid", json_body=body)
        else:
            payload = await self._request_json("GET", "/v1/instagram/uid", params=body)
        self._check_domain_payload(payload)
        return payload

    async def get_user_details(
        self,
        *,
        url: str | None = None,
        username: str | None = None,
        provider: InstagramProviderMode | None = None,
    ) -> dict[str, Any]:
        if url is None and username is None:
            raise MediaProviderResponseError()
        try:
            request = InstagramInput(url=url, username=username, provider=provider)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        payload = await self._request_json(
            "GET", "/user/details", params=request.model_dump(exclude_none=True)
        )
        self._check_domain_payload(payload)
        return payload

    async def get_reels(
        self,
        *,
        url: str | None = None,
        username: str | None = None,
        provider: InstagramProviderMode | None = None,
        limit: int = 10,
        cursor: str | None = None,
        method: Literal["GET", "POST"] = "GET",
    ) -> dict[str, Any]:
        if url is None and username is None:
            raise MediaProviderResponseError()
        try:
            request = InstagramReelsInput(
                url=url,
                username=username,
                provider=provider,
                limit=limit,
                cursor=cursor,
            )
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        body = request.model_dump(exclude_none=True)
        if method == "POST":
            payload = await self._request_json(
                "POST", "/v1/instagram/reels", json_body=body
            )
        else:
            payload = await self._request_json(
                "GET", "/v1/instagram/reels", params=body
            )
        self._check_domain_payload(payload)
        return payload

    async def get_reel_details(
        self,
        *,
        url: str | None = None,
        username: str | None = None,
        media_id: str | None = None,
        provider: InstagramProviderMode | None = None,
    ) -> dict[str, Any]:
        if url is None and media_id is None and username is None:
            raise MediaProviderResponseError()
        if url is not None and (not url or len(url) > 2048):
            raise MediaProviderResponseError()
        if username is not None and (not username or len(username) > 2048):
            raise MediaProviderResponseError()
        if media_id is not None and not _MEDIA_ID_RE.fullmatch(media_id):
            raise MediaProviderResponseError()
        if provider is not None and provider not in {"graph", "session", "auto"}:
            raise MediaProviderResponseError()
        params: dict[str, Any] = {}
        if url is not None:
            params["url"] = url
        if username is not None:
            params["username"] = username
        if media_id is not None:
            params["media_id"] = media_id
        if provider is not None:
            params["provider"] = provider
        payload = await self._request_json("GET", "/reel/details", params=params)
        self._check_domain_payload(payload)
        return payload

    async def get_media_detail(self, media_id: str) -> dict[str, Any]:
        if not isinstance(media_id, str) or not _MEDIA_ID_RE.fullmatch(media_id):
            raise MediaProviderResponseError()
        payload = await self._request_json("GET", f"/v1/instagram/media/{media_id}")
        self._check_domain_payload(payload)
        return payload

    @staticmethod
    def _check_domain_payload(payload: dict[str, Any]) -> None:
        if payload.get("is_private") is True or payload.get("requires_login") is True:
            raise MediaProviderPrivateError()
        upstream_status = payload.get("upstream_status")
        if isinstance(upstream_status, int) and upstream_status >= 400:
            classify_upstream_status(upstream_status, payload)
        if payload.get("retry_after") is not None and payload.get("ok") is False:
            raise MediaProviderRateLimitError()
        if payload.get("resolved") is False:
            status = str(payload.get("status") or "").casefold()
            raise_for_signal_text(status, default_error=MediaProviderNotFoundError)
        error_value = payload.get("error") or payload.get("error_code")
        if payload.get("ok") is False or payload.get("success") is False or error_value:
            parts = [
                str(payload.get(key))
                for key in ("error_code", "code", "error", "status", "detail", "reason")
                if isinstance(payload.get(key), str)
            ]
            raise_for_signal_text(
                " ".join(parts).casefold(),
                default_error=MediaProviderResponseError,
            )
