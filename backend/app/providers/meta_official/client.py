"""One bounded, authenticated GET to the pinned Graph Ads Archive endpoint."""

import json
from datetime import UTC, datetime
from typing import Any

import httpx

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    LiveRequestsDisabledError,
    ProviderAuthenticationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from backend.app.providers.meta_official.normalization import FIELD_NAMES, normalize_ad
from backend.app.providers.usage import record_provider_request
from backend.app.schemas.ads import NormalizedAd


class MetaOfficialClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http

    @property
    def configured(self) -> bool:
        token = self.settings.meta_access_token
        return bool(self.settings.meta_official_enabled and token and token.get_secret_value().strip())

    async def archive(
        self, *, country: str, active_status: str, limit: int, keyword: str | None = None,
        page_id: str | None = None, exact_match: bool = False, media_type: str = "all",
        publisher_platforms: list[str] | str | None = None,
    ) -> list[NormalizedAd]:
        """Backward-compatible single-page archive call."""
        ads, _ = await self.archive_page(
            country=country,
            active_status=active_status,
            limit=limit,
            keyword=keyword,
            page_id=page_id,
            exact_match=exact_match,
            media_type=media_type,
            publisher_platforms=publisher_platforms,
        )
        return ads

    async def archive_page(
        self, *, country: str, active_status: str, limit: int, keyword: str | None = None,
        page_id: str | None = None, exact_match: bool = False, media_type: str = "all",
        publisher_platforms: list[str] | str | None = None, after: str | None = None,
    ) -> tuple[list[NormalizedAd], str | None]:
        """Fetch one archive page and return its normalized ads plus the next cursor."""
        if not self.settings.ads_live_requests_enabled:
            raise LiveRequestsDisabledError()
        if not self.configured or self.settings.meta_access_token is None:
            raise ProviderUnavailableError()
        token = self.settings.meta_access_token.get_secret_value().strip()
        params: dict[str, str | int] = {
            "ad_reached_countries": json.dumps([country]), "ad_type": "ALL",
            "ad_active_status": active_status.upper(), "fields": ",".join(FIELD_NAMES), "limit": limit,
        }
        if after:
            params["after"] = after
        if page_id is not None:
            params["search_page_ids"] = json.dumps([page_id])
        elif keyword:
            params["search_terms"] = keyword
        else:
            raise ProviderResponseError()
        if exact_match:
            params["search_type"] = "KEYWORD_EXACT_PHRASE"
        if media_type != "all":
            params["media_type"] = media_type.upper()
        if publisher_platforms:
            platforms = publisher_platforms.split(",") if isinstance(publisher_platforms, str) else publisher_platforms
            params["publisher_platforms"] = json.dumps([p.upper() for p in platforms])
        endpoint = f"{self.settings.meta_api_base_url}/{self.settings.meta_api_version}/ads_archive"
        try:
            record_provider_request("meta_official", "ads_archive")
            async with self.http.stream(
                "GET", endpoint, params=params, headers={"Authorization": f"Bearer {token}"},
                follow_redirects=False, timeout=min(self.settings.ads_api_timeout, 15),
            ) as response:
                if response.status_code in (401, 403):
                    raise ProviderAuthenticationError()
                if not response.is_success:
                    raise ProviderUnavailableError()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 4_194_304:
                        raise ProviderResponseError()
                    body.extend(chunk)
        except httpx.TimeoutException:
            raise ProviderTimeoutError() from None
        except httpx.RequestError:
            raise ProviderUnavailableError() from None
        try:
            payload: Any = json.loads(body)
            rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(rows, list) or len(rows) > limit:
                raise ProviderResponseError()
            now = datetime.now(UTC)
            ads = [
                ad
                for row in rows
                if (ad := normalize_ad(row, observed_at=now, token=token, active_status=active_status))
                is not None
                and (page_id is None or ad.page_id == page_id)
            ]
            return ads, _next_cursor(payload)
        except (ValueError, RecursionError):
            raise ProviderResponseError() from None


def _next_cursor(payload: Any) -> str | None:
    """Read the Graph API ``after`` cursor only when another page is advertised."""
    if not isinstance(payload, dict):
        return None
    paging = payload.get("paging")
    if not isinstance(paging, dict) or not paging.get("next"):
        return None
    cursors = paging.get("cursors")
    if not isinstance(cursors, dict):
        return None
    after = cursors.get("after")
    if not isinstance(after, str) or not after or len(after) > 4096:
        return None
    return after
