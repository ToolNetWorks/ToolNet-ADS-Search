from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.app.services.search.customer import (
    CustomerSearchService,
    search_submission_identity,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.subscriptions.exceptions import (
    UpstreamRefreshQuotaExceededError,
)
from tests.fixtures.collector import make_policy_registry, make_storable_policy
from tests.fixtures.local_search import (
    make_local_first_response,
    make_local_query,
    make_local_search_ad,
    make_local_search_settings,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["allowed", "replay", "quota", "daily", "disabled"])
async def test_customer_search_only_supplements_after_server_quota_gates(gate):
    query = make_local_query("Dép nam")
    local_result = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC))
    local = SimpleNamespace(
        search=AsyncMock(return_value=local_result),
        policy_registry=make_policy_registry(make_storable_policy()),
        settings=make_local_search_settings(
            ads_live_requests_enabled=gate != "disabled", collector_enabled=True
        ),
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local, search_service=AsyncMock(), collector_service=AsyncMock()
    )
    orchestrator.cached_search = AsyncMock(return_value=None)
    orchestrator.search = AsyncMock(return_value=local_result)
    charged = SimpleNamespace(duplicate_replayed=False)
    reservation = SimpleNamespace(duplicate_replayed=gate == "replay")
    subscriptions = SimpleNamespace(
        consume_customer_quota=AsyncMock(
            side_effect=[charged, UpstreamRefreshQuotaExceededError() if gate == "quota" else reservation]
        ),
        resolve_entitlements=AsyncMock(
            return_value=SimpleNamespace(subscription_status="active", plan_code="pro")
        ),
    )
    limiter = SimpleNamespace(check_and_consume=AsyncMock(
        return_value=SimpleNamespace(allowed=gate != "daily")
    ))
    actor = SimpleNamespace(tenant_id=uuid4(), user_id=uuid4(), role="user")
    service = CustomerSearchService(orchestrator, subscriptions, limiter)
    result = await service.search(actor, query, idempotency_key="submission")
    assert orchestrator.search.await_count == (1 if gate == "allowed" else 0)
    assert limiter.check_and_consume.await_count == (1 if gate in {"allowed", "daily"} else 0)
    assert subscriptions.resolve_entitlements.await_count == (1 if gate in {"allowed", "daily"} else 0)
    assert result.items == []
    if gate == "replay":
        assert result.upstream_status == "skipped_duplicate_submission"


def test_media_download_suffix_grant_and_analytics_missing_reasons():
    from backend.app.repositories.ad_search import LocalAdSearchRow
    from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
    from backend.app.services.media.downloads.service import _host_matches_grant
    from backend.app.services.search.local import row_to_local_search_ad

    assert _host_matches_grant(
        "scontent.fpoa23-1.fna.fbcdn.net", frozenset({"fbcdn.net"})
    )
    assert not _host_matches_grant(
        "notfbcdn.net", frozenset({"fbcdn.net"})
    )

    now = datetime.now(UTC)
    row = LocalAdSearchRow(
        id=uuid4(),
        platform="meta",
        library_id="lib-reason-1",
        page_id="p1",
        page_name="Page 1",
        page_url=None,
        title="Test",
        body="Body",
        description=None,
        cta=None,
        landing_url=None,
        status="active",
        start_date=None,
        end_date=None,
        publisher_platforms=("facebook",),
        country_code="VN",
        language=None,
        category=None,
        impressions_min=None,
        impressions_max=None,
        first_seen_at=now,
        last_seen_at=now,
        running_days=None,
        running_days_basis=None,
        running_days_cutoff=None,
        relevance_bp=None,
        score_eligibility_reasons=("insufficient_baseline_window_coverage",),
    )
    ad = row_to_local_search_ad(
        row,
        policy_registry=make_policy_registry(make_storable_policy()),
        query=make_local_query(),
        benchmarks=BenchmarkRegistry(),
    )
    # With no verified benchmarks, all estimates are INSUFFICIENT_DATA
    assert "analytics_missing_expired_or_incompatible" in ad.analytics.estimated_metrics.estimated_total_spend.reason_codes
    assert "analytics_missing_expired_or_incompatible" in ad.analytics.cost_metrics.estimated_cpm.reason_codes
    assert ad.analytics.burst_index.reason_codes == ("insufficient_baseline_window_coverage",)


@pytest.mark.asyncio
@pytest.mark.parametrize(("gateway_failure", "replay"), [(False, False), (True, False), (False, True), (True, True)])
async def test_cycle_search_settles_once_and_does_not_reserve_a_refresh(gateway_failure, replay):
    query = make_local_query("Dép nam")
    local = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC))
    ads = [] if gateway_failure else [make_local_search_ad("12345", last_seen_at=datetime.now(UTC))]
    cached = local.model_copy(update={"items": ads, "returned_count": len(ads),
                                      "upstream_status": "failed_quota_exceeded" if gateway_failure else "succeeded",
                                      "gateway_cache_state": None if gateway_failure else "hit"})
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=SimpleNamespace(search=AsyncMock(return_value=local),
                                      settings=make_local_search_settings(ads_live_requests_enabled=True, collector_enabled=True)),
        search_service=AsyncMock(), collector_service=AsyncMock(),
    )
    orchestrator.cached_search = AsyncMock(return_value=None if gateway_failure else cached)
    orchestrator.search = AsyncMock(return_value=cached)
    key = uuid4()
    subscriptions = SimpleNamespace(
        consume_customer_quota=AsyncMock(return_value=SimpleNamespace(
            reservation_id=None if replay else key, uses_cycle=True, duplicate_replayed=replay)),
        finish_search=AsyncMock(),
    )
    actor = SimpleNamespace(tenant_id=uuid4(), user_id=uuid4(), role="customer")
    result = await CustomerSearchService(orchestrator, subscriptions, AsyncMock()).search(actor, query, idempotency_key="one")
    subscriptions.consume_customer_quota.assert_awaited_once()
    assert result.items == ads
    if replay:
        subscriptions.finish_search.assert_not_awaited()
        orchestrator.search.assert_not_awaited()
        return
    subscriptions.finish_search.assert_awaited_once_with(key, success=not gateway_failure)
    assert orchestrator.search.await_count == int(gateway_failure)


def test_submission_identity_binds_fingerprint_and_quota_per_cursor_page():
    actor = SimpleNamespace(user_id=uuid4())
    query = make_local_query("Dép nam")
    fingerprint, first_key = search_submission_identity(actor, query, "submit")
    next_query = query.model_copy(update={"cursor": "next"})
    next_fingerprint, next_key = search_submission_identity(actor, next_query, "submit")

    # Strategy/relevance fingerprint ignores the cursor; quota is per page so
    # Load More is not replayed as a duplicate of the first page.
    assert fingerprint == next_fingerprint
    assert first_key != next_key
    assert first_key == search_submission_identity(actor, query, "submit")[1]
    assert next_key == search_submission_identity(actor, next_query, "submit")[1]
    assert first_key != search_submission_identity(actor, make_local_query("Webshare"), "submit")[1]
    assert first_key != search_submission_identity(SimpleNamespace(user_id=uuid4()), query, "submit")[1]


@pytest.mark.asyncio
async def test_detail_cache_miss_returns_stored_ad_without_quota_or_live_call():
    gateway = SimpleNamespace(cached_details=AsyncMock(return_value=None), get_ad_details=AsyncMock())
    settings = make_local_search_settings(ads_live_requests_enabled=True, collector_enabled=True)
    service = CustomerSearchService(
        SimpleNamespace(settings=settings, local_service=SimpleNamespace(), search_service=gateway,
                        collector_service=SimpleNamespace()),
        SimpleNamespace(consume_customer_quota=AsyncMock()), SimpleNamespace(check_and_consume=AsyncMock()),
    )
    ad = make_local_search_ad("12345", page_id="789")
    response = await service._enrich_ad_detail_once(
        SimpleNamespace(user_id=uuid4()), current_ad=ad, cache_only=True, idempotency_key="offline-test",
    )
    assert response.ad == ad and response.enrichment_status == "cache_miss"
    gateway.cached_details.assert_awaited_once()
    gateway.get_ad_details.assert_not_awaited()
    service.subscriptions.consume_customer_quota.assert_not_awaited()
    service.rate_limiter.check_and_consume.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["live", "disabled", "permission", "quota", "daily"])
async def test_meta_detail_miss_requires_permission_quota_and_live_switch(gate):
    gateway = SimpleNamespace(cached_details=AsyncMock(return_value=None), get_ad_details=AsyncMock())
    policies = make_policy_registry(make_storable_policy("toolzerhub", allowed_countries=frozenset({"VN" if gate == "permission" else "PL"})))
    settings = make_local_search_settings(ads_live_requests_enabled=gate != "disabled", collector_enabled=True)
    subscriptions = SimpleNamespace(consume_customer_quota=AsyncMock(
        side_effect=UpstreamRefreshQuotaExceededError() if gate == "quota" else None,
        return_value=SimpleNamespace(duplicate_replayed=False),
    ))
    service = CustomerSearchService(
        SimpleNamespace(settings=settings, local_service=SimpleNamespace(policy_registry=policies),
                        search_service=gateway, collector_service=SimpleNamespace()),
        subscriptions, SimpleNamespace(check_and_consume=AsyncMock(return_value=SimpleNamespace(allowed=gate != "daily"))),
    )
    ad = make_local_search_ad("12345", page_id="789", provider="meta_official").model_copy(
        update={"providers": ["meta_official"], "country_code": "PL"},
    )
    # A mismatched Page ID returns the stored ad even after a permitted live attempt.
    gateway.get_ad_details.return_value = SimpleNamespace(
        data=ad.model_copy(update={"page_id": "999"}), cache="miss",
    )
    response = await service._enrich_ad_detail_once(SimpleNamespace(user_id=uuid4()), current_ad=ad, idempotency_key="one")
    assert response.ad == ad
    assert gateway.get_ad_details.await_count == int(gate == "live")
    assert gateway.cached_details.call_args.args[0].provider == "toolzerhub"
    assert subscriptions.consume_customer_quota.await_count == (2 if gate == "live" else int(gate in {"quota", "daily"}))


@pytest.mark.asyncio
async def test_gateway_fallback_only_persists_additions_to_existing_crawl_ad():
    ad = make_local_search_ad("123456789", page_id="987654321", provider="crawl_ads").model_copy(
        update={"providers": ["crawl_ads"], "country_code": "VN", "title": "Primary title", "eu_total_reach": 0})
    secondary = ad.model_copy(update={"provider": "toolzerhub", "data_sources": ["toolzerhub"],
        "title": "Secondary title", "eu_total_reach": 999, "uk_total_reach": 7, "field_sources": {}})
    gateway = SimpleNamespace(cached_details=AsyncMock(return_value=SimpleNamespace(data=secondary, cache="hit")))
    collector = SimpleNamespace(ingest_ads=AsyncMock(return_value=SimpleNamespace(counts=SimpleNamespace(records_failed=1))))
    registry = make_policy_registry(make_storable_policy("toolzerhub"), make_storable_policy("crawl_ads"))
    service = CustomerSearchService(SimpleNamespace(settings=make_local_search_settings(collector_enabled=True),
        local_service=SimpleNamespace(policy_registry=registry), search_service=gateway, collector_service=collector),
        SimpleNamespace(), SimpleNamespace())
    result = await service._enrich_ad_detail_once(SimpleNamespace(user_id=uuid4()), current_ad=ad, idempotency_key="fallback")
    written = collector.ingest_ads.call_args.args[0].ads[0]
    assert written.provider == "toolzerhub" and written.uk_total_reach == 7
    assert written.title is None and written.eu_total_reach is None
    assert result.ad.title == "Primary title" and result.ad.eu_total_reach == 0
