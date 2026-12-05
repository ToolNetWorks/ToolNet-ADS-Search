"""Bounded GET-only client for the verified Crawl Ads 1.0 REST contract."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from collections import OrderedDict
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    LiveRequestsDisabledError,
    ProviderAuthenticationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from backend.app.providers.usage import record_provider_request

PROVIDER = "crawl_ads"
Params = dict[str, str | int | bool]


class CrawlAdsBlockedError(ProviderUnavailableError):
    code = "CRAWL_ADS_ACCESS_BLOCKED"
    message = "Crawl Ads upstream access is blocked"
    retryable = False


class CrawlAdsProvider:
    """One pooled transport, bounded cache and single-flight gate per application.

    Readiness never probes Meta. Data requests never use refresh/include_details,
    retry, job creation, proxy rotation or circuit-reset operations.
    """

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http
        self._gate = asyncio.Lock()
        self._cache: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._cache_bytes = 0
        self._access_blocked = False

    @property
    def configured(self) -> bool:
        key = self.settings.crawl_ads_api_key
        return bool(self.settings.crawl_ads_enabled and key and key.get_secret_value().strip())

    def _base(self) -> str:
        try:
            parts = urlsplit(self.settings.crawl_ads_base_url)
            address = ipaddress.ip_address(parts.hostname or "")
            valid = (parts.scheme == "http" and (address.is_loopback or address in ipaddress.ip_network("172.16.0.0/12")
                     or address in ipaddress.ip_network("10.0.0.0/8") or address in ipaddress.ip_network("192.168.0.0/16"))
                     and parts.port is not None and not parts.username and not parts.password
                     and parts.path in ("", "/") and not parts.query and not parts.fragment)
        except ValueError:
            valid = False
        if not valid:
            raise ProviderUnavailableError()
        return self.settings.crawl_ads_base_url.rstrip("/")

    @staticmethod
    def _identifier(value: str) -> str:
        if re.fullmatch(r"[0-9]{5,32}", value) is None:
            raise ProviderResponseError()
        return value

    @staticmethod
    def _cache_key(path: str, params: Params) -> str:
        return path + json.dumps(params, sort_keys=True, ensure_ascii=False)

    def cached(self, path: str, params: Params) -> dict[str, Any] | None:
        key = self._cache_key(path, params)
        entry = self._cache.get(key)
        if entry is None:
            return None
        if entry[0] <= monotonic():
            self._cache_bytes -= len(self._cache.pop(key)[1])
            return None
        self._cache.move_to_end(key)
        return json.loads(entry[1])

    async def ready(self) -> bool:
        if not self.configured or self._access_blocked:
            return False
        try:
            payload = await self._http("/ready", {})
        except (ProviderUnavailableError, ProviderResponseError, ProviderAuthenticationError, ProviderTimeoutError):
            return False
        checks = payload.get("checks")
        return (payload.get("status") == "ready" and payload.get("api_key_configured") is True
                and isinstance(checks, dict) and bool(checks) and all(value is True for value in checks.values())
                and checks.get("upstream_access_available") is True)

    async def _http(self, path: str, params: Params) -> dict[str, Any]:
        key = self.settings.crawl_ads_api_key
        if key is None:
            raise ProviderUnavailableError()
        try:
            async with self.http.stream(
                "GET", self._base() + path, params=params,
                headers={"X-API-Key": key.get_secret_value().strip(), "Accept": "application/json"},
                timeout=httpx.Timeout(self.settings.crawl_ads_timeout, connect=min(3, self.settings.crawl_ads_timeout)),
                follow_redirects=False,
            ) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 4_194_304:
                        raise ProviderResponseError()
                    body.extend(chunk)
                if response.status_code == 403:
                    self._access_blocked = True
                    raise CrawlAdsBlockedError()
                if response.status_code == 401:
                    raise ProviderAuthenticationError()
                try:
                    payload = json.loads(body)
                except (ValueError, RecursionError):
                    raise ProviderResponseError() from None
                if not isinstance(payload, dict):
                    raise ProviderResponseError()
                error = payload.get("error")
                code = str(error.get("code")) if isinstance(error, dict) else str(error or "")
                if code in {"278", "403", "upstream_blocked", "upstream_circuit_open"}:
                    self._access_blocked = True
                    raise CrawlAdsBlockedError()
                if not response.is_success or error:
                    raise ProviderUnavailableError()
                return payload
        except httpx.TimeoutException:
            raise ProviderTimeoutError() from None
        except httpx.RequestError:
            raise ProviderUnavailableError() from None

    async def _get(self, path: str, params: Params, *, cache_only: bool = False) -> dict[str, Any] | None:
        if not self.configured:
            raise ProviderUnavailableError()
        cached = self.cached(path, params)
        if cached is not None or cache_only:
            return cached
        if not self.settings.ads_live_requests_enabled:
            raise LiveRequestsDisabledError()
        try:
            async with asyncio.timeout(self.settings.crawl_ads_timeout):
                return await self._fetch_once(path, params)
        except TimeoutError:
            raise ProviderTimeoutError() from None

    async def _fetch_once(self, path: str, params: Params) -> dict[str, Any]:
        async with self._gate:
            cached = self.cached(path, params)
            if cached is not None:
                return cached
            if not await self.ready():
                raise ProviderUnavailableError()
            record_provider_request(PROVIDER, path)
            payload = await self._http(path, params)
            encoded = json.dumps(payload, ensure_ascii=False).encode()
            key = self._cache_key(path, params)
            self._cache[key] = (monotonic() + self.settings.crawl_ads_cache_ttl, encoded)
            self._cache_bytes += len(encoded)
            while len(self._cache) > 64 or self._cache_bytes > 8_388_608:
                self._cache_bytes -= len(self._cache.popitem(last=False)[1])
            return payload

    async def search_ads(self, *, keyword: str, country: str, active_status: str = "active",
                         media_type: str = "all", page_size: int = 10, cursor: str | None = None,
                         offset: int = 0, cache_only: bool = False) -> dict[str, Any] | None:
        # Crawl Ads API doesn't support offset; offset is handled client-side by the caller.
        # Only fetch from API on first page (offset=0); subsequent pages return None
        # to signal the caller should use local search results instead.
        if offset > 0:
            return None
        params: Params = {"query": keyword, "country": country, "active_status": active_status,
                          "media_type": media_type, "limit": page_size, "include_details": False}
        if cursor:
            params["cursor"] = cursor
        return await self._get("/v1/meta/ads/search", params, cache_only=cache_only)

    async def get_page_ads(self, *, page_id: str, country: str, active_status: str = "all",
                           media_type: str = "all", page_size: int = 10, cursor: str | None = None,
                           cache_only: bool = False) -> dict[str, Any] | None:
        params: Params = {"country": country, "active_status": active_status, "media_type": media_type,
                          "limit": page_size, "include_details": False}
        if cursor:
            params["cursor"] = cursor
        return await self._get(f"/v1/meta/pages/{self._identifier(page_id)}/ads", params, cache_only=cache_only)

    async def get_ad_details(self, library_id: str, *, cache_only: bool = False) -> dict[str, Any] | None:
        return await self._get(f"/v1/meta/ads/{self._identifier(library_id)}", {}, cache_only=cache_only)

    async def get_transparency(self, library_id: str, *, cache_only: bool = False) -> dict[str, Any] | None:
        return await self._get(f"/v1/meta/ads/{self._identifier(library_id)}/transparency", {}, cache_only=cache_only)

    async def get_creatives(self, library_id: str, *, cache_only: bool = False) -> dict[str, Any] | None:
        return await self._get(f"/v1/meta/ads/{self._identifier(library_id)}/creatives", {}, cache_only=cache_only)

    async def search_pages(self, *, keyword: str, country: str, limit: int = 20,
                           cache_only: bool = False) -> dict[str, Any] | None:
        return await self._get("/v1/meta/pages/search", {"query": keyword, "country": country, "limit": limit}, cache_only=cache_only)
