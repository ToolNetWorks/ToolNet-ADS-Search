"""Cache-first commercial archive routing and bounded cross-request coalescing."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from time import monotonic
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from backend.app.core.exceptions import ProviderError, ToolNetError
from backend.app.providers.gateway import (
    GatewayBusyError,
    GatewayClient,
    GatewayResponseError,
)
from backend.app.providers.gateway.schemas import GatewayAdsPage
from backend.app.providers.meta_official.client import MetaOfficialClient
from backend.app.providers.meta_official.normalization import PROVIDER
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.search.crawl_routing import CrawlAdsRouting
from backend.app.services.search.enrichment import merge_official_ad, missing_groups
from backend.app.services.search.relevance import matches_product
from backend.app.services.search.schemas import PageAdsQuery, SearchQuery

if TYPE_CHECKING:
    from backend.app.services.collector.policy import (
        SourcePolicyRegistry,
        SourceStoragePolicy,
    )

COMMERCIAL_MARKETS = frozenset(["AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "GB"])
ArchiveQuery = SearchQuery | PageAdsQuery


class OfficialFirstRouting:
    """Shared by requests using one backend credential and source-policy configuration."""

    def __init__(self, meta: MetaOfficialClient, policy: SourceStoragePolicy,
                 *, policies: SourcePolicyRegistry | None = None, crawl: CrawlAdsRouting | None = None) -> None:
        self.meta = meta
        self.policy = policy
        self.policies = policies
        self.crawl = crawl
        self._pending: dict[tuple[str, bool], asyncio.Task[dict[str, Any]]] = {}
        self._pages: OrderedDict[str, tuple[float, list[NormalizedAd]]] = OrderedDict()

    def eligible(self, query: ArchiveQuery) -> bool:
        return (query.provider in {"auto", PROVIDER} and self.meta.configured
                and self.meta.settings.ads_live_requests_enabled
                and query.country in COMMERCIAL_MARKETS
                and not query.cursor and (not isinstance(query, SearchQuery) or len(query.keyword) <= 100)
                and (self.policy.allowed_countries is None or query.country in self.policy.allowed_countries)
                and self.policy.permission_status.casefold() not in {"denied", "expired", "revoked"})

    async def fetch(self, query: ArchiveQuery, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any]:
        key = (query.model_dump_json(), cache_only)
        task = self._pending.get(key)
        if task is None:
            if len(self._pending) >= 128:
                raise GatewayBusyError()
            task = asyncio.create_task(self._fetch(query, gateway, cache_only=cache_only))
            self._pending[key] = task
            task.add_done_callback(lambda finished: self._finish(key, finished))
        return await asyncio.shield(task)

    def _finish(self, key: tuple[str, bool], task: asyncio.Task[dict[str, Any]]) -> None:
        self._pending.pop(key, None)
        if not task.cancelled():
            task.exception()  # Retrieve exceptions even when the original HTTP caller disconnected.

    async def _fetch(self, query: ArchiveQuery, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any]:
        if self.crawl is not None:
            result = await self.crawl.fetch(query, gateway, cache_only=cache_only)
            if result is not None:
                return result
        if not self.eligible(query):
            return await _gateway_page(query, gateway, query.provider, cache_only)
        cache_key = query.model_dump_json()
        cached = self._pages.get(cache_key)
        hit = cached is not None and cached[0] > monotonic()
        if cached is not None and hit:
            official = cached[1]
            self._pages.move_to_end(cache_key)
        elif cache_only:
            # A Gateway cache outage must not prevent an authorized direct lookup.
            try:
                return await _gateway_page(query, gateway, query.provider, True)
            except ToolNetError:
                return {"success": True, "cache": "miss", "data": None}
        else:
            try:
                official = await self.meta.archive(
                    country=query.country, active_status=query.active_status, limit=query.page_size,
                    keyword=query.keyword if isinstance(query, SearchQuery) else None,
                    page_id=query.page_id if isinstance(query, PageAdsQuery) else None,
                    exact_match=isinstance(query, SearchQuery) and query.exact_match,
                    media_type=query.media_type, publisher_platforms=query.publisher_platforms,
                )
            except ProviderError:
                if query.provider == PROVIDER:
                    raise
                return await self._supplement(query, gateway, cache_only=False)

        if query.provider == PROVIDER:
            self._cache_page(query, official)
            return _official_page(official, hit)
        if hit:
            # The first live page already attempted supplementation. Serve the
            # cached page instead of issuing another live Gateway request.
            if isinstance(query, SearchQuery):
                official = [ad for ad in official if matches_product(ad, query.keyword)]
            return _official_page(official, True)
        if isinstance(query, SearchQuery):
            official = [ad for ad in official if matches_product(ad, query.keyword)]
        if not official:
            return await self._supplement(query, gateway, cache_only=cache_only)
        self._cache_page(query, official)
        if not any(missing_groups(ad) for ad in official):
            return _official_page(official, hit)

        provider = _supplement_provider(query)
        try:
            extra = await self._supplement(query, gateway, cache_only=cache_only)
            if extra["data"] is None:
                return _official_page(official, hit)
            page = GatewayAdsPage.model_validate(extra["data"])
            if page.provider != provider or any(ad.provider != provider for ad in page.items):
                raise GatewayResponseError()
        except (ToolNetError, ValidationError):
            return _official_page(official, hit)
        matches: dict[tuple[str, str], NormalizedAd] = {}
        for item in page.items:
            if item.page_id is not None:
                matches[(item.library_id, item.page_id)] = item
        ads = [merge_official_ad(ad, matches[(ad.library_id, ad.page_id)])
               if ad.page_id is not None and (ad.library_id, ad.page_id) in matches else ad
               for ad in official]
        self._cache_page(query, ads)
        return _official_page(ads, hit, supplement_cache=extra.get("cache"))

    async def _supplement(self, query: ArchiveQuery, gateway: GatewayClient, *, cache_only: bool) -> dict[str, Any]:
        provider = _supplement_provider(query)
        cached = await _gateway_page(query, gateway, provider, True)
        if cached.get("cache") in {"hit", "stale"} and cached.get("data") is not None:
            return cached
        if cached.get("cache") != "miss" or cached.get("data") is not None:
            raise GatewayResponseError()
        if cache_only or not self.meta.settings.ads_live_requests_enabled:
            return cached
        if self.policies is not None:
            grant = self.policies.get(provider)
            if (not (grant.allow_display or grant.storage_right == "storable")
                    or grant.permission_status.casefold() in {"denied", "revoked", "expired", "unverified", "unknown", "suspended"}
                    or (grant.allowed_countries is not None and query.country not in grant.allowed_countries)):
                return cached
        return await _gateway_page(query, gateway, provider, False)

    def _cache_page(self, query: ArchiveQuery, ads: list[NormalizedAd]) -> None:
        if self.policy.storage_right not in {"storable", "temporary_cache_only"}:
            return
        ttl = min(self.meta.settings.search_cache_ttl, (self.policy.retention_period_days or 1) * 86400)
        if self.policies is not None:
            for source in {owner for ad in ads for owner in ad.data_sources}:
                grant = self.policies.get(source)
                if grant.storage_right not in {"storable", "temporary_cache_only"}:
                    return
                ttl = min(ttl, (grant.retention_period_days or 1) * 86400)
        self._pages[query.model_dump_json()] = (monotonic() + ttl, ads)
        if len(self._pages) > 32:
            self._pages.popitem(last=False)


def _official_page(ads: list[NormalizedAd], hit: bool, *, supplement_cache: str | None = None) -> dict[str, Any]:
    unified = any(ad.provider == "auto" for ad in ads)
    provider = "auto" if unified else PROVIDER
    items = [ad.model_copy(update={"provider": provider}).model_dump(exclude_none=True) for ad in ads]
    return {"success": True, "provider": provider, "cache": "hit" if hit else None,
            "direct_archive": True, "supplement_cache": supplement_cache,
            "data": {"provider": provider, "items": items, "count": len(items)}}


def _supplement_provider(query: ArchiveQuery) -> str:
    return "serpapi" if query.publisher_platforms else "toolzerhub"


async def _gateway_page(query: ArchiveQuery, gateway: GatewayClient, provider: str, cache_only: bool) -> dict[str, Any]:
    params = query.model_dump(exclude={"mode"})
    params.update(provider=provider, cache_only=cache_only)
    if isinstance(query, SearchQuery):
        return await gateway.search_ads(**params)
    return await gateway.get_page_ads(**params)
