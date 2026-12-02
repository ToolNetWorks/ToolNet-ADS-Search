"""Client for Facebook Data API v4.0.0 verified against /openapi.json.

Verified authentication contract:
- Security scheme `APIKeyHeader`: `X-API-Key` HTTP header.

Verified OpenAPI endpoints:
- `GET /health`
- `GET /ready`
- `GET /v1/facebook/uid` and `POST /v1/facebook/uid`
- `GET /v1/facebook/reels` and `POST /v1/facebook/reels`
- `GET /page/details`
- `GET /page/reels`

Missing functionality verified from /openapi.json v4.0.0:
- No endpoint resolves a single Facebook Video (`/watch/?v=...`, `/videos/...`) or
  Reel (`/reel/...`) URL to a direct downloadable MP4/WebM/MOV media URL.
  `ReelsOutput.reels` is a list of strings (page reels collection) and
  `PageReels.items[].ReelItem` only returns `{id, url, caption, owner_uid,
  created_at, thumbnail}` without video stream URLs.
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
    MediaProviderRateLimitError,
    MediaProviderResponseError,
)
from backend.app.providers.media.schemas import (
    FacebookIdentityRequest,
    FacebookIdentityResponse,
    FacebookPageDetailsResponse,
    FacebookPageReelsResponse,
    FacebookReelsRequest,
    FacebookReelsResponse,
)

_REELS_PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_+/=-]{1,512}$")


class FacebookMediaProvider(MediaBackendClient):
    """HTTP client for verified Facebook Data API endpoints only."""

    AUTH_HEADER_NAME = "X-API-Key"
    API_VERSION: ClassVar[str] = "4.0.0"
    SUPPORTS_SINGLE_VIDEO_DOWNLOAD: ClassVar[bool] = False
    MISSING_CAPABILITIES: ClassVar[tuple[str, ...]] = (
        "single_video_media_url_resolution",
        "single_reel_download_url",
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
            base_url=resolved.facebook_api_base_url,
            api_token=resolved.facebook_api_token,
            timeout_seconds=resolved.facebook_api_timeout,
            transport=transport,
        )

    async def health(self) -> dict[str, Any]:
        return await self._request_json("GET", "/health", require_auth=False)

    async def ready(self) -> dict[str, Any]:
        return await self._request_json("GET", "/ready", require_auth=False)

    async def get_uid(
        self, url: str, *, method: Literal["GET", "POST"] = "GET"
    ) -> FacebookIdentityResponse:
        try:
            request = FacebookIdentityRequest(url=url)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        if method == "POST":
            payload = await self._request_json(
                "POST", "/v1/facebook/uid", json_body=request.model_dump()
            )
        else:
            payload = await self._request_json(
                "GET", "/v1/facebook/uid", params={"url": request.url}
            )
        try:
            return FacebookIdentityResponse.model_validate(payload)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None

    async def get_page_details(self, url: str) -> FacebookPageDetailsResponse:
        try:
            request = FacebookIdentityRequest(url=url)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        payload = await self._request_json(
            "GET", "/page/details", params={"url": request.url}
        )
        if not payload.get("resolved", True):
            raise_for_signal_text(
                str(payload.get("status") or "").casefold(),
                default_error=MediaProviderNotFoundError,
            )
        try:
            details = FacebookPageDetailsResponse.model_validate(payload)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        if not details.resolved:
            raise_for_signal_text(
                details.status.casefold(),
                default_error=MediaProviderNotFoundError,
            )
        return details

    async def get_reels(
        self,
        url: str,
        *,
        limit: int = 1000,
        cursor: str | None = None,
        method: Literal["GET", "POST"] = "GET",
    ) -> FacebookReelsResponse:
        try:
            request = FacebookReelsRequest(url=url, limit=limit, cursor=cursor)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        if method == "POST":
            payload = await self._request_json(
                "POST",
                "/v1/facebook/reels",
                json_body=request.model_dump(exclude_none=True),
            )
        else:
            params: dict[str, Any] = {"url": request.url, "limit": request.limit}
            if request.cursor is not None:
                params["cursor"] = request.cursor
            payload = await self._request_json("GET", "/v1/facebook/reels", params=params)
        try:
            result = FacebookReelsResponse.model_validate(payload)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        if not result.reels and result.upstream_status is not None:
            classify_upstream_status(result.upstream_status, payload)
        if not result.reels and result.retry_after is not None:
            raise MediaProviderRateLimitError()
        if not result.reels and result.scan.stop_reason:
            raise_for_signal_text(result.scan.stop_reason.casefold())
        return result

    async def get_page_reels(
        self,
        reels_page_id: str,
        *,
        limit: int = 50,
        cursor: str | None = None,
    ) -> FacebookPageReelsResponse:
        if (
            not isinstance(reels_page_id, str)
            or not _REELS_PAGE_ID_RE.fullmatch(reels_page_id)
            or not 1 <= limit <= 20000
            or (cursor is not None and (not cursor or len(cursor) > 8192))
        ):
            raise MediaProviderResponseError()
        params: dict[str, Any] = {"reels_page_id": reels_page_id, "limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        payload = await self._request_json("GET", "/page/reels", params=params)
        try:
            result = FacebookPageReelsResponse.model_validate(payload)
        except PydanticValidationError:
            raise MediaProviderResponseError() from None
        if not result.items:
            if result.upstream_status is not None:
                classify_upstream_status(result.upstream_status, payload)
            if result.retry_after is not None:
                raise MediaProviderRateLimitError()
            if result.pagination.error_code:
                raise_for_signal_text(result.pagination.error_code.casefold())
            if result.pagination.error_message:
                raise_for_signal_text(result.pagination.error_message.casefold())
        return result
