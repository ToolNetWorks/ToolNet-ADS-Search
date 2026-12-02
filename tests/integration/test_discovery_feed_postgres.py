"""PostgreSQL 17 integration tests for Shared ADS Discovery Feed Engine & Admin real telemetry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.core.config import Settings
from backend.app.models.user_activity import (
    CampaignDraftRow,
    FavoriteAdvertisementRow,
    SearchHistoryRow,
)
from backend.app.repositories.admin import (
    AdminOperationsRepository,
    AdminPolicyRepository,
)
from backend.app.services.auth import AuthService, PostgresRateLimiter, RegisterRequest
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.discovery import DiscoveryFeedQuery, DiscoveryFeedService
from backend.app.services.search.local_schemas import LocalSearchFilters
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
)
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import (
    policies,
    search_service,
    tx_factory,
)

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


async def _seed_diverse_warehouse(
    factory, *, now: datetime, run_tag: str
) -> list[str]:
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=policies(),
        session_factory=tx_factory(factory),
    )
    ads = []
    for i in range(6):
        ads.append(
            make_normalized_ad(
                library_id=f"{run_tag}-heavy-{i:02d}",
                page_id=f"{run_tag}-page-heavy",
                page_name=f"Heavy Shop {run_tag}",
                title="Bộ nồi chống dính giống nhau",
                provider="toolzerhub",
                country_code="VN",
                category=run_tag,
                is_active=True,
                observed_at=(now - timedelta(hours=i + 1)).isoformat(),
            )
        )
    for idx, suffix in enumerate(["b", "c", "d", "e", "f", "g"]):
        ads.append(
            make_normalized_ad(
                library_id=f"{run_tag}-other-{suffix}",
                page_id=f"{run_tag}-page-{suffix}",
                page_name=f"Unique Shop {suffix.upper()}",
                title=f"Sản phẩm độc lập {run_tag}-{suffix.upper()}",
                provider="toolzerhub",
                country_code="VN",
                category=run_tag,
                is_active=(idx % 2 == 0),
                observed_at=(now - timedelta(days=idx)).isoformat(),
            )
        )
    await collector.ingest_ads(
        IngestAdsRequest(
            ads=ads,
            provider="toolzerhub",
            response_received_at=now,
        )
    )
    return [ad.library_id for ad in ads]


@pytest.mark.asyncio
async def test_pg_discovery_feed_seeded_randomization_diversity_cursor_and_fallback(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    now = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    run_tag = f"feed_{uuid4().hex[:8]}"
    all_ids = await _seed_diverse_warehouse(factory, now=now, run_tag=run_tag)
    assert len(all_ids) == 12
    filters = LocalSearchFilters(category=run_tag)

    feed_svc = DiscoveryFeedService(
        local_search_service=search_service(factory, now=now),
        session_factory=tx_factory(factory),
        clock=lambda: now,
    )

    # 1. Session A pagination: 4 items/page -> 3 pages -> ZERO duplicates, ZERO skips, ends cleanly
    seen_across_pages: list[str] = []
    cursor = None
    for _ in range(3):
        page = await feed_svc.get_feed(
            DiscoveryFeedQuery(
                seed="session-seed-alpha",
                filters=filters,
                page_size=4,
                cursor=cursor,
            )
        )
        assert page.seed == "session-seed-alpha"
        assert page.upstream_attempted is False
        assert page.returned_count == 4
        seen_across_pages.extend(item.library_id for item in page.items)
        cursor = page.next_cursor

    assert len(seen_across_pages) == 12
    assert len(set(seen_across_pages)) == 12
    assert cursor is None

    # 2. Same seed replays exact deterministic order on page 1
    replay = await feed_svc.get_feed(
        DiscoveryFeedQuery(seed="session-seed-alpha", filters=filters, page_size=4)
    )
    assert [item.library_id for item in replay.items] == seen_across_pages[:4]

    # 3. Fanpage diversity prevents heavy fanpage from flooding page 1
    first_page_pages = [item.page_id for item in replay.items]
    assert first_page_pages.count(f"{run_tag}-page-heavy") <= 1

    # 4. Different seed varies ordering while bounded recently_seen promotes unseen first
    partial_excludes = all_ids[:6]  # all heavy fanpage IDs seen
    unseen_first = await feed_svc.get_feed(
        DiscoveryFeedQuery(
            seed="session-seed-beta",
            filters=filters,
            page_size=6,
            exclude_library_ids=partial_excludes,
        )
    )
    assert all(item.library_id not in set(partial_excludes) for item in unseen_first.items)

    # 5. Small-pool fallback: if ALL IDs are in exclude_library_ids, feed STILL returns ads reshuffled
    fallback_page = await feed_svc.get_feed(
        DiscoveryFeedQuery(
            seed="session-seed-gamma",
            filters=filters,
            page_size=6,
            exclude_library_ids=all_ids,
        )
    )
    assert fallback_page.returned_count == 6


@pytest.mark.asyncio
async def test_pg_shared_warehouse_tenant_isolation_and_admin_real_metrics(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    tx = tx_factory(factory)
    now = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    run_tag = f"admin_{uuid4().hex[:8]}"

    async with factory.begin() as session:
        before_ov = await AdminOperationsRepository(session).summarize_usage_and_costs(
            day_utc=now.date()
        )
    before_wh = before_ov["shared_warehouse"]

    await _seed_diverse_warehouse(factory, now=now, run_tag=run_tag)

    auth = AuthService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret="integration-secret-at-least-32-bytes",
        clock=lambda: now,
    )
    reg = await auth.register(
        RegisterRequest(
            email=f"priv-{run_tag}@example.com",
            password="StrongPassword123!",
            full_name="Private Tenant",
        )
    )
    async with factory.begin() as session:
        first_ad_id = (
            await session.execute(
                text("SELECT id FROM advertisements WHERE library_id = :lid"),
                {"lid": f"{run_tag}-other-b"},
            )
        ).scalar_one()
        session.add(
            SearchHistoryRow(
                id=uuid4(),
                tenant_id=reg.user.tenant_id,
                owner_user_id=reg.user.user_id,
                search_type="keyword",
                keyword="secret-internal-query",
                publisher_platforms=[],
                selected_filters={},
                returned_count=1,
                status="completed",
                searched_at=now,
                created_at=now,
            )
        )
        session.add(
            FavoriteAdvertisementRow(
                id=uuid4(),
                tenant_id=reg.user.tenant_id,
                owner_user_id=reg.user.user_id,
                advertisement_id=first_ad_id,
                platform="meta",
                library_id=f"{run_tag}-other-b",
                note="private-secret-note",
            )
        )
        session.add(
            CampaignDraftRow(
                id=uuid4(),
                tenant_id=reg.user.tenant_id,
                owner_user_id=reg.user.user_id,
                source_origin="manual",
                plan_payload={"name": "Private Draft Campaign"},
                source_refs={},
            )
        )

    feed_svc = DiscoveryFeedService(
        local_search_service=search_service(factory, now=now),
        session_factory=tx,
        clock=lambda: now,
    )
    feed_page = await feed_svc.get_feed(
        DiscoveryFeedQuery(
            seed="iso-seed-1",
            filters=LocalSearchFilters(category=run_tag),
            page_size=20,
        )
    )
    serialized = feed_page.model_dump_json()
    assert "secret-internal-query" not in serialized
    assert "private-secret-note" not in serialized
    assert "Private Draft Campaign" not in serialized
    assert reg.user.email not in serialized

    # Verify Admin policy configuration update persists and drives live Discovery Feed
    async with factory.begin() as session:
        await AdminPolicyRepository(session).upsert_policy(
            key="default",
            values={
                "freshness_threshold_seconds": 86400,
                "collector_batch_size": 100,
                "collector_max_pages_per_job": 1,
                "collector_max_concurrent_jobs": 2,
                "history_retention_days": 90,
                "retention_batch_size": 200,
                "allow_live_refresh_for_paid_tiers": False,
                "discovery_feed_page_size": 7,
                "discovery_prioritize_active": True,
                "discovery_prioritize_media": True,
                "discovery_prioritize_recent": True,
                "discovery_prioritize_scored": True,
                "discovery_diversity_enabled": False,
                "effective_from": now,
            },
        )

    policy_driven_page = await feed_svc.get_feed(
        DiscoveryFeedQuery(seed="iso-seed-2", filters=LocalSearchFilters(category=run_tag))
    )
    assert policy_driven_page.page_size == 7
    assert policy_driven_page.diversity_enabled is False

    # Verify AdminOverview real DB deltas reflect actual warehouse + 2 telemetry serves
    async with factory.begin() as session:
        overview = await AdminOperationsRepository(session).summarize_usage_and_costs(
            day_utc=now.date()
        )
    wh = overview["shared_warehouse"]
    assert wh["total_unique_ads"] - before_wh["total_unique_ads"] == 12
    assert wh["total_fanpages_collected"] - before_wh["total_fanpages_collected"] == 7
    assert wh["discovery_feed_serves_today"] - before_wh["discovery_feed_serves_today"] == 2
    assert wh["discovery_feed_serves_total"] - before_wh["discovery_feed_serves_total"] == 2
    assert wh["local_cache_requests_today"] - before_wh["local_cache_requests_today"] == 2
