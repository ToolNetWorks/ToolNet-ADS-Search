from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.app.core.exceptions import (
    InsufficientCreditsError,
    LiveRequestsDisabledError,
)
from backend.app.providers.gateway import GatewayClient
from backend.app.services.collector import CollectorService
from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.search import (
    LocalFirstSearchOrchestrator,
    LocalFirstSearchRequest,
    LocalSearchQuery,
    SearchService,
    UpstreamAccessContext,
)
from tests.fixtures.collector import (
    make_denied_policy,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.gateway import gateway_response
from tests.fixtures.local_search import (
    make_granted_upstream_access,
    make_local_first_response,
    make_local_query,
    make_local_search_ad,
    make_local_search_settings,
)


@pytest.mark.asyncio
async def test_orchestrator_local_sufficient_never_calls_gateway_or_reports_cache_hit():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    local_resp = make_local_first_response(
        [
            make_local_search_ad("1", last_seen_at=now - timedelta(minutes=5)),
            make_local_search_ad("2", last_seen_at=now - timedelta(minutes=5)),
        ],
        query=query,
        evaluated_at=now,
        min_results=2,
    )
    local_service = AsyncMock()
    local_service.policy_registry = make_policy_registry(make_storable_policy())
    local_service.settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
        local_search_min_results=2,
    )
    local_service.search = AsyncMock(return_value=local_resp)

    gateway_calls = []
    search_service = SearchService(
        GatewayClient(
            local_service.settings,
            httpx.MockTransport(lambda req: gateway_calls.append(req) or gateway_response([])),
        )
    )
    collector_service = AsyncMock(spec=CollectorService)

    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=collector_service,
        settings=local_service.settings,
    )
    result = await orchestrator.search(
        LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        )
    )
    assert gateway_calls == []
    assert collector_service.ingest_search_response.await_count == 0
    assert result.data_source == "local"
    assert result.upstream_attempted is False
    assert result.upstream_status == "skipped_local_sufficient"
    assert result.gateway_cache_state is None
    assert result.partial_result is False


@pytest.mark.asyncio
async def test_orchestrator_stale_local_with_live_disabled_skips_gateway():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    stale_resp = make_local_first_response(
        [make_local_search_ad("1", last_seen_at=now - timedelta(days=3))],
        query=query,
        evaluated_at=now,
    )
    settings = make_local_search_settings(
        ads_live_requests_enabled=False,
        collector_enabled=True,
    )
    local_service = AsyncMock()
    local_service.policy_registry = make_policy_registry(make_storable_policy())
    local_service.settings = settings
    local_service.search = AsyncMock(return_value=stale_resp)

    gateway_calls = []
    search_service = SearchService(
        GatewayClient(
            settings,
            httpx.MockTransport(lambda req: gateway_calls.append(req) or gateway_response([])),
        )
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=AsyncMock(spec=CollectorService),
        settings=settings,
    )
    result = await orchestrator.search(
        LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        )
    )
    assert gateway_calls == []
    assert result.data_source == "local"
    assert result.upstream_attempted is False
    assert result.upstream_status == "skipped_live_requests_disabled"
    assert result.partial_result is True
    assert result.gateway_cache_state is None


@pytest.mark.asyncio
async def test_orchestrator_auto_calls_one_mock_gateway_ingests_mode_a_and_requeries():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = LocalSearchQuery(keyword="Dép nam", page_size=25)
    empty_local = make_local_first_response([], query=query, evaluated_at=now)
    fresh_after = make_local_first_response(
        [make_local_search_ad("100001", last_seen_at=now)],
        query=query,
        evaluated_at=now,
    )
    settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
        local_search_max_upstream_pages=1,
    )
    local_service = AsyncMock()
    local_service.policy_registry = make_policy_registry(make_storable_policy())
    local_service.settings = settings
    local_service.search = AsyncMock(side_effect=[empty_local, fresh_after])

    gateway_calls = []
    ad_payload = make_normalized_ad("100001", title="Dép nam").model_dump()

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append(request)
        return gateway_response([ad_payload], cursor="gw-cursor-2", cache="miss")

    search_service = SearchService(
        GatewayClient(settings, httpx.MockTransport(handler))
    )
    ingest_result = AsyncMock()
    ingest_result.counts.records_inserted = 1
    ingest_result.counts.records_updated = 0
    collector_service = AsyncMock(spec=CollectorService)
    collector_service.ingest_search_response = AsyncMock(return_value=ingest_result)

    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=collector_service,
        settings=settings,
    )
    result = await orchestrator.search(
        LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
            idempotency_key="req-001",
        )
    )
    # Exactly 1 Gateway search request (never detail, never next_page, page_size capped at 10).
    assert len(gateway_calls) == 1
    assert b'"provider":"auto"' in gateway_calls[0].content or b'"provider": "auto"' in gateway_calls[0].content
    assert b'"page_size":10' in gateway_calls[0].content or b'"page_size": 10' in gateway_calls[0].content
    assert b"gw-cursor" not in gateway_calls[0].content
    assert collector_service.ingest_search_response.await_count == 1
    assert local_service.search.await_count == 2
    assert result.data_source == "gateway"
    assert result.upstream_attempted is True
    assert result.upstream_status == "succeeded"
    assert result.gateway_requests_made == 1
    assert result.gateway_cache_state == "miss"
    assert result.partial_result is False


@pytest.mark.asyncio
async def test_orchestrator_auto_handles_gateway_quota_error_gracefully():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    stale_local = make_local_first_response(
        [make_local_search_ad("100001", last_seen_at=now - timedelta(days=3))],
        query=query,
        evaluated_at=now,
    )
    settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
    )
    local_service = AsyncMock()
    local_service.policy_registry = make_policy_registry(make_storable_policy())
    local_service.settings = settings
    local_service.search = AsyncMock(return_value=stale_local)

    gateway_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append(request)
        return httpx.Response(429, json={"error": {"code": "QUOTA_EXCEEDED"}})

    search_service = SearchService(
        GatewayClient(settings, httpx.MockTransport(handler))
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=AsyncMock(spec=CollectorService),
        settings=settings,
    )
    result = await orchestrator.search(
        LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(),
        )
    )
    # No retry POST!
    assert len(gateway_calls) == 1
    assert result.returned_count == 1
    assert result.data_source == "local"
    assert result.upstream_attempted is True
    assert result.upstream_status == "failed_quota_exceeded"
    assert result.partial_result is True


@pytest.mark.asyncio
async def test_orchestrator_refresh_enforces_budget_and_live_flag_fail_closed():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    local_resp = make_local_first_response([], query=query, evaluated_at=now)
    settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
    )
    local_service = AsyncMock()
    local_service.policy_registry = make_policy_registry(make_storable_policy())
    local_service.settings = settings
    local_service.search = AsyncMock(return_value=local_resp)

    gateway_calls = []
    search_service = SearchService(
        GatewayClient(
            settings,
            httpx.MockTransport(lambda req: gateway_calls.append(req) or gateway_response([])),
        )
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=AsyncMock(spec=CollectorService),
        settings=settings,
    )

    with pytest.raises(InsufficientCreditsError):
        await orchestrator.search(
            LocalFirstSearchRequest(
                query=query,
                execution_mode="refresh",
                upstream_access=UpstreamAccessContext(
                    authorized=True,
                    remaining_customer_budget=0,
                    provider_quota_available=True,
                ),
            )
        )
    assert gateway_calls == []

    orchestrator.settings = make_local_search_settings(
        ads_live_requests_enabled=False,
        collector_enabled=True,
    )
    with pytest.raises(LiveRequestsDisabledError):
        await orchestrator.search(
            LocalFirstSearchRequest(
                query=query,
                execution_mode="refresh",
                upstream_access=make_granted_upstream_access(),
            )
        )
    assert gateway_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("upstream_title,expected_status", [
    ("Tinh dầu", "succeeded"),
    ("Dép nam", "succeeded_temporary"),
])
async def test_storage_restriction_does_not_block_gateway_display(upstream_title, expected_status):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    query = make_local_query("Dép nam")
    local = make_local_first_response(
        [make_local_search_ad("100001", last_seen_at=now - timedelta(days=3))],
        query=query, evaluated_at=now,
    )
    settings = make_local_search_settings(ads_live_requests_enabled=True, collector_enabled=True)
    local_service = AsyncMock()
    local_service.settings = settings
    local_service.policy_registry = make_policy_registry(make_denied_policy())
    local_service.search = AsyncMock(return_value=local)
    ad = make_normalized_ad("100002", title=upstream_title).model_dump()
    search_service = SearchService(GatewayClient(settings, httpx.MockTransport(lambda _: gateway_response([ad], cache="hit"))))
    collector = AsyncMock(spec=CollectorService)
    if upstream_title == "Dép nam":
        collector.ingest_search_response.side_effect = SourceStorageDeniedError("denied")
    orchestrator = LocalFirstSearchOrchestrator(local_service=local_service, search_service=search_service, collector_service=collector, settings=settings)
    result = await orchestrator.search(LocalFirstSearchRequest(query=query, execution_mode="auto", upstream_access=make_granted_upstream_access()))
    assert result.upstream_status == expected_status
    assert result.returned_count == (2 if upstream_title == "Dép nam" else 1)
    if upstream_title == "Dép nam":
        assert [item.library_id for item in result.items] == ["100002", "100001"]
        assert result.items[0].media == []
    else:
        assert result.items[0].library_id == "100001"
    assert result.gateway_cache_state == "hit"
    if upstream_title == "Dép nam":
        collector.ingest_search_response.assert_awaited_once()
    else:
        collector.ingest_search_response.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("available", ["next_cached", "exact_live", "cursor_live", "all_empty"])
async def test_customer_recovers_irrelevant_page_without_replaying_it(available):
    from json import loads
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.app.services.search.customer import CustomerSearchService

    query = make_local_query("Ví da")
    local = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC))
    settings = make_local_search_settings(ads_live_requests_enabled=True, collector_enabled=True)
    local_service = AsyncMock(settings=settings)
    local_service._session_factory = None
    local_service.policy_registry = make_policy_registry(make_denied_policy())
    local_service.search.return_value = local
    collector = AsyncMock(spec=CollectorService)
    collector.ingest_search_response.side_effect = SourceStorageDeniedError("denied")
    wrong = make_normalized_ad("1234", title="Ốp điện thoại", body="vì da nhạy cảm").model_dump()
    offered = make_normalized_ad("5678", title="Bóp nam da bò", body="Sản phẩm có ngăn đựng thẻ").model_dump()
    live = []

    def handle(request):
        data = loads(request.content)
        assert data["provider"] == "auto"
        if not data.get("cache_only"):
            live.append(data)
            assert available in {"cursor_live", "exact_live"}
            assert data.get("cursor") == "next" if available == "cursor_live" else data["exact_match"]
            return gateway_response([offered])
        if not data.get("cursor") and not data["exact_match"]:
            return gateway_response([wrong], cursor="next", cache="hit")
        if data.get("cursor") and available == "next_cached":
            return gateway_response([offered], cache="hit")
        if available == "all_empty" or (available == "cursor_live" and data["exact_match"]):
            return gateway_response([], cache="hit")
        return httpx.Response(200, json={"success": True, "provider": "auto", "cache": "miss", "data": None})

    orchestration = LocalFirstSearchOrchestrator(local_service=local_service,
        search_service=SearchService(GatewayClient(settings, httpx.MockTransport(handle))),
        collector_service=collector, settings=settings)
    subscriptions = AsyncMock()
    subscriptions.consume_customer_quota.return_value = SimpleNamespace(
        uses_cycle=True, duplicate_replayed=False, reservation_id="offline",
    )
    service = CustomerSearchService(orchestration, subscriptions, AsyncMock())
    result = await service.search(SimpleNamespace(user_id=uuid4(), tenant_id=uuid4(), role="user"),
                                  query, idempotency_key="wallet")
    assert [ad.library_id for ad in result.items] == ([] if available == "all_empty" else ["5678"])
    assert len(live) == int(available in {"exact_live", "cursor_live"})
    subscriptions.consume_customer_quota.assert_awaited_once()
    subscriptions.finish_search.assert_awaited_once_with("offline", success=True)
