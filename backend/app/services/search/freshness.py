"""Freshness and observed-scope coverage evaluation for local search results."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    CoverageStatus,
    FreshnessAssessment,
    FreshnessStatus,
    LocalSearchAd,
    LocalSearchQuery,
)


def evaluate_freshness_and_coverage(
    *,
    items: Sequence[LocalSearchAd],
    has_more: bool,
    query: LocalSearchQuery,
    min_results: int,
    freshness_seconds: int,
    evaluated_at: datetime,
) -> tuple[FreshnessAssessment, CoverageAssessment]:
    """Evaluate observed freshness and local database coverage without fabrications.

    Never uses database read time as an ad update time, never promotes a single
    fresh ad to claim whole-result freshness, and never claims full Meta Ads
    Library coverage.
    """

    freshness = _evaluate_freshness(
        items=items,
        freshness_seconds=freshness_seconds,
        evaluated_at=evaluated_at,
    )
    coverage = _evaluate_coverage(
        returned_count=len(items),
        has_more=has_more,
        query=query,
        min_results=min_results,
    )
    return freshness, coverage


def _evaluate_freshness(
    *,
    items: Sequence[LocalSearchAd],
    freshness_seconds: int,
    evaluated_at: datetime,
) -> FreshnessAssessment:
    if not items:
        return FreshnessAssessment(
            status="empty",
            last_observed_at=None,
            oldest_observed_at=None,
            latest_source_updated_at=None,
            fresh_item_count=0,
            stale_item_count=0,
            freshness_threshold_seconds=freshness_seconds,
            provenance_scopes=[],
            providers=[],
            note="No authorized local advertisements matched the query.",
        )

    last_observed_at = max(item.last_seen_at for item in items)
    oldest_observed_at = min(item.last_seen_at for item in items)
    source_updates = [
        item.source_updated_at for item in items if item.source_updated_at is not None
    ]
    latest_source_updated_at = max(source_updates) if source_updates else None

    fresh_count = 0
    stale_count = 0
    scopes: set[str] = set()
    providers: set[str] = set()
    for item in items:
        age_seconds = (evaluated_at - item.last_seen_at).total_seconds()
        if age_seconds <= freshness_seconds:
            fresh_count += 1
        else:
            stale_count += 1
        if item.observed_scope:
            scopes.add(item.observed_scope)
        providers.update(item.providers)

    status: FreshnessStatus
    if fresh_count == len(items):
        status = "fresh"
        note = (
            f"All {len(items)} returned advertisement(s) were observed within "
            f"{freshness_seconds}s."
        )
    elif fresh_count > 0:
        status = "partial_stale"
        note = (
            f"{fresh_count} of {len(items)} advertisement(s) are within "
            f"{freshness_seconds}s; {stale_count} are older than the threshold."
        )
    else:
        status = "stale"
        note = (
            f"All {len(items)} returned advertisement(s) were last observed more than "
            f"{freshness_seconds}s ago."
        )

    return FreshnessAssessment(
        status=status,
        last_observed_at=last_observed_at,
        oldest_observed_at=oldest_observed_at,
        latest_source_updated_at=latest_source_updated_at,
        fresh_item_count=fresh_count,
        stale_item_count=stale_count,
        freshness_threshold_seconds=freshness_seconds,
        provenance_scopes=sorted(scopes),
        providers=sorted(providers),
        note=note,
    )


def _evaluate_coverage(
    *,
    returned_count: int,
    has_more: bool,
    query: LocalSearchQuery,
    min_results: int,
) -> CoverageAssessment:
    is_identifier_lookup = _is_identifier_query(query)
    active_filter_count = _count_active_filters(query)
    is_narrow_scope = (
        is_identifier_lookup
        or query.filters.page_id is not None
        or query.filters.verified_domain is not None
        or active_filter_count >= 3
    )

    if is_identifier_lookup:
        effective_min = 1
    elif is_narrow_scope:
        effective_min = min(min_results, 3)
    else:
        effective_min = min_results

    scope_parts: list[str] = []
    if query.keyword:
        scope_parts.append(f"mode={query.mode}")
    else:
        scope_parts.append("browse=library")
    if query.filters.country and query.filters.country != "ALL":
        scope_parts.append(f"country={query.filters.country}")
    if query.filters.active_status != "all":
        scope_parts.append(f"status={query.filters.active_status}")
    elif query.filters.statuses:
        scope_parts.append(f"statuses={','.join(query.filters.statuses)}")
    if query.filters.media_type != "all":
        scope_parts.append(f"media={query.filters.media_type}")
    if query.filters.verified_domain:
        scope_parts.append(f"domain={query.filters.verified_domain}")
    if query.filters.page_id:
        scope_parts.append(f"page_id={query.filters.page_id}")
    scope_description = ", ".join(scope_parts)

    status: CoverageStatus
    if returned_count == 0:
        status = "empty"
    elif has_more or returned_count >= effective_min:
        status = "partial_observed"
    else:
        status = "insufficient"

    return CoverageAssessment(
        status=status,
        returned_count=returned_count,
        has_more=has_more,
        min_results_threshold=min_results,
        effective_min_results=effective_min,
        is_narrow_scope=is_narrow_scope,
        scope_description=scope_description,
    )


def _is_identifier_query(query: LocalSearchQuery) -> bool:
    if not query.keyword:
        return False
    stripped = query.keyword.strip()
    return " " not in stripped and stripped.isdigit() and len(stripped) >= 4


def _count_active_filters(query: LocalSearchQuery) -> int:
    f = query.filters
    flags = (
        f.country is not None and f.country != "ALL",
        f.language is not None,
        f.platform is not None,
        bool(f.publisher_platforms),
        f.media_type != "all",
        f.active_status != "all" or f.statuses is not None,
        f.page_id is not None,
        f.fanpage_name is not None,
        f.verified_domain is not None,
        f.category is not None,
        f.start_date_from is not None or f.start_date_to is not None,
        f.end_date_from is not None or f.end_date_to is not None,
        f.min_running_days is not None or f.max_running_days is not None,
    )
    return sum(1 for flag in flags if flag)
