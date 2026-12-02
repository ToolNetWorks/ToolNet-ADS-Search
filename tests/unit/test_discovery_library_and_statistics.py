from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from backend.app.core.exceptions import DatabaseError
from backend.app.repositories.discovery import (
    DiscoveryRepository,
    LibraryStatisticsSnapshot,
    ProviderStatisticsRow,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery import (
    NEW_ADS_WINDOW_DAYS,
    AdsLibraryService,
    AdsLibraryStatisticsService,
    LibraryQuery,
    StatisticsRequest,
)
from backend.app.services.search.local_schemas import LocalSearchQuery
from tests.fixtures.collector import make_policy_registry, make_storable_policy
from tests.fixtures.local_search import (
    make_local_first_response,
    make_local_search_ad,
    make_local_search_settings,
)


def _dummy_session_factory():
    @asynccontextmanager
    async def factory():
        yield MagicMock()

    return factory


class _StubLocalSearchService:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple[LocalSearchQuery, str]] = []

    async def search(self, query: LocalSearchQuery, *, execution_mode=None, **_kwargs):
        self.calls.append((query, execution_mode))
        return self.responses[len(self.calls) - 1]


@pytest.mark.asyncio
async def test_library_browse_uses_local_only_without_keyword_or_demo_fallback():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    empty_query = LocalSearchQuery(keyword=None, page_size=20)
    empty_response = make_local_first_response(
        [], query=empty_query, evaluated_at=now
    )
    stub_local = _StubLocalSearchService([empty_response])
    library = AdsLibraryService(local_search_service=stub_local, clock=lambda: now)  # type: ignore[arg-type]

    result = await library.browse()

    assert result.tab == "all"
    assert result.items == []
    assert result.returned_count == 0
    assert result.has_more is False
    assert result.next_cursor is None
    assert result.data_source == "local"
    assert result.upstream_attempted is False
    assert result.upstream_status == "not_attempted"
    assert stub_local.calls[0][1] == "local_only"
    assert stub_local.calls[0][0].keyword is None


@pytest.mark.asyncio
async def test_library_tabs_apply_exact_5d_active_and_stopped_semantics():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    sample = make_local_search_ad("ad-1", start_date=date(2026, 11, 30))
    responses = [
        make_local_first_response(
            [sample],
            query=LocalSearchQuery(keyword=None, page_size=10),
            evaluated_at=now,
        )
        for _ in range(3)
    ]
    stub_local = _StubLocalSearchService(responses)
    library = AdsLibraryService(local_search_service=stub_local, clock=lambda: now)  # type: ignore[arg-type]

    new_res = await library.browse(LibraryQuery(tab="new_5d", page_size=10))
    active_res = await library.browse(LibraryQuery(tab="active", page_size=10))
    stopped_res = await library.browse(LibraryQuery(tab="stopped", page_size=10))

    new_query = stub_local.calls[0][0]
    expected_cutoff = now.date() - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
    assert new_query.filters.start_date_from == expected_cutoff
    assert new_query.filters.start_date_to == now.date()
    assert new_query.sort_by == "start_date"
    assert new_res.new_ads_window_days == 5
    assert new_res.new_ads_cutoff_date == expected_cutoff

    active_query = stub_local.calls[1][0]
    assert active_query.filters.active_status == "active"
    assert active_query.filters.statuses is None
    assert active_res.tab == "active"

    stopped_query = stub_local.calls[2][0]
    assert stopped_query.filters.active_status == "all"
    assert stopped_query.filters.statuses == ["inactive", "paused"]
    assert stopped_res.tab == "stopped"


def test_library_accepts_scored_discovery_tabs_and_rejects_conflicting_status_filters():
    assert LibraryQuery(tab="ready_to_scale").tab == "ready_to_scale"
    assert LibraryQuery(tab="weekly_breakout").tab == "weekly_breakout"

    with pytest.raises(ValidationError):
        LibraryQuery.model_validate(
            {"tab": "active", "filters": {"active_status": "inactive"}}
        )

    with pytest.raises(ValidationError):
        LibraryQuery.model_validate(
            {"tab": "stopped", "filters": {"statuses": ["unknown"]}}
        )


@pytest.mark.asyncio
async def test_scored_tabs_share_local_query_and_publish_growth_window():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = LocalSearchQuery(keyword=None, page_size=10)
    responses = [make_local_first_response([], query=query, evaluated_at=now) for _ in range(2)]
    stub_local = _StubLocalSearchService(responses)
    library = AdsLibraryService(local_search_service=stub_local, clock=lambda: now)  # type: ignore[arg-type]

    ready = await library.browse(LibraryQuery(tab="ready_to_scale", page_size=10))
    breakout = await library.browse(LibraryQuery(tab="weekly_breakout", page_size=10))

    assert stub_local.calls[0][0].discovery_tab == "ready_to_scale"
    assert stub_local.calls[0][0].sort_by == "scaling_score"
    assert stub_local.calls[1][0].discovery_tab == "weekly_breakout"
    assert stub_local.calls[1][0].sort_by == "burst_index"
    assert ready.growth_window_days == breakout.growth_window_days == 7
    assert ready.upstream_attempted is breakout.upstream_attempted is False


@pytest.mark.asyncio
async def test_statistics_fails_closed_when_policy_registry_empty():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    called = False

    @asynccontextmanager
    async def fail_if_db_opened():
        nonlocal called
        called = True
        yield MagicMock()

    stats_service = AdsLibraryStatisticsService(
        settings=make_local_search_settings(),
        policy_registry=SourcePolicyRegistry({}),
        session_factory=fail_if_db_opened,
        clock=lambda: now,
    )
    stats = await stats_service.get_statistics()

    assert called is False
    assert stats.permitted_providers == []
    assert stats.total_valid_ads == 0
    assert stats.total_fanpages == 0
    assert stats.total_creatives == 0


@pytest.mark.asyncio
async def test_statistics_maps_snapshot_without_deferred_analytics_fields(monkeypatch):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    snapshot = LibraryStatisticsSnapshot(
        total_valid_ads=12,
        active_ads=7,
        stopped_ads=3,
        unknown_status_ads=2,
        new_ads_5d=4,
        total_fanpages=5,
        total_creatives=15,
        last_observed_at=now,
        by_provider=(
            ProviderStatisticsRow(
                provider="toolzerhub",
                ad_count=12,
                active_count=7,
                stopped_count=3,
                unknown_count=2,
                last_observed_at=now,
            ),
        ),
    )

    async def fake_get_statistics(self, **_kwargs):
        return snapshot

    monkeypatch.setattr(DiscoveryRepository, "get_statistics", fake_get_statistics)

    stats_service = AdsLibraryStatisticsService(
        settings=make_local_search_settings(),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=_dummy_session_factory(),
        clock=lambda: now,
    )
    stats = await stats_service.get_statistics(
        StatisticsRequest(country="vn", platform="META")
    )

    dumped = stats.model_dump()
    assert stats.scope_country == "VN"
    assert stats.scope_platform == "meta"
    assert stats.total_valid_ads == 12
    assert stats.active_ads == 7
    assert stats.stopped_ads == 3
    assert stats.unknown_status_ads == 2
    assert stats.new_ads_5d == 4
    assert stats.new_ads_cutoff_date == date(2026, 11, 28)
    assert stats.by_provider[0].provider == "toolzerhub"
    assert "estimated_spend" not in dumped
    assert "scaling_score" not in dumped
    assert "estimated_reach" not in dumped


@pytest.mark.asyncio
async def test_statistics_wraps_timeout_as_database_error(monkeypatch):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    async def slow_get_statistics(self, **_kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(DiscoveryRepository, "get_statistics", slow_get_statistics)

    stats_service = AdsLibraryStatisticsService(
        settings=make_local_search_settings(),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=_dummy_session_factory(),
        clock=lambda: now,
    )
    with pytest.raises(DatabaseError):
        await stats_service.get_statistics()
