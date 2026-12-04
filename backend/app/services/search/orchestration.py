"""Local-first search orchestration coordinating LocalSearch, Gateway, and Collector."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ToolNetError
from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector.exceptions import (
    InvalidAdvertisementError,
    SourceStorageDeniedError,
)
from backend.app.services.collector.policy import SourceStoragePolicy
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
from backend.app.services.search.relevance import matches_product, product_match_tier
from backend.app.services.search.schemas import PageAdsQuery, SearchAd, SearchResponse
from backend.app.services.search.service import SearchService
from backend.app.services.search.strategy import LocalFirstStrategy
from backend.app.utils.text_normalization import (
    product_noun_queries,
    product_query_variants,
)
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)


class LocalFirstSearchOrchestrator:
    """Execute local search first and supplement via Gateway + Mode A when permitted."""

    def __init__(
        self,
        *,
        local_service: LocalSearchService,
        search_service: SearchService | None = None,
        collector_service: CollectorService | None = None,
        settings: Settings | None = None,
        strategy: LocalFirstStrategy | None = None,
    ) -> None:
        self.local_service = local_service
        self.search_service = search_service
        self.collector_service = collector_service
        self.settings = settings or local_service.settings or get_settings()
        self.strategy = strategy or LocalFirstStrategy()

    async def search(
        self, request: LocalFirstSearchRequest, *, local_result: LocalFirstSearchResponse | None = None,
        gateway_query: SearchQuery | None = None,
    ) -> LocalFirstSearchResponse:
        """Run local-first search flow without holding DB locks across Gateway HTTP."""

        mode = request.execution_mode or self.settings.local_search_default_mode
        if local_result is None:
            local_result = await self.local_service.search(request.query, execution_mode=mode)

        decision = self.strategy.evaluate(
            request=request,
            local_response=local_result,
            settings=self.settings,
            has_search_service=self.search_service is not None,
            has_collector_service=self.collector_service is not None,
        )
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

        assert self.search_service is not None
        assert self.collector_service is not None

        submitted = self._build_gateway_query(request.query, self.search_service)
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
        temporary.append(
            LocalSearchAd.model_validate(
                {
                    **data,
                    "platform": platform,
                    "status": (
                        "active"
                        if ad.is_active is True
                        else "inactive"
                        if ad.is_active is False
                        else "unknown"
                    ),
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "providers": [ad.provider],
                }
            )
        )
    return temporary


def _permitted_temporary_media(
    media: list[AdMedia], policy: SourceStoragePolicy
) -> list[AdMedia]:
    if not policy.allow_creative_urls:
        return []
    permitted: list[AdMedia] = []
    for creative in media:
        url = _permitted_media_url(creative.url, policy)
        if url is None:
            continue
        thumbnail_url = _permitted_media_url(creative.thumbnail_url, policy)
        permitted.append(
            creative.model_copy(
                update={"url": url, "thumbnail_url": thumbnail_url}
            )
        )
    return permitted


def _permitted_media_url(value: str | None, policy: SourceStoragePolicy) -> str | None:
    if value is None:
        return None
    if is_approved_cdn_media_url(value):
        if not policy.allow_cdn_media_urls:
            return None
        try:
            return cdn_media_url_for_storage(value)
        except ValueError:
            return None
    return public_url_for_storage(value)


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
