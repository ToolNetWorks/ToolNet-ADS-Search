"""Synthetic offline fixtures for TASK 06.3 local-first search tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from backend.app.core.config import Settings
from backend.app.services.search.freshness import evaluate_freshness_and_coverage
from backend.app.services.search.local_schemas import (
    LocalAdStatus,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchFilters,
    LocalSearchQuery,
    UpstreamAccessContext,
)


def make_local_search_settings(**overrides: Any) -> Settings:
    """Create isolated offline settings without reading `.env`."""

    config: dict[str, Any] = {
        "_env_file": None,
        "local_search_enabled": True,
        "local_search_default_mode": "local_only",
        "local_search_min_results": 10,
        "local_search_freshness_seconds": 86400,
        "local_search_max_page_size": 100,
        "local_search_max_upstream_pages": 1,
        "collector_enabled": False,
        "collector_live_requests_enabled": False,
        "collector_max_pages_per_job": 1,
        "ads_live_requests_enabled": False,
        "ads_max_requests_per_job": 1,
        "ads_api_base_url": "https://ads-api.test",
        "ads_api_internal_key": "offline-test-key",
        "search_db_query_timeout": 15,
    }
    config.update(overrides)
    return Settings(**config)


def make_local_search_ad(
    library_id: str = "100001",
    *,
    provider: str = "toolzerhub",
    platform: str = "meta",
    page_id: str | None = "200001",
    page_name: str | None = "Shop Thời Trang Nam",
    title: str | None = "Dép nam quai ngang siêu nhẹ",
    body: str | None = "Dép nam đi trong nhà và đi biển bền đẹp",
    description: str | None = "Miễn phí giao hàng toàn quốc",
    status: LocalAdStatus = "active",
    country_code: str | None = "VN",
    language: str | None = "vi",
    category: str | None = "footwear",
    publisher_platforms: list[str] | None = None,
    start_date: date | None = date(2026, 11, 25),
    end_date: date | None = None,
    first_seen_at: datetime | None = None,
    last_seen_at: datetime | None = None,
    source_updated_at: datetime | None = None,
    running_days: int | None = 8,
    observed_scope: str | None = "gateway_miss",
    verified_domains: list[str] | None = None,
) -> LocalSearchAd:
    seen = last_seen_at or datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    first_seen = first_seen_at or seen
    is_active: bool | None = (
        True if status == "active" else (False if status == "inactive" else None)
    )
    return LocalSearchAd(
        provider=provider,
        library_id=library_id,
        page_id=page_id,
        page_name=page_name,
        page_url=f"https://www.facebook.com/{page_id}/" if page_id else None,
        title=title,
        body=body,
        description=description,
        cta_text="Mua ngay",
        landing_url="https://shop.brand.com.vn/dep-nam",
        start_date=start_date.isoformat() if start_date else None,
        end_date=end_date.isoformat() if end_date else None,
        is_active=is_active,
        publisher_platforms=["facebook", "instagram"] if publisher_platforms is None else publisher_platforms,
        media=[],
        impressions=None,
        relevance=None,
        platform=platform,
        status=status,
        country_code=country_code,
        language=language,
        category=category,
        verified_domains=[] if verified_domains is None else verified_domains,
        first_seen_at=first_seen,
        last_seen_at=seen,
        source_updated_at=source_updated_at,
        running_days=running_days,
        running_days_basis="start_to_end" if end_date else (
            "start_to_utc_today" if running_days is not None else None
        ),
        running_days_cutoff=end_date or (seen.date() if running_days is not None else None),
        providers=[provider],
        observed_scope=observed_scope,
        creative_media_types=["image"],
    )


def make_local_query(
    keyword: str | None = "Dép nam",
    *,
    mode: str = "keyword",
    exact_match: bool = False,
    page_size: int = 20,
    **filter_overrides: Any,
) -> LocalSearchQuery:
    return LocalSearchQuery(
        keyword=keyword,
        mode=mode,  # type: ignore[arg-type]
        exact_match=exact_match,
        page_size=page_size,
        filters=LocalSearchFilters(**filter_overrides),
    )


def make_granted_upstream_access(
    *,
    remaining_customer_budget: int = 5,
    max_upstream_pages: int = 1,
) -> UpstreamAccessContext:
    return UpstreamAccessContext(
        authorized=True,
        remaining_customer_budget=remaining_customer_budget,
        provider_quota_available=True,
        max_upstream_pages=max_upstream_pages,
        actor_scope="offline-test-user",
    )


def make_local_first_response(
    items: list[LocalSearchAd],
    *,
    query: LocalSearchQuery,
    evaluated_at: datetime,
    has_more: bool = False,
    min_results: int = 10,
    freshness_seconds: int = 86400,
) -> LocalFirstSearchResponse:
    freshness, coverage = evaluate_freshness_and_coverage(
        items=items,
        has_more=has_more,
        query=query,
        min_results=min_results,
        freshness_seconds=freshness_seconds,
        evaluated_at=evaluated_at,
    )
    return LocalFirstSearchResponse(
        items=items,
        returned_count=len(items),
        has_more=has_more,
        next_cursor="local.v1.cursor" if has_more else None,
        search_mode="auto",
        data_source="local",
        freshness_status=freshness.status,
        coverage_status=coverage.status,
        last_observed_at=freshness.last_observed_at,
        upstream_attempted=False,
        upstream_status="not_attempted",
        partial_result=False,
        query_fingerprint="a" * 64,
        oldest_observed_at=freshness.oldest_observed_at,
        latest_source_updated_at=freshness.latest_source_updated_at,
        freshness=freshness,
        coverage=coverage,
    )
