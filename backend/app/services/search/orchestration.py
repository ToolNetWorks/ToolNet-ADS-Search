"""Local-first search orchestration coordinating LocalSearch, Gateway, and Collector."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ToolNetError
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector.exceptions import InvalidAdvertisementError
from backend.app.services.collector.schemas import IngestSearchRequest
from backend.app.services.collector.service import CollectorService
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    DataSource,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
)
from backend.app.services.search.relevance import matches_product
from backend.app.services.search.schemas import SearchResponse
from backend.app.services.search.service import SearchService
from backend.app.services.search.strategy import LocalFirstStrategy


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
        self, request: LocalFirstSearchRequest
    ) -> LocalFirstSearchResponse:
        """Run local-first search flow without holding DB locks across Gateway HTTP."""

        mode = request.execution_mode or self.settings.local_search_default_mode
        local_result = await self.local_service.search(
            request.query, execution_mode=mode
        )

        decision = self.strategy.evaluate(
            request=request,
            local_response=local_result,
            settings=self.settings,
            policy_registry=self.local_service.policy_registry,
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

        # Display-only permission never grants durable storage.
        source = responses[0].data.provider
        policy = self.local_service.policy_registry.get(source)
        country = request.query.filters.country or self.settings.default_country
        if policy.allowed_countries is not None and country != "ALL" and country not in policy.allowed_countries:
            return local_result.model_copy(update={"upstream_attempted": True, "upstream_status": "partial_source_restricted", "partial_result": True, "gateway_requests_made": gateway_requests_made, "gateway_cache_state": responses[0].cache})
        if policy.storage_right != "storable" and not policy.allow_display:
            return local_result.model_copy(update={"upstream_attempted": True, "upstream_status": "partial_source_restricted", "partial_result": True, "gateway_requests_made": gateway_requests_made, "gateway_cache_state": responses[0].cache})
        if policy.storage_right != "storable":
            now = datetime.now(UTC)
            existing = {ad.library_id for ad in local_result.items}
            temporary = []
            for response in responses:
                for ad in response.data.items:
                    if ad.library_id in existing:
                        continue
                    existing.add(ad.library_id)
                    data = ad.model_dump()
                    if not policy.allow_creative_urls:
                        data["media"] = []
                    temporary.append(LocalSearchAd.model_validate({
                        **data, "platform": request.query.filters.platform or "meta",
                        "status": "active" if ad.is_active is True else "inactive" if ad.is_active is False else "unknown",
                        "first_seen_at": now, "last_seen_at": now,
                        "providers": [source],
                    }))
            items = [*local_result.items, *temporary]
            return local_result.model_copy(update={"items": items, "returned_count": len(items), "has_more": False, "next_cursor": None, "data_source": "hybrid" if local_result.items else "gateway", "upstream_attempted": True, "upstream_status": "succeeded_temporary", "gateway_requests_made": gateway_requests_made, "gateway_cache_state": responses[0].cache})

        # Ingest upstream results using Collector Mode A (zero extra Gateway calls).
        platform = request.query.filters.platform or "meta"
        total_inserted = 0
        total_updated = 0
        for page_index, resp in enumerate(responses):
            if not resp.data.items:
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

        refreshed = await self.local_service.search(
            request.query, execution_mode=mode
        )
        data_source = _resolve_data_source(
            local_before_count=local_result.returned_count,
            refreshed_count=refreshed.returned_count,
            total_raw_items=sum(len(resp.data.items) for resp in responses),
            total_inserted=total_inserted,
            total_updated=total_updated,
        )
        scope_note = (
            f"Collected {gateway_requests_made} upstream page(s) "
            f"({total_raw_items} raw item(s)) via {gateway_query.provider}; "
            "applied local filters and source policy."
        )
        return refreshed.model_copy(
            update={
                "data_source": data_source,
                "upstream_attempted": True,
                "upstream_status": "succeeded",
                "partial_result": False,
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
