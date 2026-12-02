from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.core.exceptions import (
    InsufficientCreditsError,
    LiveRequestsDisabledError,
    PermissionDeniedError,
    RateLimitError,
)
from backend.app.services.collector.exceptions import (
    CollectorDisabledError,
    CollectorInputError,
    SourceStorageDeniedError,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search import (
    LocalFirstSearchRequest,
    LocalFirstStrategy,
    LocalSearchQuery,
    UpstreamAccessContext,
    evaluate_freshness_and_coverage,
)
from tests.fixtures.collector import (
    make_denied_policy,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.local_search import (
    make_granted_upstream_access,
    make_local_first_response,
    make_local_query,
    make_local_search_ad,
    make_local_search_settings,
)


def test_freshness_never_uses_read_time_or_promotes_one_fresh_ad():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")

    empty_freshness, empty_cov = evaluate_freshness_and_coverage(
        items=[],
        has_more=False,
        query=query,
        min_results=10,
        freshness_seconds=86400,
        evaluated_at=now,
    )
    assert empty_freshness.status == "empty"
    assert empty_freshness.last_observed_at is None
    assert empty_cov.status == "empty"

    # 1 fresh item + 4 stale items must NOT be marked 'fresh'!
    fresh_ts = now - timedelta(hours=1)
    stale_ts = now - timedelta(days=5)
    mixed_items = [
        make_local_search_ad("1", last_seen_at=fresh_ts, source_updated_at=fresh_ts),
        *[
            make_local_search_ad(str(i), last_seen_at=stale_ts)
            for i in range(2, 6)
        ],
    ]
    mixed_freshness, mixed_cov = evaluate_freshness_and_coverage(
        items=mixed_items,
        has_more=False,
        query=query,
        min_results=10,
        freshness_seconds=86400,
        evaluated_at=now,
    )
    assert mixed_freshness.status == "partial_stale"
    assert mixed_freshness.fresh_item_count == 1
    assert mixed_freshness.stale_item_count == 4
    assert mixed_freshness.last_observed_at == fresh_ts
    assert mixed_freshness.oldest_observed_at == stale_ts
    assert mixed_freshness.last_observed_at != now
    assert mixed_cov.status == "insufficient"
    assert "does not cover the full Meta Ads Library" in mixed_cov.disclaimer


def test_coverage_accounts_for_narrow_identifier_lookup_without_claiming_full_meta():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    id_query = make_local_query("100001")
    fresh_ad = make_local_search_ad("100001", last_seen_at=now - timedelta(minutes=10))
    freshness, coverage = evaluate_freshness_and_coverage(
        items=[fresh_ad],
        has_more=False,
        query=id_query,
        min_results=10,
        freshness_seconds=86400,
        evaluated_at=now,
    )
    assert freshness.status == "fresh"
    assert coverage.is_narrow_scope is True
    assert coverage.effective_min_results == 1
    assert coverage.status == "partial_observed"


def test_strategy_auto_blocks_when_sufficient_browse_cursor_or_unpermitted():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    strategy = LocalFirstStrategy()
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    live_settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
        local_search_min_results=2,
    )
    query = make_local_query("Dép nam")

    sufficient_resp = make_local_first_response(
        [
            make_local_search_ad("1", last_seen_at=now - timedelta(minutes=5)),
            make_local_search_ad("2", last_seen_at=now - timedelta(minutes=5)),
        ],
        query=query,
        evaluated_at=now,
        min_results=2,
    )
    decision_sufficient = strategy.evaluate(
        request=LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        ),
        local_response=sufficient_resp,
        settings=live_settings,
        policy_registry=policy,
        has_search_service=True,
        has_collector_service=True,
    )
    assert decision_sufficient.should_call_upstream is False
    assert decision_sufficient.block_reason == "skipped_local_sufficient"

    # Browse mode (keyword=None) never triggers upstream in AUTO.
    browse_query = make_local_query(None)
    empty_browse = make_local_first_response([], query=browse_query, evaluated_at=now)
    decision_browse = strategy.evaluate(
        request=LocalFirstSearchRequest(
            query=browse_query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        ),
        local_response=empty_browse,
        settings=live_settings,
        policy_registry=policy,
        has_search_service=True,
        has_collector_service=True,
    )
    assert decision_browse.should_call_upstream is False
    assert decision_browse.block_reason == "skipped_browse_mode"

    # Cursor continuation never auto-triggers upstream.
    paged_query = LocalSearchQuery(keyword="Dép nam", cursor="local.v1.abc")
    stale_resp = make_local_first_response(
        [make_local_search_ad("1", last_seen_at=now - timedelta(days=5))],
        query=paged_query,
        evaluated_at=now,
    )
    decision_cursor = strategy.evaluate(
        request=LocalFirstSearchRequest(
            query=paged_query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        ),
        local_response=stale_resp,
        settings=live_settings,
        policy_registry=policy,
        has_search_service=True,
        has_collector_service=True,
    )
    assert decision_cursor.should_call_upstream is False
    assert decision_cursor.block_reason == "skipped_cursor_pagination"


@pytest.mark.parametrize(
    ("settings_overrides", "access", "policy_override", "expected_reason", "refresh_exc"),
    [
        (
            {"ads_live_requests_enabled": False, "collector_enabled": True},
            make_granted_upstream_access(),
            None,
            "skipped_live_requests_disabled",
            LiveRequestsDisabledError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": True},
            UpstreamAccessContext(
                authorized=False,
                remaining_customer_budget=5,
                provider_quota_available=True,
            ),
            None,
            "skipped_unauthorized",
            PermissionDeniedError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": True},
            UpstreamAccessContext(
                authorized=True,
                remaining_customer_budget=0,
                provider_quota_available=True,
            ),
            None,
            "skipped_budget_exhausted",
            InsufficientCreditsError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": True},
            UpstreamAccessContext(
                authorized=True,
                remaining_customer_budget=5,
                provider_quota_available=False,
            ),
            None,
            "skipped_provider_quota_exhausted",
            RateLimitError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": False},
            make_granted_upstream_access(),
            None,
            "skipped_collector_disabled",
            CollectorDisabledError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": True},
            make_granted_upstream_access(),
            make_policy_registry(make_denied_policy("toolzerhub")),
            "skipped_source_policy_denied",
            SourceStorageDeniedError,
        ),
        (
            {"ads_live_requests_enabled": True, "collector_enabled": True},
            make_granted_upstream_access(max_upstream_pages=2),
            None,
            "skipped_upstream_pages_exceeded",
            CollectorInputError,
        ),
    ],
)
def test_strategy_fail_closed_gates_in_auto_and_refresh(
    settings_overrides: dict,
    access: UpstreamAccessContext,
    policy_override: SourcePolicyRegistry | None,
    expected_reason: str,
    refresh_exc: type[Exception],
):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    stale_resp = make_local_first_response(
        [make_local_search_ad("1", last_seen_at=now - timedelta(days=5))],
        query=query,
        evaluated_at=now,
    )
    settings = make_local_search_settings(**settings_overrides)
    policy = policy_override or make_policy_registry(make_storable_policy("toolzerhub"))
    strategy = LocalFirstStrategy()

    auto_decision = strategy.evaluate(
        request=LocalFirstSearchRequest(
            query=query, execution_mode="auto", upstream_access=access
        ),
        local_response=stale_resp,
        settings=settings,
        policy_registry=policy,
        has_search_service=True,
        has_collector_service=True,
    )
    assert auto_decision.should_call_upstream is False
    assert auto_decision.block_reason == expected_reason

    refresh_decision = strategy.evaluate(
        request=LocalFirstSearchRequest(
            query=query, execution_mode="refresh", upstream_access=access
        ),
        local_response=stale_resp,
        settings=settings,
        policy_registry=policy,
        has_search_service=True,
        has_collector_service=True,
    )
    assert refresh_decision.should_call_upstream is False
    assert refresh_decision.block_reason == expected_reason
    assert isinstance(refresh_decision.exception, refresh_exc)
