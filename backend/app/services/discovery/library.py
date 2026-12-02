"""Default local-only ADS Library browsing service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from backend.app.services.discovery.schemas import (
    LibraryQuery,
    LibraryResponse,
    LibraryTab,
)
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSortField,
)

NEW_ADS_WINDOW_DAYS = 5


def _utc_now() -> datetime:
    return datetime.now(UTC)


def resolve_discovery_tab_filters(
    *,
    tab: LibraryTab,
    filters: LocalSearchFilters,
    as_of_date: date,
) -> tuple[LocalSearchFilters, date | None, int | None]:
    """Apply canonical tab window/status semantics shared by Library & Discovery Feed."""
    cutoff_5d: date | None = None
    window_days: int | None = None
    resolved = filters
    if tab == "new_5d":
        window_days = NEW_ADS_WINDOW_DAYS
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        resolved = _apply_new_5d_window(filters, cutoff_5d=cutoff_5d, as_of_date=as_of_date)
    elif tab == "active":
        resolved = filters.model_copy(
            update={"active_status": "active", "statuses": None}
        )
    elif tab == "stopped":
        stopped_statuses = (
            list(filters.statuses)
            if filters.statuses is not None
            else (
                [filters.active_status]
                if filters.active_status in {"inactive", "paused"}
                else ["inactive", "paused"]
            )
        )
        resolved = filters.model_copy(
            update={"active_status": "all", "statuses": stopped_statuses}
        )
    return resolved, cutoff_5d, window_days


class AdsLibraryService:
    """Serve stored local ads across library tabs with zero Gateway, AI, or credit use."""

    def __init__(
        self,
        *,
        local_search_service: LocalSearchService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.local_search_service = local_search_service
        self._clock = clock or _utc_now

    async def browse(self, query: LibraryQuery | None = None) -> LibraryResponse:
        """Browse authorized local ads for the requested library tab."""

        request = query or LibraryQuery()
        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        filters, cutoff_5d, window_days = resolve_discovery_tab_filters(
            tab=request.tab,
            filters=request.filters,
            as_of_date=as_of_date,
        )

        sort_by = _resolve_tab_sort(request)
        local_query = LocalSearchQuery(
            keyword=request.keyword,
            mode=request.mode,
            exact_match=request.exact_match,
            provider=request.provider,
            filters=filters,
            sort_by=sort_by,
            sort_direction=request.sort_direction,
            page_size=request.page_size,
            cursor=request.cursor,
            discovery_tab=request.tab,
        )
        local_response = await self.local_search_service.search(
            local_query, execution_mode="local_only"
        )
        return LibraryResponse(
            tab=request.tab,
            items=local_response.items,
            returned_count=local_response.returned_count,
            has_more=local_response.has_more,
            next_cursor=local_response.next_cursor,
            freshness_status=local_response.freshness_status,
            coverage_status=local_response.coverage_status,
            last_observed_at=local_response.last_observed_at,
            oldest_observed_at=local_response.oldest_observed_at,
            latest_source_updated_at=local_response.latest_source_updated_at,
            freshness=local_response.freshness,
            coverage=local_response.coverage,
            query_fingerprint=local_response.query_fingerprint,
            new_ads_window_days=window_days,
            new_ads_cutoff_date=cutoff_5d,
            as_of_date_utc=as_of_date,
            growth_window_days=7 if request.tab in {"ready_to_scale", "weekly_breakout"} else None,
            reason_codes=("empty_or_insufficient_authorized_evidence",) if not local_response.items else (),
        )


def _apply_new_5d_window(
    filters: LocalSearchFilters, *, cutoff_5d: date, as_of_date: date
) -> LocalSearchFilters:
    effective_from = (
        max(filters.start_date_from, cutoff_5d)
        if filters.start_date_from is not None
        else cutoff_5d
    )
    effective_to = (
        min(filters.start_date_to, as_of_date)
        if filters.start_date_to is not None
        else as_of_date
    )
    return filters.model_copy(
        update={
            "start_date_from": effective_from,
            "start_date_to": effective_to,
        }
    )


def _resolve_tab_sort(request: LibraryQuery) -> LocalSortField:
    if request.sort_by is not None:
        return request.sort_by
    if request.keyword is not None:
        return "relevance"
    if request.tab == "new_5d":
        return "start_date"
    if request.tab == "ready_to_scale":
        return "scaling_score"
    if request.tab == "weekly_breakout":
        return "burst_index"
    return "last_seen_at"
