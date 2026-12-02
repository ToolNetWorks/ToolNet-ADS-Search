"""TASK 14 PostgreSQL 17 integration tests: O(1) hydration, intelligence, revocation & downloads."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.app.core.config import Settings
from backend.app.models import Advertisement, AdvertisementSource, Domain
from backend.app.models.domain import advertisement_domains
from backend.app.schemas.history_favorites import UserWorkspaceContext
from backend.app.schemas.media_download import (
    MediaDownloadActorContext,
    MediaDownloadEntitlementSpec,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics import (
    AdGrowthHistoryService,
    AdScoringService,
    DuplicateDetectionService,
    RelatedAdsService,
)
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.estimation.intelligence_service import (
    refresh_analytics_context,
)
from backend.app.services.campaign import CampaignBuilderService, CampaignPlanInput
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.history_favorites import (
    FavoritesQuery,
    FavoritesService,
    RecordSearchHistoryInput,
    SavedAdSourceUnavailableError,
    SaveFavoriteInput,
    SearchHistoryService,
)
from backend.app.services.media.downloads import (
    AdMediaDownloadService,
    CdnHostGrant,
    InMemoryMediaDownloadLedger,
    MediaDownloadRequest,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.estimation import (
    ESTIMATION_NOW,
    make_metric_benchmark,
    make_metric_context,
    make_metric_evidence,
)
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import search_service, tx_factory

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


def _benchmarks() -> BenchmarkRegistry:
    return BenchmarkRegistry(
        (
            make_metric_benchmark(
                kind="cpm",
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(5),
            ),
            make_metric_benchmark(
                kind="frequency",
                currency=None,
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(4),
            ),
            make_metric_benchmark(
                kind="ctr",
                currency=None,
                lower_bound=Decimal(1),
                base_value=Decimal(2),
                upper_bound=Decimal(3),
                rate_unit="percent",
            ),
            make_metric_benchmark(
                kind="conversation_rate",
                currency=None,
                lower_bound=Decimal("0.01"),
                base_value=Decimal("0.02"),
                upper_bound=Decimal("0.03"),
            ),
        )
    )


async def _seed_saved_ads_fixture(factory):
    prefix = "task14-" + uuid4().hex[:8]
    page_id = f"pg-{prefix}"
    policy_registry = make_policy_registry(
        make_storable_policy("meta_official", allow_creative_urls=True),
    )
    evidence = make_metric_evidence(
        spend_min=Decimal(120),
        spend_max=Decimal(180),
        currency="USD",
        impressions_min=10000,
        impressions_max=15000,
        reach_min=5000,
        reach_max=7000,
        clicks_min=240,
        clicks_max=320,
        conversations_min=45,
        conversations_max=60,
    )
    media_assets = [
        {
            "type": "image",
            "url": "https://cdn.example.com/task14-main.jpg",
            "thumbnail_url": "https://cdn.example.com/task14-thumb.jpg",
            "sha256": "c" * 64,
            "perceptual_hash": "0f1e2d3c4b5a6978",
            "perceptual_hash_algorithm": "dhash64",
            "media_url_kind": "public",
        }
    ]
    ads = [
        make_normalized_ad(
            library_id=f"{prefix}-0{idx}",
            page_id=page_id,
            page_name="Shop Gia Dụng Hà Nội",
            page_url=f"https://facebook.com/{page_id}",
            title=f"Đèn ngủ cảm ứng mẫu {idx}",
            body="Ánh sáng dịu nhẹ, tiết kiệm điện",
            landing_url="https://shopgiadung.com.vn/den-ngu?utm_source=meta",
            provider="meta_official",
            country_code="VN",
            platforms=["facebook", "instagram"],
            media=media_assets,
            metric_evidence=[evidence] if idx == 1 else [],
            observed_at=ESTIMATION_NOW.isoformat(),
        )
        for idx in (1, 2, 3)
    ]

    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=policy_registry,
        session_factory=tx_factory(factory),
    )
    for delta_days, ad_batch in [
        (12, [ads[0]]),
        (10, [ads[0]]),
        (8, [ads[0]]),
        (5, ads),
        (3, ads),
        (1, ads),
        (0, ads),
    ]:
        ts = ESTIMATION_NOW - timedelta(days=delta_days)
        dated_batch = [
            make_normalized_ad(
                library_id=a.library_id,
                page_id=page_id,
                page_name=a.page_name,
                page_url=a.page_url,
                title=a.title,
                body=a.body,
                landing_url=a.landing_url,
                provider="meta_official",
                country_code="VN",
                platforms=["facebook", "instagram"],
                start_date="2026-11-15",
                is_active=True,
                media=media_assets,
                metric_evidence=[evidence] if a.library_id.endswith("-01") else [],
                observed_at=ts.isoformat(),
            )
            for a in ad_batch
        ]
        ingest = await collector.ingest_ads(
            IngestAdsRequest(
                ads=dated_batch,
                provider="meta_official",
                response_received_at=ts,
            )
        )
        assert ingest.counts.records_received == len(dated_batch)

    async with factory.begin() as session:
        rows = (
            await session.execute(
                select(Advertisement.id, Advertisement.library_id).where(
                    Advertisement.library_id.in_([f"{prefix}-01", f"{prefix}-02", f"{prefix}-03"])
                )
            )
        ).all()
        by_lib = {r.library_id: r.id for r in rows}
        ad1_id = by_lib[f"{prefix}-01"]
        ad2_id = by_lib[f"{prefix}-02"]
        ad3_id = by_lib[f"{prefix}-03"]

        await session.execute(
            pg_insert(Domain)
            .values(
                id=uuid4(),
                hostname="shopgiadung.com.vn",
                registrable_domain="shopgiadung.com.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="task14-domain-ref",
                first_seen_at=ESTIMATION_NOW,
                last_seen_at=ESTIMATION_NOW,
            )
            .on_conflict_do_update(
                index_elements=["hostname"],
                set_={
                    "verification_status": "verified",
                    "verification_provider": "offline-verifier",
                    "verification_reference": "task14-domain-ref",
                },
            )
        )
        dom_id = await session.scalar(
            select(Domain.id).where(Domain.hostname == "shopgiadung.com.vn")
        )
        assert dom_id is not None
        for aid in (ad1_id, ad2_id, ad3_id):
            await session.execute(
                pg_insert(advertisement_domains)
                .values(
                    advertisement_id=aid,
                    domain_id=dom_id,
                    domain_verification_status="verified",
                )
                .on_conflict_do_nothing(index_elements=["advertisement_id", "domain_id"])
            )

        await refresh_analytics_context(
            session,
            advertisement_ids=[ad1_id],
            context=make_metric_context(),
            benchmarks=_benchmarks(),
            permitted_providers=policy_registry.storable_providers(),
            provider_allowed_countries=policy_registry.allowed_countries_by_provider(),
            evaluated_at=ESTIMATION_NOW,
            persist=True,
        )

    dup_svc = DuplicateDetectionService(
        policy_registry=policy_registry,
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    dup_res = await dup_svc.analyze_advertisement_batch(
        advertisement_ids=[ad1_id, ad2_id, ad3_id]
    )
    assert dup_res.groups_persisted == 1

    scoring_svc = AdScoringService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        policy_registry=policy_registry,
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
        duplicate_service=dup_svc,
    )
    score_res = await scoring_svc.score_advertisement(advertisement_id=ad1_id)
    assert score_res.scoring_status == "COMPUTED"
    assert score_res.burst_index is not None
    assert score_res.scaling_score is not None

    return {
        "policy": policy_registry,
        "prefix": prefix,
        "page_id": page_id,
        "ad1_id": ad1_id,
        "ad2_id": ad2_id,
        "ad3_id": ad3_id,
    }


@pytest.mark.asyncio
async def test_pg_favorites_o1_hydration_intelligence_downloads_and_revocation(
    pg_engine,
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    ctx = await _seed_saved_ads_fixture(factory)
    reg_policy = ctx["policy"]
    benchmarks = _benchmarks()
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    local_svc = search_service(factory, now=ESTIMATION_NOW, registry=reg_policy)
    growth_svc = AdGrowthHistoryService(
        settings=settings,
        policy_registry=reg_policy,
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    related_svc = RelatedAdsService(
        settings=settings,
        policy_registry=reg_policy,
        session_factory=tx_factory(factory),
        local_search_service=local_svc,
        clock=lambda: ESTIMATION_NOW,
    )
    campaign_svc = CampaignBuilderService(
        settings=settings,
        policy_registry=reg_policy,
        benchmarks=benchmarks,
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    dl_svc = AdMediaDownloadService(
        settings=settings,
        policy_registry=reg_policy,
        cdn_grants={
            "meta_official": CdnHostGrant(
                provider="meta_official",
                allowed_media_hosts=frozenset({"cdn.example.com"}),
                allows_media_download=True,
                supports_direct_cdn_download=True,
                supports_http_302_redirect=True,
                supports_url_refresh=False,
                contract_reference="pg-contract",
                permission_reference="pg-perm",
            )
        },
        ledger=InMemoryMediaDownloadLedger(),
        clock=lambda: ESTIMATION_NOW,
    )
    fav_service = FavoritesService(
        settings=settings,
        policy_registry=reg_policy,
        session_factory=tx_factory(factory),
        growth_history_service=growth_svc,
        related_ads_service=related_svc,
        campaign_builder_service=campaign_svc,
        media_download_service=dl_svc,
        benchmarks=benchmarks,
        clock=lambda: ESTIMATION_NOW,
    )

    owner = UserWorkspaceContext(tenant_id=uuid4(), user_id=uuid4())
    dl_actor = MediaDownloadActorContext(
        tenant_id=owner.tenant_id,
        user_id=owner.user_id,
        entitlements=MediaDownloadEntitlementSpec(daily_download_request_limit=20),
    )

    f1 = (
        await fav_service.save_favorite(
            owner,
            SaveFavoriteInput(
                platform="meta",
                library_id=f"{ctx['prefix']}-01",
                advertisement_id=ctx["ad1_id"],
                note="Primary winner",
            ),
        )
    ).item
    await fav_service.save_favorite(
        owner,
        SaveFavoriteInput(platform="meta", library_id=f"{ctx['prefix']}-02"),
    )
    await fav_service.save_favorite(
        owner,
        SaveFavoriteInput(platform="meta", library_id=f"{ctx['prefix']}-03"),
    )

    # Assert O(1) bounded SQL batch hydration (no N+1 across 3 saved ads)
    def _non_tx_sql(statements: list[str]) -> list[str]:
        return [
            stmt
            for stmt in statements
            if not stmt.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "SELECT set_config"))
        ]

    single_sql: list[str] = []

    def _capture_single(conn, cursor, statement, parameters, context, executemany):
        single_sql.append(statement)

    event.listen(pg_engine.sync_engine, "before_cursor_execute", _capture_single)
    try:
        single_detail = await fav_service.get_saved_ad_detail(
            owner, f1.favorite_id, download_actor=dl_actor
        )
    finally:
        event.remove(pg_engine.sync_engine, "before_cursor_execute", _capture_single)

    sql_statements: list[str] = []

    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    event.listen(pg_engine.sync_engine, "before_cursor_execute", _capture_sql)
    try:
        listed = await fav_service.list_favorites(
            owner,
            FavoritesQuery(sort_by="burst_index", sort_direction="desc"),
            download_actor=dl_actor,
        )
    finally:
        event.remove(pg_engine.sync_engine, "before_cursor_execute", _capture_sql)

    assert listed.returned_count == 3
    single_queries = _non_tx_sql(single_sql)
    batch_queries = _non_tx_sql(sql_statements)
    assert len(batch_queries) == len(single_queries) <= 6
    assert single_detail.ad is not None

    # Saved ad reuses full ADS Detail, Analytics 15 metrics, Burst Index, Scaling Score, Download caps
    detail = single_detail
    assert detail.ad is not None
    assert detail.ad.analytics.estimated_metrics.estimated_total_spend.status == "AVAILABLE"
    assert detail.ad.analytics.cost_metrics.estimated_cpm.status == "AVAILABLE"
    assert detail.ad.analytics.performance_metrics.estimated_clicks.status == "AVAILABLE"
    assert detail.ad.burst_index is not None
    assert detail.ad.scaling_score is not None
    assert detail.ad.creative_group_id is not None
    assert detail.download_capabilities is not None
    assert detail.download_capabilities.has_image_download is True

    # Growth History reuse
    growth = await fav_service.get_saved_ad_growth_history(owner, f1.favorite_id)
    assert len(growth.snapshots) >= 2

    # Related Ads reuse (fanpage, domain, creative_group)
    rel_fanpage = await fav_service.get_saved_ad_related(
        owner, f1.favorite_id, by="fanpage"
    )
    rel_domain = await fav_service.get_saved_ad_related(
        owner, f1.favorite_id, by="domain"
    )
    rel_group = await fav_service.get_saved_ad_related(
        owner, f1.favorite_id, by="creative_group"
    )
    assert rel_fanpage.returned_count >= 2
    assert rel_domain.returned_count >= 2
    assert rel_group.returned_count >= 2

    # Campaign Builder reuse from PostgreSQL advertisement_id
    plan = await fav_service.build_campaign_from_favorite(
        owner,
        f1.favorite_id,
        plan_input=CampaignPlanInput(
            objective="messages",
            currency="USD",
            budget_mode="results_to_budget",
            target_results=100,
            campaign_duration_days=10,
            source_provider="meta_official",
        ),
    )
    assert plan.source_origin == "advertisement"
    assert plan.auto_launch_enabled is False
    assert plan.total_budget.value is not None
    assert plan.total_budget.value > 0

    # Download resolution (DIRECT_CDN_DOWNLOAD and HTTP_302_REDIRECT, zero VPS proxy)
    direct = await fav_service.resolve_saved_ad_download(
        owner,
        f1.favorite_id,
        request=MediaDownloadRequest(
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="image",
        ),
        download_actor=dl_actor,
    )
    assert direct.http_status == 200
    assert direct.vps_proxy_used is False
    assert direct.target_url == "https://cdn.example.com/task14-main.jpg"

    redirect = await fav_service.resolve_saved_ad_download(
        owner,
        f1.favorite_id,
        request=MediaDownloadRequest(
            delivery_method="HTTP_302_REDIRECT",
            asset_kind="image",
        ),
        download_actor=dl_actor,
    )
    assert redirect.http_status == 302
    assert redirect.vps_proxy_used is False

    # Search History rerun against real PG17 LocalSearchService
    history_service = SearchHistoryService(clock=lambda: ESTIMATION_NOW)
    saved_hist = await history_service.record_search(
        owner,
        RecordSearchHistoryInput(
            search_type="keyword",
            status="completed",
            returned_count=3,
            keyword=f"{ctx['prefix']}-01",
            country="VN",
            replay_query=SearchQuery(keyword=f"{ctx['prefix']}-01", country="VN"),
        ),
    )
    rerun = await history_service.rerun_entry(
        owner, saved_hist.history_id, local_search_service=local_svc
    )
    assert rerun.search_source == "local_search"
    assert rerun.ai_requests_made == 0
    assert rerun.response.returned_count == 1  # type: ignore[union-attr]

    # Live DB retention expiration must immediately redact the saved favorite without leaking data
    async with factory.begin() as session:
        await session.execute(
            update(AdvertisementSource)
            .where(AdvertisementSource.advertisement_id == ctx["ad1_id"])
            .values(retention_expires_at=ESTIMATION_NOW - timedelta(minutes=1))
        )

    with pytest.raises(SavedAdSourceUnavailableError):
        await fav_service.get_saved_ad_detail(owner, f1.favorite_id)

    after_expire = await fav_service.list_favorites(
        owner, FavoritesQuery(include_revoked=True)
    )
    redacted_f1 = next(item for item in after_expire.items if item.favorite_id == f1.favorite_id)
    assert redacted_f1.is_revoked_or_expired is True
    assert redacted_f1.ad is None
    assert redacted_f1.download_capabilities is None
    assert redacted_f1.note == "Primary winner"
