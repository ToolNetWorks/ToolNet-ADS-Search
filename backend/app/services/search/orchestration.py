"""Local-first search orchestration coordinating LocalSearch, Gateway, and Collector."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ToolNetError
from backend.app.schemas.ads import AdMedia
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector.exceptions import (
    InvalidAdvertisementError,
    SourceStorageDeniedError,
)
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.services.collector.schemas import IngestSearchRequest
from backend.app.services.collector.service import CollectorService
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    DataSource,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    SearchExecutionMode,
)
from backend.app.services.search.relevance import matches_product
from backend.app.services.search.schemas import SearchAd, SearchResponse
from backend.app.services.search.service import SearchService
from backend.app.services.search.strategy import LocalFirstStrategy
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

        gateway_query = self._build_gateway_query(request.query, self.search_service)
        self.search_service.filters.validate(gateway_query, "search")

        # HTTP phase executes strictly outside any database transaction.
        responses: list[SearchResponse] = []
        gateway_requests_made = 0
        try:
            first_page = await self.search_service.search(gateway_query)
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
    ) -> LocalFirstSearchResponse | None:
        if self.search_service is None or self.collector_service is None:
            return None
        query = self._build_gateway_query(request.query, self.search_service)
        try:
            page = await self.search_service.cached_search(query)
        except ToolNetError as exc:
            return local.model_copy(update={"upstream_status": f"failed_{exc.code.lower()}", "partial_result": True})
        if page is None:
            return None
        return await self._merge_pages(request, local, "auto", query, [page], 1)

    async def _merge_pages(
        self, request: LocalFirstSearchRequest, local_result: LocalFirstSearchResponse,
        mode: SearchExecutionMode, gateway_query: SearchQuery, responses: list[SearchResponse],
        gateway_requests_made: int,
    ) -> LocalFirstSearchResponse:
        assert self.collector_service is not None
        total_raw_items = sum(len(resp.data.items) for resp in responses)
        # Do not persist unrelated provider results into the shared search library.
        for index, response in enumerate(responses):
            relevant = [
                ad for ad in response.data.items
                if matches_product(ad, request.query.keyword or "")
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
            if has_persistable_response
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
        data_source = _resolve_data_source(
            local_before_count=local_result.returned_count,
            refreshed_count=len(result_items),
            total_raw_items=sum(len(resp.data.items) for resp in responses),
            total_inserted=total_inserted,
            total_updated=total_updated,
        )
        scope_note = (
            f"Collected {gateway_requests_made} upstream page(s) "
            f"({total_raw_items} raw item(s)) via {gateway_query.provider}; "
            "display is authorized by Gateway; storage and media limits remain source-specific."
        )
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
                "gateway_cache_state": responses[0].cache if responses else None,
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


def _storage_pages(response: SearchResponse, permitted: frozenset[str]) -> list[SearchResponse]:
    """Partition unified data by attested source before Collector applies its grants."""
    if response.data.provider != "auto" or not permitted:
        return []
    groups: dict[str, list[SearchAd]] = {}
    for ad in response.data.items:
        source = ad.field_sources.get("library_id")
        if source is None or source not in permitted:
            continue
        fields = {field for field, owner in ad.field_sources.items() if owner == source}
        payload = ad.model_dump(include=fields & SearchAd.model_fields.keys())
        extra = ad.model_extra or {}
        owners = extra.get("media_sources", {})
        provenance = extra.get("field_provenance", {})
        if not isinstance(owners, dict) or not isinstance(provenance, dict):
            continue
        payload["media"] = [m for m in ad.media if owners.get(m.url) == source]
        identity = provenance.get("library_id", {})
        observed = identity.get("observed_at") if isinstance(identity, dict) else None
        groups.setdefault(source, []).append(SearchAd.model_validate({
            **payload, "provider": source, "observed_at": observed,
            "field_sources": {field: source for field in fields},
        }))
    return [response.model_copy(update={"provider": source, "data": response.data.model_copy(
        update={"provider": source, "items": items, "count": len(items)},
    )}) for source, items in sorted(groups.items())]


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
