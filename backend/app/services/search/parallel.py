"""Parallel multi-source search across Crawl Ads, Meta Official, and the ADS Gateway.

The service fans out one bounded page per eligible provider, merges by Library ID,
applies per-field source enrichment, preserves local analytics, and carries an
opaque per-provider cursor for Load More.  It never persists cursor state on the
orchestrator: the cursor is the only source of pagination truth.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ProviderError, ToolNetError
from backend.app.core.logging import get_logger
from backend.app.providers.crawl_ads.client import PROVIDER as CRAWL_PROVIDER
from backend.app.providers.crawl_ads.client import CrawlAdsProvider
from backend.app.providers.gateway import GatewayClient
from backend.app.providers.gateway.schemas import CacheState, GatewayAdsPage
from backend.app.providers.meta_official.client import MetaOfficialClient
from backend.app.providers.meta_official.normalization import PROVIDER as META_PROVIDER
from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.search import Cursor
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.search.enrichment import merge_official_ad
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.freshness import evaluate_freshness_and_coverage
from backend.app.services.search.local import (
    LocalSearchService,
    with_observed_analytics,
)
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    SearchExecutionMode,
)
from backend.app.services.search.media_policy import permitted_temporary_media
from backend.app.services.search.relevance import score_ad

logger = get_logger(__name__)

COMMERCIAL_MARKETS = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR",
    "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK",
    "SI", "ES", "SE", "GB",
})

_UPSTREAM_PROVIDER_ALIASES: dict[str, str] = {"serpapi": "toolzerhub"}
_PROVIDER_PREFERENCE = {"toolzerhub": 0, "crawl_ads": 1, "meta_official": 2}
_PARALLEL_CURSOR_PREFIX = "parallel.v1."
_MAX_SEEN_IDS = 50
# Crawl Ads and the Gateway expose unstable or oversized native cursors; their
# providers are paginated client-side by re-reading a bounded prefix and slicing.
_MAX_PROVIDER_FETCH = 100


def _normalize_provider_name(name: str) -> str:
    return _UPSTREAM_PROVIDER_ALIASES.get(name.casefold(), name.casefold())


def _normalize_country(value: str | None, default: str) -> str:
    country = (value or default).strip().upper()
    return "GB" if country == "UK" else country


def _is_unset(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple, set, frozenset)):
        return not value
    return False


def _derive_display_provider(ad: NormalizedAd, sources: set[str] | None = None) -> str:
    """Pick one concrete provider for display; never return ``auto``."""
    counts: Counter[str] = Counter()
    for source in ad.field_sources.values():
        normalized = _normalize_provider_name(source)
        if normalized and normalized != "auto":
            counts[normalized] += 1
    for source in ad.data_sources or []:
        normalized = _normalize_provider_name(source)
        if normalized and normalized != "auto":
            counts[normalized] += 1
    for source in sources or set():
        normalized = _normalize_provider_name(source)
        if normalized and normalized != "auto":
            counts[normalized] += 1
    if ad.provider and ad.provider != "auto":
        counts[_normalize_provider_name(ad.provider)] += 1
    if counts:
        return min(
            counts,
            key=lambda provider: (
                -counts[provider],
                _PROVIDER_PREFERENCE.get(provider, 99),
                provider,
            ),
        )
    if sources:
        return min(
            sources, key=lambda item: (_PROVIDER_PREFERENCE.get(item, 99), item)
        )
    if ad.provider and ad.provider != "auto":
        return _normalize_provider_name(ad.provider)
    return "toolzerhub"


def _observed_at(ad: NormalizedAd, now: datetime) -> datetime:
    raw = ad.observed_at
    if not isinstance(raw, str) or not raw.strip():
        return now
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return now
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _status_from_active(is_active: bool | None) -> str:
    if is_active is True:
        return "active"
    if is_active is False:
        return "inactive"
    return "unknown"


def _upstream_active_status(query: LocalSearchQuery) -> str:
    """Project local status filters onto the upstream all/active/inactive contract."""
    if query.filters.statuses is not None:
        statuses = set(query.filters.statuses)
        if statuses == {"active"}:
            return "active"
        if statuses == {"inactive"}:
            return "inactive"
        return "all"
    if query.filters.active_status in {"active", "inactive", "all"}:
        return query.filters.active_status
    return "all"


def _media_index(media: list[AdMedia]) -> tuple[list[str] | None, list[str] | None, list[str] | None, list[str]]:
    images = [item.url for item in media if item.type == "image"] or None
    videos = [item.url for item in media if item.type == "video"] or None
    thumbnails = list(dict.fromkeys(item.thumbnail_url for item in media if item.thumbnail_url)) or None
    media_types = sorted({str(item.type) for item in media if item.type})
    return images, videos, thumbnails, media_types


@dataclass
class ProviderPageResult:
    """Result from one provider's page fetch."""

    provider: str
    items: list[NormalizedAd]
    has_next_page: bool
    cursor: str | None = None
    next_offset: int | None = None
    cache_status: CacheState | None = None
    error: Exception | None = None


@dataclass
class ParallelSearchState:
    """Opaque per-provider pagination state carried in the response cursor."""

    local_cursor: str | None = None
    crawl_cursor: str | None = None
    meta_cursor: str | None = None
    gateway_cursors: dict[str, str] = field(default_factory=dict)
    seen_library_ids: set[str] = field(default_factory=set)
    query_fingerprint: str = ""
    exhausted_providers: set[str] = field(default_factory=set)

    @staticmethod
    def query_fingerprint_for(query: LocalSearchQuery) -> str:
        return hashlib.sha256(
            query.model_dump_json(exclude={"cursor"}).encode()
        ).hexdigest()

    @staticmethod
    def decode_cursor(cursor: str) -> ParallelSearchState | None:
        """Decode a ``parallel.v1.`` cursor; return ``None`` for malformed input.
        Supports both compressed (gzip) and legacy uncompressed cursors.
        """
        if not cursor or not cursor.startswith(_PARALLEL_CURSOR_PREFIX):
            return None
        encoded = cursor.removeprefix(_PARALLEL_CURSOR_PREFIX)
        
        # Try compressed format first
        data = ParallelSearchState._decode_compressed_cursor(encoded)
        if data is None:
            # Fall back to legacy uncompressed format
            try:
                decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
                data = json.loads(decoded.decode())
            except (ValueError, TypeError, UnicodeDecodeError):
                return None
        
        if not isinstance(data, dict):
            return None
        local_cursor = data.get("local")
        crawl_cursor = data.get("crawl")
        meta_cursor = data.get("meta")
        gateway = data.get("gateway")
        seen = data.get("seen")
        fingerprint = data.get("fp")
        if not all(
            isinstance(value, (str, type(None)))
            for value in (local_cursor, crawl_cursor, meta_cursor, fingerprint)
        ):
            return None
        if not isinstance(gateway, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in gateway.items()
        ):
            return None
        if not isinstance(seen, list) or any(not isinstance(item, str) for item in seen):
            return None
        if fingerprint is not None and (not fingerprint or len(fingerprint) != 64):
            return None
        exhausted = data.get("exhausted")
        if not isinstance(exhausted, list) or any(not isinstance(item, str) for item in exhausted):
            exhausted = []
        return ParallelSearchState(
            local_cursor=local_cursor,
            crawl_cursor=crawl_cursor,
            meta_cursor=meta_cursor,
            gateway_cursors=dict(gateway),
            seen_library_ids=set(seen[-_MAX_SEEN_IDS:]),
            query_fingerprint=fingerprint or "",
            exhausted_providers=set(exhausted),
        )

    def encode(self) -> str:
        data = {
            "local": self.local_cursor,
            "crawl": self.crawl_cursor,
            "meta": self.meta_cursor,
            "gateway": self.gateway_cursors,
            "seen": sorted(self.seen_library_ids)[-_MAX_SEEN_IDS:],
            "fp": self.query_fingerprint,
            "exhausted": sorted(self.exhausted_providers),
        }
        # Compress with gzip before base64 encoding to stay within 32768 char cursor limit
        compressed = gzip.compress(json.dumps(data, separators=(",", ":")).encode())
        encoded = base64.urlsafe_b64encode(compressed).decode().rstrip("=")
        return _PARALLEL_CURSOR_PREFIX + encoded

    @staticmethod
    def _decode_compressed_cursor(encoded: str) -> dict[str, Any] | None:
        """Decode a gzip-compressed base64 cursor; return None if decoding fails."""
        try:
            compressed = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            decompressed = gzip.decompress(compressed)
            return json.loads(decompressed.decode())
        except (ValueError, TypeError, UnicodeDecodeError, gzip.BadGzipFile):
            return None


class ParallelSearchService:
    """Merge one bounded page from every eligible source without losing local facts."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        local_service: LocalSearchService | None = None,
        crawl_provider: CrawlAdsProvider | None = None,
        meta_client: MetaOfficialClient | None = None,
        gateway_client: GatewayClient | None = None,
        policies: SourcePolicyRegistry | None = None,
        policy: SourceStoragePolicy | None = None,
        http_client=None,
    ) -> None:
        self.settings = settings or get_settings()
        self.local_service = local_service
        self.benchmarks = local_service.benchmarks if local_service else BenchmarkRegistry()
        self.crawl_provider = crawl_provider
        self.meta_client = meta_client
        self.gateway_client = gateway_client
        self.policies = policies
        self.policy = policy
        self._http_client = http_client

    async def _ensure_providers(self) -> None:
        """Lazily create clients only when the application did not inject them."""
        if self._http_client is None:
            return
        if self.policies is None:
            from backend.app.services.collector.policy import configured_source_policies

            self.policies = configured_source_policies(self.settings)
        if self.crawl_provider is None:
            self.crawl_provider = CrawlAdsProvider(self.settings, self._http_client)
        if self.meta_client is None:
            self.meta_client = MetaOfficialClient(self.settings, self._http_client)
        if self.gateway_client is None:
            self.gateway_client = GatewayClient(self.settings, client=self._http_client)

    def _crawl_eligible(self, query: LocalSearchQuery) -> bool:
        if not self.settings.ads_live_requests_enabled:
            return False
        if not self.crawl_provider or not self.crawl_provider.configured:
            return False
        country = _normalize_country(query.filters.country, self.settings.default_country)
        if country != "VN":
            return False
        if self.policies:
            grant = self.policies.get(CRAWL_PROVIDER)
            if not (grant.allow_display or grant.storage_right in {"storable", "temporary_cache_only"}):
                return False
            if grant.allowed_countries is not None and country not in grant.allowed_countries:
                return False
        return True

    def _meta_eligible(self, query: LocalSearchQuery) -> bool:
        if not self.settings.ads_live_requests_enabled:
            return False
        if not self.meta_client or not self.meta_client.configured:
            return False
        country = _normalize_country(query.filters.country, self.settings.default_country)
        if country not in COMMERCIAL_MARKETS:
            return False
        if self.policies:
            grant = self.policies.get(META_PROVIDER)
            if grant.permission_status.casefold() in {
                "denied", "expired", "revoked", "unverified", "unknown", "suspended",
            }:
                return False
            if grant.allowed_countries is not None and country not in grant.allowed_countries:
                return False
        return True

    def _gateway_eligible(self, query: LocalSearchQuery) -> list[str]:
        if not self.settings.ads_live_requests_enabled or not self.gateway_client:
            return []
        if not query.keyword:
            return []
        if not self.policies:
            return ["auto"]
        country = _normalize_country(query.filters.country, self.settings.default_country)
        # Check if any gateway provider (toolzerhub/serpapi) has display permission for this country
        has_eligible = False
        for provider in ("toolzerhub", "serpapi"):
            grant = self.policies.get(provider)
            if not grant or not grant.allow_display:
                continue
            if grant.allowed_countries is not None and country not in grant.allowed_countries:
                continue
            has_eligible = True
            break
        if not has_eligible:
            return []
        # Use "auto" provider for Gateway search - it routes to available upstream providers
        # and handles failover. The actual storage provider is determined by the response.
        return ["auto"]

    async def search(
        self,
        request: LocalFirstSearchRequest,
        *,
        local_result: LocalFirstSearchResponse | None = None,
        state: ParallelSearchState | None = None,
    ) -> tuple[LocalFirstSearchResponse, ParallelSearchState]:
        response, state, _ = await self.search_with_sources(request, local_result=local_result, state=state)
        return response, state

    async def search_with_sources(
        self, request: LocalFirstSearchRequest, *, local_result: LocalFirstSearchResponse | None = None,
        state: ParallelSearchState | None = None,
    ) -> tuple[LocalFirstSearchResponse, ParallelSearchState, list[ProviderPageResult]]:
        """Return the merged display and the original observations for policy-aware storage."""
        await self._ensure_providers()

        query = request.query
        mode = request.execution_mode or self.settings.local_search_default_mode
        fingerprint = ParallelSearchState.query_fingerprint_for(query)
        if state is None:
            state = ParallelSearchState(query_fingerprint=fingerprint)
        elif state.query_fingerprint != fingerprint:
            raise InvalidPaginationError()

        if local_result is None:
            if self.local_service is None:
                raise ProviderError()
            local_query = query.model_copy(update={"cursor": state.local_cursor})
            local_result = await self.local_service.search(local_query, execution_mode=mode)

        if not query.keyword:
            response, state = self._local_only_response(local_result, state, mode, "skipped_browse_mode")
            return response, state, []

        crawl_ok = mode != "local_only" and self._crawl_eligible(query) and CRAWL_PROVIDER not in state.exhausted_providers
        meta_ok = mode != "local_only" and self._meta_eligible(query) and META_PROVIDER not in state.exhausted_providers
        gateway_providers = (
            [p for p in self._gateway_eligible(query) if p not in state.exhausted_providers]
            if mode != "local_only" else []
        )
        if not (crawl_ok or meta_ok or gateway_providers):
            response, state = self._local_only_response(local_result, state, mode, "no_providers_eligible")
            return response, state, []

        tasks: list[asyncio.Task[ProviderPageResult]] = []
        provider_names: list[str] = []
        if crawl_ok:
            tasks.append(asyncio.create_task(self._fetch_crawl(query, state.crawl_cursor)))
            provider_names.append(CRAWL_PROVIDER)
        if meta_ok:
            tasks.append(asyncio.create_task(self._fetch_meta(query, state.meta_cursor)))
            provider_names.append(META_PROVIDER)
        for provider in gateway_providers:
            tasks.append(
                asyncio.create_task(
                    self._fetch_gateway(
                        query, provider, state.gateway_cursors.get(provider)
                    )
                )
            )
            provider_names.append(provider)

        results = await asyncio.gather(*tasks, return_exceptions=True)
        provider_results: list[ProviderPageResult] = []
        for provider, result in zip(provider_names, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                logger.warning(
                    "parallel_provider_failed provider=%s error=%s",
                    provider,
                    type(result).__name__,
                )
                provider_results.append(
                    ProviderPageResult(
                        provider=provider,
                        items=[],
                        has_next_page=False,
                        error=result,
                    )
                )
            else:
                provider_results.append(result)

        merged = await self._merge_results(
            local_result, provider_results, query, state, mode
        )
        return merged, state, provider_results

    def _local_only_response(
        self,
        local: LocalFirstSearchResponse,
        state: ParallelSearchState,
        mode: SearchExecutionMode,
        status: str,
    ) -> tuple[LocalFirstSearchResponse, ParallelSearchState]:
        state.local_cursor = local.next_cursor if local.has_more else None
        has_more = bool(local.has_more and local.next_cursor)
        response = local.model_copy(
            update={
                "upstream_attempted": False,
                "upstream_status": status,
                "partial_result": False,
                "next_cursor": state.encode() if has_more else None,
            }
        )
        return response, state

    def _build_crawl_query(self, query: LocalSearchQuery, cursor: str | None) -> dict[str, Any]:
        params: dict[str, Any] = {
            "keyword": query.keyword or "",
            "country": _normalize_country(query.filters.country, self.settings.default_country),
            "active_status": _upstream_active_status(query),
            "media_type": query.filters.media_type,
            "page_size": query.page_size,
        }
        if cursor:
            params["cursor"] = cursor
        return params

    def _build_meta_query(self, query: LocalSearchQuery) -> dict[str, Any]:
        params: dict[str, Any] = {
            "country": _normalize_country(query.filters.country, self.settings.default_country),
            "active_status": _upstream_active_status(query),
            "limit": query.page_size,
            "media_type": query.filters.media_type,
            "keyword": query.keyword,
        }
        if query.exact_match:
            params["exact_match"] = True
        if query.filters.publisher_platforms:
            params["publisher_platforms"] = query.filters.publisher_platforms
        return params

    def _build_gateway_query(
        self, query: LocalSearchQuery, provider: str, cursor: str | None
    ) -> dict[str, Any]:
        # Gateway provider rejects page_size > 10 with 422; cap at 10 for stability.
        page_size = min(query.page_size, 10)
        params: dict[str, Any] = {
            "keyword": query.keyword or "",
            "country": _normalize_country(query.filters.country, self.settings.default_country),
            "active_status": _upstream_active_status(query),
            "media_type": query.filters.media_type,
            "page_size": page_size,
            "provider": provider,
            "exact_match": query.exact_match,
        }
        if cursor:
            params["cursor"] = cursor
        if query.filters.publisher_platforms:
            params["publisher_platforms"] = query.filters.publisher_platforms
        return params

    async def _fetch_crawl(
        self, query: LocalSearchQuery, cursor: str | None
    ) -> ProviderPageResult:
        assert self.crawl_provider is not None
        params = self._build_crawl_query(query, cursor)
        try:
            cached = await self.crawl_provider.search_ads(**params, cache_only=True)
            if cached is not None:
                items = self._normalize_crawl_ads(cached, query)
                has_more = _crawl_has_more(cached)
                next_cursor = _crawl_cursor(cached) if has_more else None
                return ProviderPageResult(
                    provider=CRAWL_PROVIDER,
                    items=items,
                    has_next_page=has_more,
                    cursor=next_cursor,
                    cache_status="hit",
                )
            raw = await self.crawl_provider.search_ads(**params, cache_only=False)
            if raw is None:
                return ProviderPageResult(
                    provider=CRAWL_PROVIDER,
                    items=[],
                    has_next_page=False,
                    cursor=None,
                )
            items = self._normalize_crawl_ads(raw, query)
            has_more = _crawl_has_more(raw)
            next_cursor = _crawl_cursor(raw) if has_more else None
            return ProviderPageResult(
                provider=CRAWL_PROVIDER,
                items=items,
                has_next_page=has_more,
                cursor=next_cursor,
            )
        except (ProviderError, ValidationError) as exc:
            return ProviderPageResult(
                provider=CRAWL_PROVIDER,
                items=[],
                has_next_page=False,
                cursor=None,
                error=exc,
            )

    def _normalize_crawl_ads(
        self, raw: dict[str, Any], query: LocalSearchQuery
    ) -> list[NormalizedAd]:
        from backend.app.providers.crawl_ads.normalization import normalize_ad

        rows = raw.get("ads")
        if not isinstance(rows, list):
            return []
        key = self.settings.crawl_ads_api_key
        secret = key.get_secret_value().strip() if key else ""
        platforms = set(query.filters.publisher_platforms or [])
        ads: dict[str, NormalizedAd] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            ad = normalize_ad(
                row,
                collected_at=raw.get("collected_at"),
                secret=secret,
            )
            if platforms and not platforms.intersection(ad.publisher_platforms):
                continue
            existing = ads.get(ad.library_id)
            if existing is not None and existing.page_id != ad.page_id:
                continue
            ads[ad.library_id] = merge_official_ad(existing, ad) if existing else ad
        return list(ads.values())

    async def _fetch_meta(
        self, query: LocalSearchQuery, cursor: str | None
    ) -> ProviderPageResult:
        assert self.meta_client is not None
        params = self._build_meta_query(query)
        try:
            ads, next_cursor = await self.meta_client.archive_page(
                **params,
                after=cursor,
            )
            return ProviderPageResult(
                provider=META_PROVIDER,
                items=ads,
                cursor=next_cursor,
                has_next_page=bool(next_cursor),
            )
        except (ProviderError, ValidationError) as exc:
            return ProviderPageResult(
                provider=META_PROVIDER,
                items=[],
                cursor=None,
                has_next_page=False,
                error=exc,
            )

    async def _fetch_gateway(
        self, query: LocalSearchQuery, provider: str, cursor: str | None
    ) -> ProviderPageResult:
        assert self.gateway_client is not None
        params = self._build_gateway_query(query, provider, cursor)
        try:
            response = await self.gateway_client.search_ads(**params, cache_only=False)
            payload = response.get("data")
            if not isinstance(payload, dict):
                return ProviderPageResult(
                    provider=provider,
                    items=[],
                    has_next_page=False,
                    cursor=None,
                    cache_status=response.get("cache"),
                )
            page = GatewayAdsPage.model_validate(payload)
            normalized: list[NormalizedAd] = []
            for ad in page.items:
                if ad.provider == "auto":
                    normalized.append(
                        NormalizedAd.model_validate(
                            {**ad.model_dump(), "provider": provider}
                        )
                    )
                else:
                    normalized.append(ad)
            has_more = bool(page.has_more)
            next_cursor = page.next_cursor if has_more else None
            return ProviderPageResult(
                provider=provider,
                items=normalized,
                has_next_page=has_more,
                cursor=next_cursor,
                cache_status=response.get("cache"),
            )
        except (ToolNetError, ValidationError) as exc:  # provider boundaries fail closed per source
            logger.warning(
                "parallel_gateway_failed provider=%s error=%s",
                provider,
                type(exc).__name__,
            )
            return ProviderPageResult(
                provider=provider,
                items=[],
                has_next_page=False,
                cursor=None,
                error=exc,
            )

    async def _merge_results(
        self,
        local: LocalFirstSearchResponse,
        provider_results: list[ProviderPageResult],
        query: LocalSearchQuery,
        state: ParallelSearchState,
        mode: SearchExecutionMode,
    ) -> LocalFirstSearchResponse:
        now = datetime.now(UTC)
        local_by_id: dict[str, LocalSearchAd] = {}
        normalized: dict[str, NormalizedAd] = {}
        sources: dict[str, set[str]] = {}

        for local_ad in local.items:
            library_id = local_ad.library_id
            if library_id in state.seen_library_ids:
                continue
            local_by_id[library_id] = local_ad
            local_sources = {
                _normalize_provider_name(provider)
                for provider in [*local_ad.providers, local_ad.provider]
                if provider and provider != "auto"
            }
            sources[library_id] = local_sources or {local_ad.provider}
            converted = self._local_to_normalized(local_ad)
            if converted is not None:
                normalized[library_id] = converted

        attempted = 0
        succeeded = 0
        failed_providers: list[str] = []
        new_ids_per_provider: dict[str, set[str]] = {}
        for result in provider_results:
            attempted += 1
            if result.error is not None:
                failed_providers.append(result.provider)
                new_ids_per_provider[result.provider] = set()
                continue
            succeeded += 1
            new_ids: set[str] = set()
            for ad in result.items:
                library_id = ad.library_id
                if library_id in state.seen_library_ids:
                    continue
                new_ids.add(library_id)
                provider = _normalize_provider_name(result.provider)
                clean = self._filter_upstream_ad(ad)
                existing = normalized.get(library_id)
                if existing is not None:
                    normalized[library_id] = merge_official_ad(existing, clean)
                else:
                    normalized[library_id] = clean
                sources.setdefault(library_id, set()).add(provider)
            new_ids_per_provider[result.provider] = new_ids
            # Mark provider as exhausted if no new unique IDs returned
            if not new_ids and result.has_next_page:
                state.exhausted_providers.add(result.provider)

        final: list[LocalSearchAd] = []
        for library_id, merged in normalized.items():
            base = local_by_id.get(library_id)
            item = (
                self._merge_missing_into_local(base, merged, sources.get(library_id, set()), query)
                if base is not None
                else self._local_from_upstream(merged, sources.get(library_id, set()), query, now)
            )
            if item is None:
                continue
            if base is None or item.field_sources != base.field_sources:
                freshness_seconds = (
                    self.local_service.settings.local_search_freshness_seconds
                    if self.local_service is not None
                    else 86_400
                )
                item = with_observed_analytics(
                    item,
                    self.benchmarks,
                    now,
                    supplemental=base is not None,
                    status_freshness_seconds=freshness_seconds,
                )
            scored = score_ad(item, query.keyword or "", "keyword")
            item = item.model_copy(update={"relevance": scored})
            final.append(item)

        for library_id, base in local_by_id.items():
            if library_id in normalized:
                continue
            item = base.model_copy(
                update={
                    "provider": _derive_display_provider(
                        self._local_to_normalized(base) or NormalizedAd(
                            provider=base.provider,
                            library_id=base.library_id,
                        ),
                        sources.get(library_id, set()),
                    ),
                    "providers": sorted(sources.get(library_id, set())),
                    "relevance": score_ad(base, query.keyword or "", "keyword"),
                }
            )
            final.append(item)

        final.sort(
            key=lambda item: item.relevance.total if item.relevance else 0,
            reverse=True,
        )
        state.seen_library_ids.update(item.library_id for item in final)

        state.local_cursor = local.next_cursor if local.has_more else None
        for result in provider_results:
            if result.error is not None:
                continue
            if result.provider == CRAWL_PROVIDER:
                state.crawl_cursor = result.cursor
            elif result.provider == META_PROVIDER:
                state.meta_cursor = result.cursor
            else:
                if result.cursor is not None:
                    state.gateway_cursors[result.provider] = result.cursor

        has_more = bool(local.has_more and local.next_cursor)
        for result in provider_results:
            if (result.error is None
                and result.has_next_page
                and result.cursor is not None
                and result.provider not in state.exhausted_providers):
                has_more = True
        next_cursor: Cursor | None = state.encode() if has_more else None

        all_failed = attempted > 0 and succeeded == 0
        partial = attempted > 0 and succeeded > 0 and len(failed_providers) > 0
        if all_failed:
            status = "failed_all_providers"
        elif partial:
            status = "partial_success"
        elif attempted:
            status = "succeeded"
        else:
            status = "no_providers_eligible"

        logger.info(
            "parallel_search_merged local=%d merged=%d attempted=%d "
            "succeeded=%d failed=%s has_more=%s providers=%s",
            len(local.items),
            len(final),
            attempted,
            succeeded,
            ",".join(failed_providers) or "-",
            has_more,
            ",".join(sorted({item.provider for item in final})),
        )

        freshness, coverage = evaluate_freshness_and_coverage(
            items=final,
            has_more=has_more,
            query=query,
            min_results=local.coverage.min_results_threshold,
            freshness_seconds=local.freshness.freshness_threshold_seconds,
            evaluated_at=now,
        )
        coverage = coverage.model_copy(
            update={
                "scope_description": (
                    "Parallel search across Crawl Ads, Meta Official, "
                    "and ToolNet ADS Gateway"
                )
            }
        )
        return LocalFirstSearchResponse(
            items=final,
            returned_count=len(final),
            has_more=has_more,
            next_cursor=next_cursor,
            search_mode=mode,
            data_source="hybrid" if attempted else "local",
            freshness_status=freshness.status,
            coverage_status=coverage.status,
            last_observed_at=freshness.last_observed_at,
            upstream_attempted=attempted > 0,
            upstream_status=status,
            partial_result=partial,
            query_fingerprint=state.query_fingerprint,
            oldest_observed_at=freshness.oldest_observed_at,
            latest_source_updated_at=freshness.latest_source_updated_at,
            freshness=freshness,
            coverage=coverage,
            gateway_requests_made=sum(
                1
                for result in provider_results
                if result.provider not in {CRAWL_PROVIDER, META_PROVIDER}
                and result.error is None
            ),
            meta_official_requests_made=sum(
                1
                for result in provider_results
                if result.provider == META_PROVIDER and result.error is None
            ),
            crawl_ads_requests_made=sum(
                1
                for result in provider_results
                if result.provider == CRAWL_PROVIDER and result.error is None
            ),
        )

    def _local_to_normalized(self, ad: LocalSearchAd) -> NormalizedAd | None:
        try:
            return NormalizedAd.model_validate(
                ad.model_dump(exclude={"relevance", "analytics"})
            )
        except ValidationError:
            logger.warning("parallel_local_normalization_failed library_id=%s", ad.library_id)
            return None

    def _filter_upstream_ad(self, ad: NormalizedAd) -> NormalizedAd:
        media = self._permitted_media(ad)
        images, videos, thumbnails, _ = _media_index(media)
        return ad.model_copy(
            update={
                "media": media,
                "images": images,
                "videos": videos,
                "thumbnails": thumbnails,
            }
        )

    def _permitted_media(self, ad: NormalizedAd) -> list[AdMedia]:
        if self.policies is None:
            return []
        permitted: list[AdMedia] = []
        for item in ad.media:
            owner = _normalize_provider_name(
                ad.media_sources.get(item.url)
                or ad.field_sources.get("media")
                or ad.provider
            )
            policy = self.policies.get(owner)
            permitted.extend(permitted_temporary_media([item], policy))
        return permitted

    def _merge_missing_into_local(
        self,
        base: LocalSearchAd,
        merged: NormalizedAd,
        source_providers: set[str],
        query: LocalSearchQuery,
    ) -> LocalSearchAd:
        excluded = {
            "analytics",
            "relevance",
            "provider",
            "providers",
            "data_sources",
            "field_sources",
            "field_provenance",
            "media_sources",
            "media",
        }
        updates: dict[str, Any] = {}
        for key, value in merged.model_dump().items():
            if key in excluded or _is_unset(value):
                continue
            if _is_unset(getattr(base, key, None)):
                updates[key] = value

        for name in ("field_sources", "field_provenance"):
            supplemental = {k: v for k, v in getattr(merged, name).items() if k in updates}
            if supplemental:
                updates[name] = {**getattr(base, name), **supplemental}

        existing_media_urls = {item.url for item in base.media}
        merged_media = self._permitted_media(merged)
        additions = [item for item in merged_media if item.url not in existing_media_urls]
        if additions:
            media = [*base.media, *additions]
            updates["media"] = media
            images, videos, thumbnails, media_types = _media_index(media)
            updates.update(
                {
                    "images": images,
                    "videos": videos,
                    "thumbnails": thumbnails,
                    "creative_media_types": media_types,
                }
            )

        providers = sorted(
            {
                _normalize_provider_name(provider)
                for provider in [*source_providers, *base.providers, base.provider]
                if provider and provider != "auto"
            }
        )
        updates["providers"] = providers or [base.provider]
        updates["provider"] = _derive_display_provider(merged, set(providers))
        updates["data_sources"] = sorted(
            {
                _normalize_provider_name(source)
                for source in [*merged.data_sources, *providers]
                if source and source != "auto"
            }
        )
        return base.model_copy(update=updates)

    def _local_from_upstream(
        self,
        ad: NormalizedAd,
        source_providers: set[str],
        query: LocalSearchQuery,
        now: datetime,
    ) -> LocalSearchAd | None:
        media = self._permitted_media(ad)
        images, videos, thumbnails, media_types = _media_index(media)
        observation = _observed_at(ad, now)
        providers = sorted(
            {
                _normalize_provider_name(provider)
                for provider in [*source_providers, ad.provider]
                if provider and provider != "auto"
            }
        )
        country = ad.country or (query.filters.country or "").strip().upper()
        data = {
            **ad.model_dump(),
            "platform": query.filters.platform or "meta",
            "status": _status_from_active(ad.is_active),
            "country_code": country if len(country) == 2 and country.isalpha() else None,
            "first_seen_at": observation,
            "last_seen_at": observation,
            "source_updated_at": observation,
            "providers": providers,
            "provider": _derive_display_provider(ad, set(providers)),
            "media": media,
            "images": images,
            "videos": videos,
            "thumbnails": thumbnails,
            "creative_media_types": media_types,
            "analytics": AdAnalytics(),
            "relevance": score_ad(ad, query.keyword or "", "keyword"),
        }
        try:
            return LocalSearchAd.model_validate(data)
        except ValidationError as exc:
            logger.warning(
                "parallel_upstream_conversion_failed library_id=%s error=%s",
                ad.library_id,
                exc.errors()[:2],
            )
            return None


def _crawl_cursor(raw: dict[str, Any]) -> str | None:
    value = raw.get("cursor") or raw.get("next_cursor")
    return value if isinstance(value, str) and value else None


def _crawl_has_more(raw: dict[str, Any]) -> bool:
    return bool(raw.get("has_next_page") or raw.get("has_more"))


async def create_parallel_search_service(
    settings: Settings,
    local_service: LocalSearchService,
    policies: SourcePolicyRegistry,
    policy: SourceStoragePolicy,
    http_client,
) -> ParallelSearchService:
    """Factory used by the application dependency wiring."""
    return ParallelSearchService(
        settings=settings,
        local_service=local_service,
        crawl_provider=CrawlAdsProvider(settings, http_client),
        meta_client=MetaOfficialClient(settings, http_client),
        gateway_client=GatewayClient(settings, client=http_client),
        policies=policies,
        policy=policy,
        http_client=http_client,
    )
