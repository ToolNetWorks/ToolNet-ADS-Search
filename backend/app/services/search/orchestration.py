"""Local-first search orchestration coordinating LocalSearch, Gateway, and Collector."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ToolNetError
from backend.app.core.logging import get_logger
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector.exceptions import (
    InvalidAdvertisementError,
    SourceStorageDeniedError,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.collector.schemas import IngestSearchRequest
from backend.app.services.collector.service import CollectorService
from backend.app.services.collector.transparency import transparency_for_storage
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    DataSource,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    SearchExecutionMode,
)
from backend.app.services.search.media_policy import (
    permitted_temporary_media as _permitted_temporary_media,
)
from backend.app.services.search.parallel import (
    ParallelSearchService,
    ParallelSearchState,
    create_parallel_search_service,
)
from backend.app.services.search.relevance import matches_product, product_match_tier
from backend.app.services.search.schemas import (
    PageAdsQuery,
    PaginationState,
    SearchAd,
    SearchResponse,
    SearchResults,
)
from backend.app.services.search.service import SearchService
from backend.app.services.search.strategy import LocalFirstStrategy
from backend.app.utils.text_normalization import (
    product_noun_queries,
    product_query_variants,
)

logger = get_logger(__name__)


def _clean_template_placeholder(value: str | None, fallback: str | None) -> str | None:
    """Replace {{product.name}} and similar placeholders with meaningful content."""
    if not value or not value.strip():
        return fallback
    if value.strip().startswith("{{") and value.strip().endswith("}}"):
        return fallback
    return value


class LocalFirstSearchOrchestrator:
    """Execute local search first and supplement via parallel multi-source search when permitted."""

    def __init__(
        self,
        *,
        local_service: LocalSearchService,
        search_service: SearchService | None = None,
        collector_service: CollectorService | None = None,
        settings: Settings | None = None,
        strategy: LocalFirstStrategy | None = None,
        parallel_search: ParallelSearchService | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        source_policy: SourceStoragePolicy | None = None,
        http_client=None,
    ) -> None:
        self.local_service = local_service
        self.search_service = search_service
        self.collector_service = collector_service
        self.settings = settings or local_service.settings or get_settings()
        self.strategy = strategy or LocalFirstStrategy()
        self.parallel_search = parallel_search
        self.policy_registry = policy_registry
        self.source_policy = source_policy
        self.http_client = http_client

    async def search(
        self, request: LocalFirstSearchRequest, *, local_result: LocalFirstSearchResponse | None = None,
        gateway_query: SearchQuery | None = None,
        parallel_state: ParallelSearchState | None = None,
    ) -> LocalFirstSearchResponse:
        """Run local-first search flow with parallel multi-source upstream when available."""

        mode = request.execution_mode or self.settings.local_search_default_mode

        # Decode the parallel cursor when the caller did not pass the state.
        if (
            parallel_state is None
            and request.query.cursor is not None
            and request.query.cursor.startswith("parallel.v1.")
        ):
            parallel_state = ParallelSearchState.decode_cursor(request.query.cursor)

        # Local search must receive a local cursor, never the opaque parallel cursor.
        if parallel_state is not None:
            local_query = request.query.model_copy(
                update={"cursor": parallel_state.local_cursor}
            )
        else:
            local_query = request.query

        if local_result is None:
            local_result = await self.local_service.search(local_query, execution_mode=mode)

        decision = self.strategy.evaluate(
            request=request,
            local_response=local_result,
            settings=self.settings,
            has_search_service=self.search_service is not None,
            has_collector_service=self.collector_service is not None,
            is_parallel_page=parallel_state is not None,
        )

        # Use parallel search if available and configured AND strategy allows upstream calls
        # (parallel search makes live upstream requests, so we respect the strategy decision)
        if (decision.should_call_upstream and
            self.parallel_search is not None and
            self.policy_registry is not None and
            self.source_policy is not None):
            # Lazy-initialize parallel search if needed
            if self.parallel_search.crawl_provider is None and self.http_client:
                self.parallel_search = await create_parallel_search_service(
                    settings=self.settings,
                    local_service=self.local_service,
                    policies=self.policy_registry,
                    policy=self.source_policy,
                    http_client=self.http_client,
                )

            # Use parallel search with the original query (which has the parallel cursor)
            parallel_request = LocalFirstSearchRequest(
                query=request.query,
                execution_mode=mode,
                idempotency_key=request.idempotency_key,
                upstream_access=request.upstream_access,
            )
            parallel_result, _ = await self.parallel_search.search(
                parallel_request,
                local_result=local_result,
                state=parallel_state,
            )

            # Still ingest results through collector for persistence
            if self.collector_service is not None and parallel_result.upstream_attempted:
                await self._ingest_parallel_results(parallel_request, parallel_result)

            return parallel_result

        # If strategy doesn't allow upstream, respect decision (no parallel search)
        if not decision.should_call_upstream:
            if decision.exception is not None:
                raise decision.exception
            partial = (
                mode == "auto"
                and not decision.local_sufficient
                and local_result.returned_count > 0
            )
            return local_result.model_copy(
                update={
                    "upstream_attempted": False,
                    "upstream_status": decision.block_reason,
                    "partial_result": partial,
                }
            )

        # Fallback to original sequential gateway search
        assert self.search_service is not None
        assert self.collector_service is not None

        # Use gateway offset from parallel state if available (for Load More pagination)
        gateway_offset = 0
        if parallel_state and parallel_state.gateway_offsets:
            # Gateway normalizes "auto" to "toolzerhub", so try both
            gateway_offset = parallel_state.gateway_offsets.get("toolzerhub") or parallel_state.gateway_offsets.get("auto") or 0

        submitted = self._build_gateway_query(request.query, self.search_service)
        # Override cursor with parallel state offset if available (gateway expects cursor as string)
        if gateway_offset > 0:
            submitted = submitted.model_copy(update={"cursor": str(gateway_offset)})
        gateway_query = gateway_query or submitted
        self.search_service.filters.validate(gateway_query, "search")

        # HTTP phase executes strictly outside any database transaction.
        responses: list[SearchResponse] = []
        gateway_requests_made = 0
        try:
            first_page = await self.search_service.search(gateway_query, match_query=submitted)
            gateway_requests_made += 1
            responses.append(first_page)

            current = first_page
            while (
                gateway_requests_made < decision.allowed_upstream_pages
                and current.data.has_next_page
                and current.data.pagination.next_cursor is not None
            ):
                current = await self.search_service.next_page(
                    gateway_query, current.data.pagination
                )
                gateway_requests_made += 1
                responses.append(current)
        except ToolNetError as exc:
            if mode == "refresh":
                raise
            return local_result.model_copy(
                update={
                    "upstream_attempted": True,
                    "upstream_status": f"failed_{exc.code.lower()}",
                    "partial_result": True,
                    "gateway_requests_made": gateway_requests_made,
                }
            )

        return await self._merge_pages(request, local_result, mode, gateway_query, responses, gateway_requests_made)

    async def _ingest_parallel_results(
        self,
        request: LocalFirstSearchRequest,
        parallel_result: LocalFirstSearchResponse,
    ) -> None:
        """Persist upstream-derived parallel results without failing the search."""
        if self.collector_service is None:
            return

        # Only new upstream records need ingestion; stored local ads are already
        # persisted and must not create a second observation for the same page.
        search_ads: list[SearchAd] = []
        for item in parallel_result.items:
            if item.advertisement_id is not None:
                continue
            norm_ad = NormalizedAd.model_validate(
                item.model_dump(exclude={"relevance", "analytics"})
            )
            search_ads.append(
                SearchAd.model_validate(
                    {**norm_ad.model_dump(), "relevance": item.relevance}
                )
            )
        if not search_ads:
            return

        providers = sorted({item.provider for item in parallel_result.items})
        page_provider = providers[0] if providers else "parallel"
        results = SearchResults(
            schema_version="unified-response-v2",
            provider=page_provider,
            count=len(search_ads),
            items=search_ads,
            has_next_page=parallel_result.has_more,
            pagination=PaginationState(
                query_fingerprint=parallel_result.query_fingerprint,
                next_cursor=parallel_result.next_cursor,
                seen_library_ids=frozenset(),
            ),
        )
        response = SearchResponse(
            success=True,
            data=results,
            provider=page_provider,
            request_id=None,
            cache=None,
        )
        active_status = request.query.filters.active_status
        if active_status == "active":
            collector_active_status: Literal["all", "active", "inactive"] = "active"
        elif active_status == "inactive":
            collector_active_status = "inactive"
        else:
            collector_active_status = "all"
        collector_query = SearchQuery(
            provider=page_provider,
            country=request.query.filters.country or self.settings.default_country,
            keyword=request.query.keyword or "",
            active_status=collector_active_status,
            media_type=request.query.filters.media_type,
            exact_match=request.query.exact_match,
            page_size=request.query.page_size,
            cursor=request.query.cursor,
            publisher_platforms=request.query.filters.publisher_platforms,
        )
        try:
            await self.collector_service.ingest_search_response(
                IngestSearchRequest(
                    response=response,
                    query=collector_query,
                    platform=request.query.filters.platform or "meta",
                    operation="parallel_search",
                    idempotency_key=(
                        f"parallel:{request.idempotency_key}"
                        if request.idempotency_key
                        else None
                    ),
                )
            )
        except (ToolNetError, ValueError, TypeError, OSError) as exc:
            logger.warning("parallel_ingest_failed error=%s", type(exc).__name__)

    async def cached_search(
        self, request: LocalFirstSearchRequest, local: LocalFirstSearchResponse,
    ) -> LocalFirstSearchResponse | SearchQuery | None:
        """Serve relevant cached evidence, or identify the first untried Gateway query."""
        if self.search_service is None or self.collector_service is None:
            return None
        original = self._build_gateway_query(request.query, self.search_service)
        try:
            first = await self.search_service.cached_search(original)
            if first is not None and any(matches_product(ad, original.keyword) for ad in first.data.items):
                return await self._merge_pages(request, local, "auto", original, [first], 1)

            pending = None
            reads = 1
            for query in _recovery_queries(original, first):
                page = await self.search_service.cached_search(query, match_query=original)
                reads += 1
                if page is None:
                    if pending is None:
                        pending = query
                    continue
                if any(matches_product(ad, original.keyword) for ad in page.data.items):
                    return await self._merge_pages(request, local, "auto", query, [page], reads)
            if first is None:
                return None
            if pending is not None:
                return pending
            return await self._merge_pages(request, local, "auto", original, [first], reads)
        except ToolNetError as exc:
            return local.model_copy(update={"upstream_status": f"failed_{exc.code.lower()}", "partial_result": True})

    async def merge_page_results(
        self, query: LocalSearchQuery, local: LocalFirstSearchResponse, page: SearchResponse,
        submission_key: str, *, page_id: str,
    ) -> LocalFirstSearchResponse:
        matching = [item for item in page.data.items if item.page_id == page_id]
        filtered = page.model_copy(update={"data": page.data.model_copy(update={"items": matching, "count": len(matching)})})
        request = LocalFirstSearchRequest(query=query, execution_mode="auto", idempotency_key=submission_key)
        page_query = PageAdsQuery(page_id=page_id, provider="auto", country=query.filters.country or self.settings.default_country)
        return await self._merge_pages(request, local, "auto", page_query, [filtered], 1)

    async def _merge_pages(
        self, request: LocalFirstSearchRequest, local_result: LocalFirstSearchResponse,
        mode: SearchExecutionMode, gateway_query: SearchQuery | PageAdsQuery, responses: list[SearchResponse],
        gateway_requests_made: int,
    ) -> LocalFirstSearchResponse:
        assert self.collector_service is not None
        total_raw_items = sum(len(resp.data.items) for resp in responses)
        # Do not persist unrelated provider results into the shared search library.
        for index, response in enumerate(responses):
            relevant = [
                ad for ad in response.data.items
                if not request.query.keyword or matches_product(ad, request.query.keyword)
            ]
            responses[index] = response.model_copy(update={
                "data": response.data.model_copy(update={"items": relevant, "count": len(relevant)})
            })

        if not any(response.data.items for response in responses):
            return local_result.model_copy(update={
                "upstream_attempted": True,
                "upstream_status": "succeeded",
                "partial_result": False,
                "gateway_requests_made": gateway_requests_made,
                "gateway_cache_state": responses[0].cache,
            })

        # Gateway has already selected and authorized the normalized response for use.
        # Collector storage rights only control persistence; a denied write must not
        # discard data that Gateway returned for display.
        platform = request.query.filters.platform or "meta"
        total_inserted = 0
        total_updated = 0
        temporary_ads: list[LocalSearchAd] = []
        local_data_changed = False
        has_persistable_response = False
        restricted_response_count = 0
        existing_ids = {
            item.library_id for item in local_result.items
        }
        country = request.query.filters.country or self.settings.default_country
        pages = []
        for response in responses:
            pages.extend(_storage_pages(response, self.local_service.policy_registry.storable_providers()))
            pages.append(response)
        for page_index, resp in enumerate(pages):
            if not resp.data.items:
                continue
            source_policy = self.local_service.policy_registry.get(resp.data.provider)
            if (
                source_policy.allowed_countries is not None
                and country != "ALL"
                and country.upper() not in source_policy.allowed_countries
            ):
                restricted_response_count += 1
                continue
            ingest_key = (
                f"local-first:{request.idempotency_key}:p{page_index}"
                if request.idempotency_key is not None
                else None
            )
            try:
                ingest_result = await self.collector_service.ingest_search_response(
                    IngestSearchRequest(
                        response=resp,
                        query=gateway_query,
                        platform=platform,
                        operation="local_first_search",
                        idempotency_key=ingest_key,
                    )
                )
                has_persistable_response = True
                if ingest_result.idempotent_replay is not True or any(
                    ad.library_id not in existing_ids and (
                        not request.query.keyword or matches_product(ad, request.query.keyword)
                    ) for ad in resp.data.items
                ):
                    # A concurrent Collector may have finished after our initial local read.
                    local_data_changed = True
            except SourceStorageDeniedError as exc:
                if exc.reason == "country_out_of_scope":
                    restricted_response_count += 1
                    continue
                temporary_ads.extend(
                    _temporary_gateway_ads(
                        response=resp,
                        platform=platform,
                        policy=source_policy,
                        existing=existing_ids,
                    )
                )
                continue
            except InvalidAdvertisementError:
                if mode == "refresh":
                    raise
                return local_result.model_copy(
                    update={
                        "upstream_attempted": True,
                        "upstream_status": "failed_invalid_upstream_records",
                        "partial_result": True,
                        "gateway_requests_made": gateway_requests_made,
                        "gateway_cache_state": responses[0].cache,
                    }
                )
            total_inserted += ingest_result.counts.records_inserted
            total_updated += ingest_result.counts.records_updated

        refreshed = (
            await self.local_service.search(request.query, execution_mode=mode)
            if local_data_changed
            else local_result
        )
        if temporary_ads:
            existing = {item.library_id for item in refreshed.items}
            temporary_ads = [
                item
                for item in temporary_ads
                if item.library_id not in existing
            ]
        result_items = [*refreshed.items, *temporary_ads]
        keyword = request.query.keyword
        if keyword and request.query.resolved_sort_by == "relevance" and temporary_ads:
            result_items.sort(key=lambda ad: (
                product_match_tier(ad, keyword),
                ad.relevance.total if ad.relevance is not None else 0,
            ), reverse=request.query.sort_direction == "desc")
        data_source = _resolve_data_source(
            local_before_count=local_result.returned_count,
            refreshed_count=len(result_items),
            total_raw_items=sum(len(resp.data.items) for resp in responses),
            total_inserted=total_inserted,
            total_updated=total_updated,
        )
        direct_archive = any(getattr(resp, "direct_archive", False) is True for resp in responses)
        scope_note = (
            f"Collected {gateway_requests_made} upstream page(s) "
            f"({total_raw_items} raw item(s)) via {gateway_query.provider}; "
            "display is authorized by Gateway; storage and media limits remain source-specific."
        )
        if direct_archive:
            data_source = "hybrid" if local_result.items or any(r.provider == "auto" for r in responses) else "meta_official"
            scope_note = "Meta Ad Library archive for the submitted country; supplemental facts retain source ownership."
        return refreshed.model_copy(
            update={
                "items": result_items,
                "returned_count": len(result_items),
                "has_more": refreshed.has_more if not temporary_ads else False,
                "next_cursor": refreshed.next_cursor if not temporary_ads else None,
                "data_source": data_source,
                "upstream_attempted": True,
                "upstream_status": (
                    "succeeded_temporary"
                    if temporary_ads and not has_persistable_response
                    else "succeeded_partial_source_restricted"
                    if restricted_response_count
                    else "succeeded_temporary"
                    if temporary_ads
                    else "succeeded"
                ),
                "partial_result": bool(restricted_response_count),
                "gateway_requests_made": gateway_requests_made,
                "gateway_cache_state": getattr(responses[0], "supplement_cache", None) if direct_archive else responses[0].cache,
                "upstream_scope_note": scope_note,
            }
        )

    def _build_gateway_query(
        self, query: LocalSearchQuery, search_service: SearchService
    ) -> SearchQuery:
        assert query.keyword is not None
        capabilities = search_service.filters.capabilities("auto")
        country = query.filters.country or self.settings.default_country

        if query.filters.statuses is not None:
            status_set = set(query.filters.statuses)
            if status_set == {"active"}:
                active_status = "active"
            elif status_set == {"inactive"}:
                active_status = "inactive"
            else:
                active_status = "all"
        elif query.filters.active_status in {"active", "inactive", "all"}:
            active_status = query.filters.active_status
        else:
            active_status = "all"

        # Include publisher_platforms if supported by the provider
        publisher_platforms = None
        if "publisher_platforms" in capabilities.filters and query.filters.publisher_platforms:
            publisher_platforms = query.filters.publisher_platforms

        return SearchQuery(
            provider="auto",
            country=country,
            keyword=query.keyword,
            active_status=active_status,  # type: ignore[arg-type]
            media_type=query.filters.media_type,
            exact_match=query.exact_match,
            page_size=min(query.page_size, capabilities.max_page_size),
            cursor=None,  # Local cursors must never be sent to the Gateway.
            mode=query.mode,
            publisher_platforms=publisher_platforms,
        )


def _recovery_queries(original: SearchQuery, page: SearchResponse | None) -> list[SearchQuery]:
    """After an irrelevant page, probe alternatives in cache before using one live job."""
    queries = []
    if not original.exact_match and len(original.keyword.split()) > 1:
        names = product_noun_queries(original.keyword) or product_query_variants(original.keyword)
        # Quoted retrieval avoids repeating an unordered search full of unrelated ads.
        for keyword in (names or (original.keyword,))[:2]:
            if len(keyword) <= 250:
                queries.append(original.model_copy(update={"keyword": keyword, "exact_match": True}))
    if page is not None and page.data.has_next_page and page.data.pagination.next_cursor:
        queries.append(original.model_copy(update={"cursor": page.data.pagination.next_cursor}))
    return queries


def _storage_pages(response: SearchResponse, permitted: frozenset[str]) -> list[SearchResponse]:
    """Partition unified data by attested source before Collector applies its grants."""
    if response.data.provider != "auto" or not permitted:
        return []
    groups: dict[str, list[SearchAd]] = {}
    for ad in response.data.items:
        for part in storage_records(ad, permitted):
            groups.setdefault(part.provider, []).append(part)
    return [response.model_copy(update={"provider": source, "data": response.data.model_copy(
        update={"provider": source, "items": items, "count": len(items)},
    )}) for source, items in sorted(groups.items())]


def storage_records(ad: SearchAd, permitted: frozenset[str]) -> list[SearchAd]:
    """Separate a unified result by field ownership before applying storage grants."""
    if ad.provider != "auto":
        return [ad] if ad.provider in permitted else []
    if not ad.page_id or not ad.field_sources.get("library_id"):
        return []
    records = []
    owners = set(ad.field_sources.values()) | set(ad.media_sources.values())
    for source in sorted(permitted.intersection(owners)):
        fields = {key for key, owner in ad.field_sources.items() if owner == source and key in NormalizedAd.model_fields}
        payload = ad.model_dump(include=fields)
        provenance = {k: v for k, v in ad.field_provenance.items() if k in fields}
        media = []
        for item in ad.media:
            url_owner = ad.media_sources.get(item.url, ad.field_sources.get("media"))
            thumb_owner = ad.media_sources.get(item.thumbnail_url or "", url_owner)
            if source not in {url_owner, thumb_owner}:
                continue
            media.append(item.model_copy(update={"thumbnail_url": item.thumbnail_url if thumb_owner == source else None}))
        timestamps = {info["observed_at"] for info in provenance.values() if isinstance(info.get("observed_at"), str)}
        if owners == {source}:
            payload.update(ad.model_dump(include={"data_completeness", "enrichment_status", "missing_fields"}))
        records.append(SearchAd.model_validate({
            **payload, "library_id": ad.library_id, "page_id": ad.page_id,
            "provider": source, "media": media, "data_sources": [source],
            "observed_at": next(iter(timestamps)) if len(timestamps) == 1 else None,
            "field_sources": dict.fromkeys(fields, source), "field_provenance": provenance,
            "field_status": {k: v for k, v in ad.field_status.items() if k in fields},
            "media_sources": {url: source for m in media for url in (m.url, m.thumbnail_url) if url},
        }))
    return records


def overlay_display_detail(current: LocalSearchAd, part: SearchAd, policy: SourceStoragePolicy) -> LocalSearchAd:
    """Include ephemeral source facts in this response only."""
    if not policy.allow_display or (part.library_id, part.page_id) != (current.library_id, current.page_id):
        return current
    supplied = transparency_for_storage(part, policy)
    updates = {key: value for key, value in supplied.items() if key not in {
        "field_sources", "field_status", "field_provenance", "data_sources", "media_sources",
        "data_completeness", "enrichment_status", "missing_fields", "observed_at",
    } and value is not None and getattr(current, key, None) in (None, [], {})}
    media = _permitted_temporary_media(part.media, policy)
    if media:
        updates["media"] = list({m.url: m for m in [*media, *current.media]}.values())
    return LocalSearchAd.model_validate({**current.model_dump(), **updates})


def _temporary_gateway_ads(
    *,
    response: SearchResponse,
    platform: str,
    policy: SourceStoragePolicy,
    existing: set[str],
) -> list[LocalSearchAd]:
    now = datetime.now(UTC)
    temporary: list[LocalSearchAd] = []
    for ad in response.data.items:
        identity = ad.library_id
        if identity in existing:
            continue
        existing.add(identity)
        data = ad.model_dump()
        data["media"] = _permitted_temporary_media(ad.media, policy)
        # Clean template placeholders in title/body from gateway responses
        data["title"] = _clean_template_placeholder(data.get("title"), ad.body)
        data["body"] = _clean_template_placeholder(data.get("body"), ad.description)
        data["description"] = _clean_template_placeholder(data.get("description"), None)
        data["cta_text"] = _clean_template_placeholder(data.get("cta_text"), None)
        # Derive proper provider from ad's field_sources or data_sources instead of using "auto"
        provider = _derive_provider_from_ad(ad)
        temporary.append(
            LocalSearchAd.model_validate(
                {
                    **data,
                    "platform": platform,
                    "provider": provider,
                    "status": (
                        "active"
                        if ad.is_active is True
                        else "inactive"
                        if ad.is_active is False
                        else "unknown"
                    ),
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "providers": [provider],
                }
            )
        )
    return temporary


def _derive_provider_from_ad(ad: SearchAd) -> str:
    """Derive a concrete provider name from ad's data sources instead of using 'auto'."""
    # First check field_sources for concrete provider names
    if ad.field_sources:
        providers = set(ad.field_sources.values())
        providers.discard("auto")
        if providers:
            # Prefer toolzerhub over crawl_ads for display consistency
            if "toolzerhub" in providers:
                return "toolzerhub"
            if "crawl_ads" in providers:
                return "crawl_ads"
            if "meta_official" in providers:
                return "meta_official"
            return min(providers)
    # Fall back to data_sources
    if ad.data_sources:
        for source in ad.data_sources:
            if source != "auto":
                return source
    # Fall back to ad.provider (might be "auto")
    return ad.provider if ad.provider != "auto" else "toolzerhub"


def _resolve_data_source(
    *,
    local_before_count: int,
    refreshed_count: int,
    total_raw_items: int,
    total_inserted: int,
    total_updated: int,
) -> DataSource:
    if local_before_count == 0 and (refreshed_count > 0 or total_raw_items > 0):
        return "gateway"
    if local_before_count > 0 and (
        total_inserted > 0 or total_updated > 0 or total_raw_items > 0
    ):
        return "hybrid"
    return "local"
