"""Offline PG17 acceptance for ingestion-triggered persisted ADS analytics."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, update

from backend.app.models import (
    Advertisement,
    AdvertisementAnalytics,
    AdvertisementMetricEvidence,
    AdvertisementSource,
)
from backend.app.repositories.ad_analytics import AdAnalyticsRepository
from backend.app.services.analytics.estimation import (
    AdEstimationService,
    BenchmarkRegistry,
)
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.discovery.library import AdsLibraryService
from backend.app.services.discovery.schemas import LibraryQuery
from backend.app.services.search import (
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSearchService,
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
    make_metric_scope,
)
from tests.fixtures.local_search import make_local_search_settings
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import policies, tx_factory

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


async def ingest(factory, evidence, *, benchmarks=None, library=None, cache=None):
    library = library or "task11-1-" + uuid4().hex
    registry = benchmarks or BenchmarkRegistry()
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies(),
        session_factory=tx_factory(factory), coordinator=BatchIngestionCoordinator(benchmarks=registry,policy_registry=policies()))
    result = await collector.ingest_ads(IngestAdsRequest(ads=[make_normalized_ad(
        provider="meta_official",library_id=library,page_id="analytics-page-" + library,
        country_code="VN",metric_evidence=[evidence],observed_at=evidence.observed_at.isoformat(),
    )],provider="meta_official",response_received_at=evidence.observed_at,cache_state=cache))
    assert result.counts.records_failed == 0
    async with factory.begin() as session:
        ad_id = await session.scalar(select(Advertisement.id).where(Advertisement.library_id == library))
    return ad_id, library


def search(factory, *, benchmarks=None, now=ESTIMATION_NOW):
    return LocalSearchService(settings=make_local_search_settings(),policy_registry=policies(),
        session_factory=tx_factory(factory),benchmarks=benchmarks,clock=lambda:now)


def full_evidence(**overrides):
    return make_metric_evidence(**{"spend_min":Decimal(100),"spend_max":Decimal(100),"currency":"USD",
        "impressions_min":10000,"impressions_max":10000,"reach_min":5000,"reach_max":5000,
        "clicks_min":200,"clicks_max":200,"conversations_min":50,"conversations_max":50,**overrides})


@pytest.mark.asyncio
async def test_pg_ingestion_automatically_persists_fourteen_metrics_and_search_only_reads(pg_session_factory,pg_engine):
    factory = pg_session_factory
    [ad_id, _] = await ingest(factory,full_evidence())
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementAnalytics)) == 1
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 5
    statements = []

    def collect(conn,cursor,statement,parameters,context,executemany):
        statements.append(statement.lstrip().split(None,1)[0].upper())

    event.listen(pg_engine.sync_engine,"before_cursor_execute",collect)
    try:
        first = await search(factory).search(LocalSearchQuery())
        first_end = len(statements)
        second = await search(factory).search(LocalSearchQuery())
    finally:
        event.remove(pg_engine.sync_engine,"before_cursor_execute",collect)
    assert len(first.items) == len(second.items) == 1
    analytics = first.items[0].analytics
    assert analytics.estimated_metrics.estimated_total_spend.value == 100
    assert analytics.cost_metrics.estimated_cpc.value == Decimal("0.5")
    assert analytics.performance_metrics.estimated_conversation_rate.value == Decimal("0.01")
    assert analytics.data_quality == "AVAILABLE" and analytics.budget_projection.projected_budget.value is None
    for page_statements in (statements[:first_end], statements[first_end:]):
        assert sum(operation in {"SELECT", "WITH"} for operation in page_statements) == 4
    assert not {"INSERT","UPDATE","DELETE"}.intersection(statements)
    assert first.items[0].analytics == second.items[0].analytics
    async with factory.begin() as session:
        row = await session.scalar(select(AdvertisementAnalytics).where(AdvertisementAnalytics.advertisement_id == ad_id))
        assert row.is_valid and row.payload["estimated_metrics"]["estimated_total_spend"]["value"] == "100.000000"


@pytest.mark.asyncio
async def test_pg_benchmark_revision_hides_cache_and_explicit_bounded_refresh_replaces_it(pg_session_factory):
    factory = pg_session_factory
    old = BenchmarkRegistry((make_metric_benchmark(base_value=Decimal(3)),))
    new = BenchmarkRegistry((make_metric_benchmark(base_value=Decimal(4),benchmark_version="fixture-revision-2"),))
    ad_id, _ = await ingest(factory,make_metric_evidence(currency="USD"),benchmarks=old)
    first = await search(factory,benchmarks=old).search(LocalSearchQuery())
    assert first.items[0].analytics.estimated_metrics.estimated_total_spend.value == Decimal("4.5")
    filtered = await search(factory,benchmarks=old).search(LocalSearchQuery(
        filters=LocalSearchFilters(estimation_context=make_metric_context(),estimated_spend_min=Decimal(2)),
        sort_by="estimated_spend"))
    assert len(filtered.items) == 1 and filtered.items[0].estimated_spend_min == 2
    stale = await search(factory,benchmarks=new).search(LocalSearchQuery())
    assert len(stale.items) == 1 and stale.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
    async with factory.begin() as session:
        assert await AdAnalyticsRepository(session).invalidate_benchmarks(current_fingerprint=new.fingerprint) == 1
    service = AdEstimationService(settings=make_local_search_settings(),policy_registry=policies(),benchmarks=new,
        session_factory=tx_factory(factory),clock=lambda:ESTIMATION_NOW + timedelta(seconds=1))
    refreshed = await service.estimate_intelligence_batch(context=make_metric_context(),advertisement_ids=[ad_id])
    assert refreshed[ad_id].estimated_metrics.estimated_total_spend.value == 6
    page = await search(factory,benchmarks=new,now=ESTIMATION_NOW + timedelta(seconds=1)).search(LocalSearchQuery())
    assert page.items[0].analytics.estimated_metrics.estimated_total_spend.value == 6


@pytest.mark.asyncio
async def test_pg_current_fingerprints_and_retention_hide_changed_evidence_without_search_writes(pg_session_factory):
    factory = pg_session_factory
    ad_id, _ = await ingest(factory,full_evidence())
    async with factory.begin() as session:
        await session.execute(update(AdvertisementMetricEvidence).where(
            AdvertisementMetricEvidence.advertisement_id == ad_id,
            AdvertisementMetricEvidence.metric_name == "clicks",
        ).values(fingerprint="a" * 64))
    page = await search(factory).search(LocalSearchQuery())
    assert page.items[0].analytics.cost_metrics.estimated_cpc.value is None
    async with factory.begin() as session:
        assert await AdAnalyticsRepository(session).cleanup(evaluated_at=ESTIMATION_NOW,dry_run=True) == (1,False)
        assert await session.scalar(select(AdvertisementAnalytics.is_valid)) is True
        assert await AdAnalyticsRepository(session).cleanup(evaluated_at=ESTIMATION_NOW,dry_run=False) == (1,False)
        assert await session.scalar(select(AdvertisementAnalytics.is_valid)) is False
    async with factory.begin() as session:
        await session.execute(update(AdvertisementSource).where(AdvertisementSource.advertisement_id == ad_id).values(permission_status="revoked"))
    assert (await search(factory).search(LocalSearchQuery())).items == []


@pytest.mark.asyncio
async def test_pg_cache_replay_does_not_overwrite_analytics_but_fresh_source_update_does(pg_session_factory):
    factory = pg_session_factory
    ad_id, library = await ingest(factory,full_evidence())
    await ingest(factory,full_evidence(clicks_min=100,clicks_max=100),library=library,cache="hit")
    cached = await search(factory).search(LocalSearchQuery())
    assert cached.items[0].analytics.cost_metrics.estimated_cpc.value == Decimal("0.5")
    later = ESTIMATION_NOW + timedelta(hours=1)
    await ingest(factory, full_evidence(clicks_min=50, clicks_max=50, observed_at=later),
                 library=library, cache="stale")
    stale = await search(factory, now=later).search(LocalSearchQuery())
    assert stale.items[0].analytics == cached.items[0].analytics
    await ingest(factory,full_evidence(clicks_min=100,clicks_max=100,observed_at=later),library=library)
    fresh = await search(factory,now=later).search(LocalSearchQuery())
    assert fresh.items[0].analytics.cost_metrics.estimated_cpc.value == 1
    assert fresh.items[0].analytics.updated_at == later
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementAnalytics).where(AdvertisementAnalytics.advertisement_id == ad_id)) == 1


@pytest.mark.asyncio
async def test_pg_context_currency_and_expired_benchmark_are_never_blended(pg_session_factory):
    factory = pg_session_factory
    benchmark = make_metric_benchmark(valid_until=ESTIMATION_NOW + timedelta(hours=1))
    registry = BenchmarkRegistry((benchmark,))
    await ingest(factory,make_metric_evidence(currency="USD"),benchmarks=registry)
    mismatch = await search(factory,benchmarks=registry).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(currency="EUR"))))
    assert mismatch.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
    expired = await search(factory,benchmarks=registry,now=ESTIMATION_NOW + timedelta(hours=2)).search(LocalSearchQuery())
    assert expired.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
    assert not expired.upstream_attempted


@pytest.mark.asyncio
async def test_pg_library_fanpage_and_related_ads_share_the_same_analytics_contract(pg_session_factory):
    factory = pg_session_factory
    _, library = await ingest(factory,full_evidence())
    local = search(factory)
    library_service = AdsLibraryService(local_search_service=local,clock=lambda:ESTIMATION_NOW)
    page = await library_service.browse(LibraryQuery())
    assert page.items[0].analytics.cost_metrics.estimated_cost_per_conversation.value == 2
    related = RelatedAdsService(settings=make_local_search_settings(),policy_registry=policies(),
        session_factory=tx_factory(factory),local_search_service=local,clock=lambda:ESTIMATION_NOW)
    result = await related.related_by_fanpage(page_id="analytics-page-" + library)
    assert result.items[0].ad.analytics == page.items[0].analytics


@pytest.mark.asyncio
async def test_pg_mixed_measurement_contexts_are_loaded_and_written_in_one_batch(pg_session_factory,pg_engine):
    factory = pg_session_factory
    token = uuid4().hex
    records = []
    for index in range(5):
        evidence = make_metric_evidence(currency="USD",metric_scope=make_metric_scope(industry=f"fixture-industry-{index}"))
        records.append(make_normalized_ad(provider="meta_official",library_id=f"task11-1-batch-{token}-{index}",page_id=None,
            country_code="VN",metric_evidence=[evidence],observed_at=ESTIMATION_NOW.isoformat()))
    statements = []

    def collect(conn,cursor,statement,parameters,context,executemany):
        statements.append(statement.lstrip())

    event.listen(pg_engine.sync_engine,"before_cursor_execute",collect)
    try:
        collector = CollectorService(settings=make_collector_settings(),policy_registry=policies(),session_factory=tx_factory(factory))
        await collector.ingest_ads(IngestAdsRequest(ads=records,provider="meta_official",response_received_at=ESTIMATION_NOW))
    finally:
        event.remove(pg_engine.sync_engine,"before_cursor_execute",collect)
    assert sum(statement.startswith("SELECT") and "FROM advertisement_metric_evidence" in statement for statement in statements) == 1
    assert sum(statement.startswith("INSERT INTO advertisement_analytics") for statement in statements) == 1
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementAnalytics)) == 5


@pytest.mark.asyncio
async def test_pg_narrowed_country_grant_cannot_read_eu_metrics_embedded_in_cached_vn_analytics(pg_session_factory):
    factory = pg_session_factory
    await ingest(factory,full_evidence(eu_total_reach=1000))
    unrestricted = await search(factory).search(LocalSearchQuery())
    assert any(item.metric_name == "eu_total_reach" for item in unrestricted.items[0].analytics.source_metrics)
    policy = make_policy_registry(make_storable_policy("meta_official",allowed_countries=frozenset({"VN"})))
    limited = LocalSearchService(settings=make_local_search_settings(),policy_registry=policy,
        session_factory=tx_factory(factory),clock=lambda:ESTIMATION_NOW)
    page = await limited.search(LocalSearchQuery())
    assert len(page.items) == 1
    assert page.items[0].analytics.source_metrics == ()
    assert page.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
