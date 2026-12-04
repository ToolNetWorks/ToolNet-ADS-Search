"""VN commercial routing through the independent internal Crawl Ads source."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections import OrderedDict
from time import monotonic
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from backend.app.core.exceptions import (
    ProviderError,
    ProviderResponseError,
    ProviderUnavailableError,
    ToolNetError,
)
from backend.app.providers.crawl_ads.client import PROVIDER, CrawlAdsProvider
from backend.app.providers.crawl_ads.normalization import normalize_ad
from backend.app.providers.gateway import GatewayClient
from backend.app.providers.gateway.schemas import GatewayAdsPage
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.search.enrichment import merge_official_ad, missing_groups
from backend.app.services.search.schemas import (
    AdDetailsQuery,
    PageAdsQuery,
    SearchQuery,
)

Query = SearchQuery | PageAdsQuery | AdDetailsQuery

if TYPE_CHECKING:
    from backend.app.services.collector.policy import SourcePolicyRegistry


class CrawlAdsRouting:
    def __init__(self, provider: CrawlAdsProvider, policies: SourcePolicyRegistry) -> None:
        self.provider = provider
        self.policies = policies
        self._results: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._pending: dict[tuple[str, bool], asyncio.Task[dict[str, Any] | None]] = {}

    def eligible(self, query: Query) -> bool:
        return (self.provider.configured and query.provider in {"auto", PROVIDER} and query.country == "VN"
                and self._permitted(PROVIDER, query.country)
                and (isinstance(query, AdDetailsQuery) or not query.cursor or query.cursor.startswith("crawl.v1."))
                and (not isinstance(query, AdDetailsQuery) or query.page_id is not None))

    def _permitted(self, provider: str, country: str) -> bool:
        grant = self.policies.get(provider)
        return (provider in self.policies.displayable_providers()
                and (grant.allowed_countries is None or country in grant.allowed_countries))

    def _remember(self, key: str, result: dict[str, Any]) -> None:
        self._results[key] = (monotonic() + self.provider.settings.crawl_ads_cache_ttl, result)
        self._results.move_to_end(key)
        if len(self._results) > 32:
            self._results.popitem(last=False)

    async def fetch(self, query: Query, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any] | None:
        key = (type(query).__name__ + query.model_dump_json(), cache_only)
        task = self._pending.get(key)
        if task is None:
            if len(self._pending) >= 64:
                raise ProviderUnavailableError()
            task = asyncio.create_task(self._fetch(query, gateway, cache_only=cache_only))
            self._pending[key] = task
            task.add_done_callback(lambda done: self._finish(key, done))
        return await asyncio.shield(task)

    def _finish(self, key: tuple[str, bool], task: asyncio.Task[dict[str, Any] | None]) -> None:
        self._pending.pop(key, None)
        if not task.cancelled():
            task.exception()

    async def _fetch(self, query: Query, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any] | None:
        if not self.eligible(query):
            if query.provider == PROVIDER:
                raise ProviderUnavailableError()
            return None
        key = type(query).__name__ + query.model_dump_json()
        cached = self._results.get(key)
        if cached and cached[0] > monotonic():
            self._results.move_to_end(key)
            return {**cached[1], "cache": "hit"}
        if cached:
            self._results.pop(key)
        # Crawl's REST API has no cache-only parameter. Only our local cache may
        # satisfy cache-only probes; never silently turn one into a fresh crawl.
        try:
            raw = await self._crawl(query, cache_only=cache_only)
            if raw is None:
                return {"success": True, "cache": "miss", "data": None}
            result = self._normalize(raw, query)
            result["cache"] = "hit" if cache_only else None
        except (ProviderError, ValidationError):
            if query.provider == PROVIDER:
                raise
            if not isinstance(query, AdDetailsQuery) and query.cursor:
                raise ProviderUnavailableError() from None
            return await self._gateway(query, gateway, cache_only=cache_only)
        if query.provider == PROVIDER:
            self._remember(key, result)
            return result
        ads = self._ads(result, query)
        if not ads or any(missing_groups(ad) for ad in ads):
            try:
                extra = await self._gateway(query, gateway, cache_only=cache_only)
                if extra.get("data") is not None:
                    if not ads:
                        return extra
                    matches = {(ad.library_id, ad.page_id): ad for ad in self._ads(extra, query) if ad.page_id}
                    ads = [merge_official_ad(ad, matches[(ad.library_id, ad.page_id)])
                           if ad.page_id is not None and (ad.library_id, ad.page_id) in matches else ad for ad in ads]
                    result = self._envelope(ads, query, result)
                    result["cache"] = "hit" if cache_only else None
            except (ToolNetError, ValidationError):
                pass  # Preserve authorized primary facts when supplementation fails.
        self._remember(key, result)
        return result

    async def _crawl(self, query: Query, *, cache_only: bool) -> dict[str, Any] | None:
        if isinstance(query, AdDetailsQuery):
            return await self.provider.get_ad_details(query.library_id, cache_only=cache_only)
        params = query.model_dump(exclude={"provider", "mode", "publisher_platforms", "exact_match"})
        if query.cursor:
            params["cursor"] = self._cursor(query, query.cursor, decode=True)
        if isinstance(query, SearchQuery):
            return await self.provider.search_ads(**params, cache_only=cache_only)
        return await self.provider.get_page_ads(**params, cache_only=cache_only)

    def _normalize(self, raw: dict[str, Any], query: Query) -> dict[str, Any]:
        key = self.provider.settings.crawl_ads_api_key
        secret = key.get_secret_value().strip() if key else ""
        if isinstance(query, AdDetailsQuery):
            ad = normalize_ad(raw, secret=secret)
            if (ad.library_id, ad.page_id) != (query.library_id, query.page_id):
                raise ProviderResponseError()
            return self._envelope([ad], query)
        rows = raw.get("ads")
        if not isinstance(rows, list) or len(rows) > query.page_size or raw.get("country") != query.country:
            raise ProviderResponseError()
        ads: dict[str, NormalizedAd] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ProviderResponseError()
            ad = normalize_ad(row, collected_at=raw.get("collected_at"), secret=secret)
            if isinstance(query, PageAdsQuery) and ad.page_id != query.page_id:
                raise ProviderResponseError()
            platforms = query.publisher_platforms or []
            if isinstance(platforms, str):
                platforms = platforms.split(",")
            if platforms and not set(platforms).intersection(ad.publisher_platforms):
                continue
            existing = ads.get(ad.library_id)
            if existing is not None and existing.page_id != ad.page_id:
                raise ProviderResponseError()
            ads[ad.library_id] = merge_official_ad(existing, ad) if existing else ad
        cursor = raw.get("cursor") if raw.get("has_next_page") is True else None
        if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 4096 or cursor == query.cursor):
            raise ProviderResponseError()
        return self._envelope(list(ads.values()), query, {"next_cursor": self._cursor(query, cursor) if cursor else None})

    @staticmethod
    def _cursor(query: SearchQuery | PageAdsQuery, value: str, *, decode: bool = False) -> str:
        fingerprint = hashlib.sha256(query.model_dump_json(exclude={"cursor"}).encode()).hexdigest()
        if not decode:
            return "crawl.v1." + base64.urlsafe_b64encode(json.dumps([fingerprint, value]).encode()).decode()
        try:
            bound, cursor = json.loads(base64.b64decode(value.removeprefix("crawl.v1."), altchars=b"-_", validate=True))
            if bound == fingerprint and isinstance(cursor, str) and 0 < len(cursor) <= 4096:
                return cursor
        except (ValueError, TypeError):
            pass
        raise ProviderResponseError()

    @staticmethod
    def _ads(result: dict[str, Any], query: Query) -> list[NormalizedAd]:
        if isinstance(query, AdDetailsQuery):
            return [NormalizedAd.model_validate(result["data"])]
        return GatewayAdsPage.model_validate(result["data"]).items

    @staticmethod
    def _envelope(ads: list[NormalizedAd], query: Query, previous: dict[str, Any] | None = None) -> dict[str, Any]:
        provider = "auto" if any(ad.provider == "auto" for ad in ads) else PROVIDER
        items = [ad.model_copy(update={"provider": provider}).model_dump(exclude_none=True) for ad in ads]
        cursor = (previous or {}).get("next_cursor")
        if previous and isinstance(previous.get("data"), dict):
            cursor = previous["data"].get("next_cursor")
        data = items[0] if isinstance(query, AdDetailsQuery) else {
            "provider": provider, "items": items, "count": len(items), "next_cursor": cursor,
            "has_more": cursor is not None,
        }
        return {"success": True, "provider": provider, "data": data, "cache": None,
                "direct_crawl": True}

    async def _gateway(self, query: Query, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any]:
        provider = "serpapi" if not isinstance(query, AdDetailsQuery) and query.publisher_platforms else "toolzerhub"
        params = query.model_dump(exclude={"mode"})
        params["provider"] = provider
        operation = (gateway.get_ad_details if isinstance(query, AdDetailsQuery) else
                     gateway.search_ads if isinstance(query, SearchQuery) else gateway.get_page_ads)
        cached = await operation(**params, cache_only=True)
        if cached.get("cache") in {"hit", "stale"} and cached.get("data") is not None:
            return cached
        if cached.get("cache") != "miss" or cached.get("data") is not None:
            raise ProviderResponseError()
        if cache_only or not self.provider.settings.ads_live_requests_enabled or not self._permitted(provider, query.country):
            return cached
        return await operation(**params)
