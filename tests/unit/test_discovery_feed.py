"""Unit tests for Shared ADS Discovery Feed Engine, Smart Randomization & Ingestion paths."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.app.repositories.ad_search import LocalAdSearchRow
from backend.app.repositories.discovery_feed import (
    DiscoveryFeedCursorKey,
    DiscoveryFeedPage,
    DiscoveryFeedPolicy,
    DiscoveryFeedRepository,
)
from backend.app.services.admin.schemas import (
    AdminOverviewStats,
    AdminPolicyConfigRequest,
    SharedWarehouseStats,
)
from backend.app.services.discovery import (
    DiscoveryFeedQuery,
    DiscoveryFeedService,
)
from backend.app.services.discovery.feed import (
    decode_and_validate_discovery_cursor,
    encode_discovery_cursor,
    feed_query_fingerprint,
)
from backend.app.services.search.customer import CustomerSearchService
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSearchQuery,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.schemas import (
    PaginationState,
    SearchResponse,
    SearchResults,
)
from tests.fixtures.collector import make_policy_registry, make_storable_policy
from tests.fixtures.local_search import (
    make_local_first_response,
    make_local_query,
    make_local_search_settings,
)


def _sample_row(library_id: str, page_id: str | None = "p-1") -> LocalAdSearchRow:
    now = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)
    return LocalAdSearchRow(
        id=uuid4(),
        platform="meta",
        library_id=library_id,
        page_id=page_id,
        page_name=f"Page {page_id}" if page_id else None,
        page_url=None,
        title=f"Ad {library_id}",
        body="Body sample",
        description=None,
        cta="Mua ngay",
        landing_url=None,
        status="active",
        start_date=now.date(),
        end_date=None,
        publisher_platforms=("facebook",),
        country_code="VN",
        language="vi",
        category=None,
        impressions_min=None,
        impressions_max=None,
        first_seen_at=now,
        last_seen_at=now,
        running_days=1,
        running_days_basis="start_to_last_seen",
        running_days_cutoff=now.date(),
        relevance_bp=None,
    )


def test_discovery_cursor_roundtrip_and_tamper_rejection() -> None:
    req = DiscoveryFeedQuery(tab="all", seed="seed_abc_123", exclude_library_ids=["11", "22"])
    fp = feed_query_fingerprint(
        request=req,
        seed="seed_abc_123",
        page_size=20,
        policy=DiscoveryFeedPolicy(),
        scoring_config={"v": "1"},
    )
    tail = DiscoveryFeedCursorKey(seen_tier=0, final_score=11450, ad_id=uuid4())
    cursor = encode_discovery_cursor(tail, fingerprint=fp)

    decoded = decode_and_validate_discovery_cursor(cursor, expected_fingerprint=fp)
    assert decoded == tail

    with pytest.raises(InvalidPaginationError):
        decode_and_validate_discovery_cursor(cursor, expected_fingerprint="0" * 64)

    with pytest.raises(InvalidPaginationError):
        decode_and_validate_discovery_cursor("bad.cursor.token", expected_fingerprint=fp)


@pytest.mark.asyncio
async def test_discovery_feed_service_never_calls_gateway_and_respects_admin_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    local_svc = LocalSearchService(
        settings=make_local_search_settings(
            ads_live_requests_enabled=True,
            collector_enabled=True,
        ),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        clock=lambda: now,
    )

    row1 = _sample_row("lib-1", "page-1")
    row2 = _sample_row("lib-2", "page-2")
    captured: dict[str, object] = {}

    async def fake_fetch_feed(
        self,
        *,
        criteria,
        seed,
        exclude_library_ids=(),
        policy=None,
        cursor_key=None,
        **_kwargs,
    ):
        captured["page_size"] = criteria.page_size
        captured["seed"] = seed
        captured["excludes"] = exclude_library_ids
        captured["policy"] = policy
        captured["cursor_key"] = cursor_key
        return DiscoveryFeedPage(
            rows=(row1, row2),
            has_more=True,
            last_entry=DiscoveryFeedCursorKey(
                seen_tier=0, final_score=9500, ad_id=row2.id
            ),
        )

    async def fake_get_policy(self, key: str = "default"):
        assert key == "default"
        return SimpleNamespace(
            discovery_feed_page_size=12,
            discovery_prioritize_active=False,
            discovery_prioritize_media=True,
            discovery_prioritize_recent=True,
            discovery_prioritize_scored=False,
            discovery_diversity_enabled=True,
        )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def dummy_tx():
        yield object()

    monkeypatch.setattr(DiscoveryFeedRepository, "fetch_feed", fake_fetch_feed)
    monkeypatch.setattr(
        "backend.app.services.discovery.feed.AdminPolicyRepository.get_policy",
        fake_get_policy,
    )

    svc = DiscoveryFeedService(
        local_search_service=local_svc,
        session_factory=dummy_tx,
        clock=lambda: now,
    )
    resp = await svc.get_feed(
        DiscoveryFeedQuery(
            tab="all",
            seed="seed-session-01",
            exclude_library_ids=["seen-a", "seen-b"],
        ),
        record_telemetry=False,
    )

    assert resp.seed == "seed-session-01"
    assert resp.page_size == 12
    assert captured["page_size"] == 12
    assert captured["excludes"] == ("seen-a", "seen-b")
    assert captured["policy"] == DiscoveryFeedPolicy(
        prioritize_active=False,
        prioritize_media=True,
        prioritize_recent=True,
        prioritize_scored=False,
        diversity_enabled=True,
    )
    assert resp.upstream_attempted is False
    assert resp.upstream_status == "not_attempted"
    assert resp.data_source == "local"
    assert resp.has_more is True
    assert resp.next_cursor is not None
    assert [item.library_id for item in resp.items] == ["lib-1", "lib-2"]


@pytest.mark.asyncio
async def test_customer_search_supplement_after_recognition_and_targeted_fanpage_without_double_search_fee() -> None:
    query = make_local_query("Túi xách da")
    empty_local = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC))
    enriched_resp = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC)).model_copy(
        update={"upstream_attempted": True, "upstream_status": "succeeded", "data_source": "gateway"}
    )

    local = SimpleNamespace(
        search=AsyncMock(return_value=empty_local),
        policy_registry=make_policy_registry(make_storable_policy()),
        settings=make_local_search_settings(
            ads_live_requests_enabled=True, collector_enabled=True
        ),
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local, search_service=AsyncMock(), collector_service=AsyncMock()
    )
    orchestrator.cached_search = AsyncMock(return_value=None)
    orchestrator.search = AsyncMock(return_value=enriched_resp)
    subscriptions = SimpleNamespace(
        consume_customer_quota=AsyncMock(
            side_effect=[
                SimpleNamespace(duplicate_replayed=False),  # upstream_refresh reservation
                SimpleNamespace(duplicate_replayed=False),  # attempt telemetry
            ]
        ),
        resolve_entitlements=AsyncMock(
            return_value=SimpleNamespace(subscription_status="active", plan_code="pro")
        ),
    )
    limiter = SimpleNamespace(
        check_and_consume=AsyncMock(return_value=SimpleNamespace(allowed=True))
    )
    actor = SimpleNamespace(tenant_id=uuid4(), user_id=uuid4(), role="user")

    svc = CustomerSearchService(orchestrator, subscriptions, limiter)
    result = await svc.supplement_after_recognition(
        actor,
        query=query,
        local_response=empty_local,
        idempotency_key="img-key-1",
    )

    # First charge is upstream_refresh only — never double-charges "search" unit
    assert subscriptions.consume_customer_quota.await_count == 2
    subscriptions.resolve_entitlements.assert_awaited_once_with(actor.tenant_id)
    assert subscriptions.consume_customer_quota.await_args_list[0].kwargs["operation_kind"] == "upstream_refresh"
    assert result.upstream_attempted is True
    assert result.upstream_status == "succeeded"

    # Explicit Fanpage filter (keyword=None) supplements via get_page_ads when page_id provided
    fanpage_query = LocalSearchQuery(
        keyword=None,
        filters=LocalSearchFilters(page_id="123456789"),
        page_size=20,
    )
    fanpage_empty = make_local_first_response(
        [], query=fanpage_query, evaluated_at=datetime.now(UTC)
    )
    dummy_search_resp = SearchResponse(
        success=True,
        provider="toolzerhub",
        data=SearchResults(
            provider="toolzerhub",
            items=[],
            has_next_page=False,
            pagination=PaginationState(
                query_fingerprint="a" * 64,
                next_cursor=None,
            ),
        ),
    )
    orchestrator.search_service.cached_page = AsyncMock(return_value=None)
    orchestrator.search_service.get_page_ads = AsyncMock(return_value=dummy_search_resp)
    orchestrator.collector_service.ingest_search_response = AsyncMock()
    local.search = AsyncMock(side_effect=[fanpage_empty, fanpage_empty])
    subscriptions_fp = SimpleNamespace(
        consume_customer_quota=AsyncMock(
            side_effect=[
                SimpleNamespace(duplicate_replayed=False),  # search unit
                SimpleNamespace(duplicate_replayed=False),  # upstream_refresh
                SimpleNamespace(duplicate_replayed=False),  # attempt log
            ]
        )
    )
    svc_fp = CustomerSearchService(orchestrator, subscriptions_fp, limiter)
    fp_res = await svc_fp.search(actor, fanpage_query, idempotency_key="fp-sub-1")
    assert orchestrator.search_service.get_page_ads.await_count == 1
    orchestrator.search_service.cached_page.assert_awaited_once()
    orchestrator.collector_service.ingest_search_response.assert_not_awaited()  # Empty page has no records to ingest.
    assert fp_res.upstream_attempted is True
    assert fp_res.upstream_status == "succeeded"


def test_admin_policy_and_shared_warehouse_schemas_validate_bounds() -> None:
    policy = AdminPolicyConfigRequest(
        discovery_feed_page_size=25,
        discovery_prioritize_active=True,
        discovery_diversity_enabled=False,
    )
    assert policy.discovery_feed_page_size == 25

    with pytest.raises(ValueError):
        AdminPolicyConfigRequest(discovery_feed_page_size=2)

    overview = AdminOverviewStats(
        generated_at=datetime.now(UTC),
        total_users=1,
        total_tenants=1,
        active_subscriptions=1,
        paid_revenue_total="0",
        customer_operations_today={},
        upstream_requests_today=0,
        ai_requests_today=0,
        media_download_stats={
            "authorized_requests_granted": 0,
            "reported_client_completions": 0,
            "rejected_before_authorization": 0,
            "by_delivery_method": {},
            "by_asset_kind": {},
            "by_provider": {},
            "by_reason_code": {},
            "counts_note": "real",
        },
        shared_warehouse=SharedWarehouseStats(total_unique_ads=7, total_fanpages_collected=6),
    )
    assert overview.shared_warehouse.total_unique_ads == 7
