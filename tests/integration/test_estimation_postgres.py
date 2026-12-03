"""TASK 11: synthetic data in the existing rollback-isolated loopback PG17 DB."""

from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, text, update

from backend.app.models import Advertisement, AdvertisementSource
from backend.app.models.estimation import (
    AdvertisementMetricEstimate,
    AdvertisementMetricEvidence,
)
from backend.app.repositories.estimation import EstimationRepository
from backend.app.services.analytics.estimation import (
    AdEstimationService,
    BenchmarkRegistry,
    MetaOfficialMetricPayload,
)
from backend.app.services.analytics.exceptions import EstimationTargetNotFoundError
from backend.app.services.collector import (
    CollectorService,
    IngestAdsRequest,
    RetentionCleanupRequest,
    RetentionService,
)
from backend.app.services.search import (
    InvalidPaginationError,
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
    make_benchmark_registry,
    make_metric_benchmark,
    make_metric_context,
    make_metric_evidence,
    make_metric_scope,
)
from tests.fixtures.local_search import make_local_search_settings
from tests.integration import test_database_foundation_postgres as postgres_fixtures

# Reuse existing loopback guards and outer-transaction/savepoint isolation.
allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


def tx_factory(factory):
    @asynccontextmanager
    async def tx():
        async with factory.begin() as session:
            yield session

    return tx


def policies():
    return make_policy_registry(make_storable_policy("meta_official"), make_storable_policy("toolzerhub"))


def estimation_service(factory, *, benchmarks=None, now=ESTIMATION_NOW, registry=None):
    return AdEstimationService(
        settings=make_local_search_settings(), policy_registry=registry or policies(),
        benchmarks=benchmarks if benchmarks is not None else make_benchmark_registry(),
        session_factory=tx_factory(factory), clock=lambda: now,
    )


def search_service(factory, *, now=ESTIMATION_NOW, registry=None):
    return LocalSearchService(settings=make_local_search_settings(), policy_registry=registry or policies(), session_factory=tx_factory(factory), clock=lambda: now)


async def seed(factory, metric_bundles, *, library_ids=None, provider="meta_official", cache_state=None):
    prefix = "task11-" + uuid4().hex
    libraries = library_ids or [f"{prefix}-{index:03d}" for index in range(len(metric_bundles))]
    ads = [make_normalized_ad(
        library_id=library_id, page_id=None, provider=provider, country_code="VN",
        metric_evidence=[bundle] if bundle is not None else [],
        observed_at=bundle.observed_at.isoformat() if bundle is not None else ESTIMATION_NOW.isoformat(),
        source_updated_at=bundle.source_updated_at.isoformat() if bundle is not None and bundle.source_updated_at else None,
    ) for library_id, bundle in zip(libraries, metric_bundles, strict=True)]
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies(), session_factory=tx_factory(factory))
    await collector.ingest_ads(IngestAdsRequest(
        ads=ads, provider=provider, response_received_at=ESTIMATION_NOW + timedelta(days=3), cache_state=cache_state,
    ))
    async with factory.begin() as session:
        by_library = dict((await session.execute(select(Advertisement.library_id, Advertisement.id).where(Advertisement.library_id.in_(libraries)))).all())
    return [by_library[key] for key in libraries]


@pytest.mark.asyncio
async def test_pg_source_spend_impressions_and_estimates_remain_separate_idempotent(pg_session_factory):
    factory = pg_session_factory
    [ad_id] = await seed(factory, [make_metric_evidence(spend_min=Decimal("99.25"), spend_max=Decimal(120), currency="USD")])
    service = estimation_service(factory)
    first = await service.estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert first.evaluated_count == 1 and first.computed_count == first.persisted_count == 2
    source = {item.metric_name: item for item in first.results[0].source_metrics}
    estimates = {item.metric_name: item for item in first.results[0].estimates}
    assert source["spend"].lower_bound == Decimal("99.25") and source["spend"].metric_classification == "SOURCE_REPORTED"
    assert (estimates["spend"].lower_bound, estimates["spend"].upper_bound) == (Decimal(2), Decimal(10))
    assert (estimates["reach"].lower_bound, estimates["reach"].upper_bound) == (Decimal(250), Decimal(1000))
    async with factory.begin() as session:
        ids_before = set((await session.scalars(select(AdvertisementMetricEstimate.id))).all())
    second = await service.estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert first.results == second.results
    async with factory.begin() as session:
        assert set((await session.scalars(select(AdvertisementMetricEstimate.id))).all()) == ids_before
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 2
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEstimate)) == 2
    detail = await service.get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    assert len(detail.estimates) == 2 and len(detail.source_metrics) == 2
    assert all(item.evidence_references and item.benchmark_version and item.assumptions for item in detail.estimates)


@pytest.mark.asyncio
async def test_pg_missing_benchmarks_never_manufacture_values_and_normal_search_keeps_ads(pg_session_factory):
    factory = pg_session_factory
    ad_ids = await seed(factory, [make_metric_evidence(), None])
    result = await estimation_service(factory, benchmarks=BenchmarkRegistry()).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids)
    assert result.computed_count == 0 and result.evaluated_count == 2
    assert all(item.lower_bound is item.upper_bound is None and item.estimation_status == "INSUFFICIENT_DATA" for ad in result.results for item in ad.estimates)
    normal = await search_service(factory).search(LocalSearchQuery())
    assert len(normal.items) == 2 and all(item.metric_estimates == {} for item in normal.items)
    filtered = await search_service(factory).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(), estimated_spend_min=0)))
    assert filtered.items == [] and not filtered.upstream_attempted


@pytest.mark.asyncio
async def test_pg_meta_eu_reach_is_only_stored_and_displayed_in_eu_scope(pg_session_factory):
    factory = pg_session_factory
    evidence = MetaOfficialMetricPayload(eu_total_reach=1234).to_evidence(
        metric_scope=make_metric_scope(), observed_at=ESTIMATION_NOW,
        evidence_reference="offline-fixture-only:meta-eu-v26-compatibility",
    )
    [ad_id] = await seed(factory, [evidence])
    batch = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert batch.computed_count == 0
    source = batch.results[0].source_metrics
    assert len(source) == 1 and source[0].metric_name == "eu_total_reach"
    assert source[0].metric_scope.geographic_scope == "region:EU" and source[0].lower_bound == 1234
    assert all(item.lower_bound is None for item in batch.results[0].estimates)
    async with factory.begin() as session:
        rows = (await session.execute(select(AdvertisementMetricEvidence.metric_name, AdvertisementMetricEvidence.geographic_scope))).all()
        assert rows == [("eu_total_reach", "region:EU")]
    limited = make_policy_registry(make_storable_policy("meta_official", allowed_countries=frozenset({"VN"})))
    detail = await estimation_service(factory, registry=limited).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    assert detail.source_metrics == ()


@pytest.mark.asyncio
async def test_pg_duplicate_same_provider_and_cache_replay_do_not_create_new_metric_evidence(pg_session_factory):
    factory = pg_session_factory
    library = "task11-replay-" + uuid4().hex
    evidence = make_metric_evidence()
    ad_ids = await seed(factory, [evidence, evidence], library_ids=[library, library])
    assert ad_ids[0] == ad_ids[1]
    await seed(factory, [evidence], library_ids=[library])
    await seed(factory, [make_metric_evidence(impressions_min=9999, impressions_max=9999)], library_ids=[library], cache_state="hit")
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 1
        assert await session.scalar(select(AdvertisementMetricEvidence.lower_bound)) == 1000
    result = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids)
    assert result.evaluated_count == 1 and result.computed_count == 2


@pytest.mark.asyncio
async def test_pg_legacy_unscoped_impressions_and_audience_do_not_enable_estimation(pg_session_factory):
    factory = pg_session_factory
    evidence = make_metric_evidence(impressions_min=None, impressions_max=None, estimated_audience_size=100_000)
    [ad_id] = await seed(factory, [evidence])
    async with factory.begin() as session:
        await session.execute(update(Advertisement).where(Advertisement.id == ad_id).values(impressions_min=10_000, impressions_max=20_000))
    result = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert result.computed_count == 0
    assert all(item.reasons == ("missing_impressions_evidence",) for item in result.results[0].estimates)


@pytest.mark.asyncio
async def test_pg_scope_and_measurement_period_do_not_bleed_between_estimations(pg_session_factory):
    factory = pg_session_factory
    [ad_id] = await seed(factory, [make_metric_evidence()])
    await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    service = search_service(factory)
    for scope in (
        make_metric_scope(geographic_scope="global"),
        make_metric_scope(period_start=ESTIMATION_NOW.date(), period_end=ESTIMATION_NOW.date()),
        make_metric_scope(platform="instagram"),
        make_metric_scope(media_type="video"),
    ):
        context = make_metric_context(metric_scope=scope)
        response = await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=context, estimated_reach_min=0)))
        assert response.items == []
    assert len((await service.search(LocalSearchQuery())).items) == 1


@pytest.mark.asyncio
async def test_pg_late_metric_updates_preserve_newer_evidence_and_invalidate_old_estimates(pg_session_factory):
    factory = pg_session_factory
    library = "task11-late-" + uuid4().hex
    initial = make_metric_evidence(source_updated_at=ESTIMATION_NOW - timedelta(hours=1))
    [ad_id] = await seed(factory, [initial], library_ids=[library])
    await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    older = make_metric_evidence(impressions_min=50_000, impressions_max=60_000, observed_at=ESTIMATION_NOW + timedelta(hours=1), source_updated_at=ESTIMATION_NOW - timedelta(days=1))
    await seed(factory, [older], library_ids=[library])
    detail = await estimation_service(factory).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    assert next(item for item in detail.source_metrics if item.metric_name == "impressions").lower_bound == 1000
    assert len(detail.estimates) == 2
    newer = make_metric_evidence(impressions_min=10_000, impressions_max=20_000, observed_at=ESTIMATION_NOW + timedelta(hours=2), source_updated_at=ESTIMATION_NOW + timedelta(hours=1))
    await seed(factory, [newer], library_ids=[library])
    later = ESTIMATION_NOW + timedelta(hours=3)
    detail = await estimation_service(factory, now=later).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    assert detail.estimates == ()
    search = await search_service(factory, now=later).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context())))
    assert len(search.items) == 1 and search.items[0].estimated_spend_min is None
    recalculated = await estimation_service(factory, now=later).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert next(item for item in recalculated.results[0].estimates if item.metric_name == "spend").lower_bound == 20
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 1
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEstimate)) == 2


@pytest.mark.asyncio
async def test_pg_duplicate_providers_never_sum_and_mixed_revocation_fails_closed(pg_session_factory):
    factory = pg_session_factory
    library = "task11-mixed-" + uuid4().hex
    [ad_id] = await seed(factory, [make_metric_evidence()], library_ids=[library])
    await seed(factory, [make_metric_evidence(source_provider="toolzerhub", impressions_min=100_000, impressions_max=200_000)], library_ids=[library], provider="toolzerhub")
    result = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    assert result.evaluated_count == 1 and len(result.results[0].source_metrics) == 1
    assert next(item for item in result.results[0].estimates if item.metric_name == "spend").lower_bound == 2
    other = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(source_provider="toolzerhub"), advertisement_ids=[ad_id], persist=False)
    assert next(item for item in other.results[0].estimates if item.metric_name == "spend").lower_bound == 200
    async with factory.begin() as session:
        await session.execute(update(AdvertisementSource).where(AdvertisementSource.advertisement_id == ad_id, AdvertisementSource.provider == "toolzerhub").values(permission_status="revoked"))
    assert (await search_service(factory).search(LocalSearchQuery())).items == []
    with pytest.raises(EstimationTargetNotFoundError):
        await estimation_service(factory).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    cleanup = RetentionService(settings=make_collector_settings(ads_retention_cleanup_enabled=True), policy_registry=policies(), session_factory=tx_factory(factory), clock=lambda: ESTIMATION_NOW)
    report = await cleanup.run_cleanup(RetentionCleanupRequest(dry_run=False))
    assert report.metric_evidence_deleted == 1 and report.estimates_invalidated == 2
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 1
        assert (await session.scalars(select(AdvertisementMetricEstimate.is_valid))).all() == [False, False]


@pytest.mark.asyncio
async def test_pg_expired_benchmark_hidden_before_cleanup_and_expired_evidence_deleted(pg_session_factory):
    factory = pg_session_factory
    [ad_id] = await seed(factory, [make_metric_evidence()])
    benchmark = make_metric_benchmark(valid_until=ESTIMATION_NOW + timedelta(hours=1))
    registry = BenchmarkRegistry((benchmark,))
    await estimation_service(factory, benchmarks=registry).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[ad_id])
    later = ESTIMATION_NOW + timedelta(hours=2)
    assert (await estimation_service(factory, now=later).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())).estimates == ()
    filtered = await search_service(factory, now=later).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(), estimated_spend_max=100)))
    assert filtered.items == []
    async with factory.begin() as session:
        counts = await EstimationRepository(session).cleanup(evaluated_at=later, dry_run=True)
        assert counts.estimates_invalidated == 1
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEstimate).where(AdvertisementMetricEstimate.is_valid.is_(True))) == 2
        await EstimationRepository(session).cleanup(evaluated_at=later, dry_run=False)
        await session.execute(update(AdvertisementMetricEvidence).values(expires_at=later))
    detail = await estimation_service(factory, now=later).get_advertisement_estimation(advertisement_id=ad_id, context=make_metric_context())
    assert detail.source_metrics == () and detail.estimates == ()
    async with factory.begin() as session:
        counts = await EstimationRepository(session).cleanup(evaluated_at=later, dry_run=False)
        assert counts.evidence_deleted == 1
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEstimate)) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("sort_by", ["estimated_spend", "estimated_reach"])
@pytest.mark.parametrize("direction", ["asc", "desc"])
async def test_pg_estimation_filters_sort_nulls_last_and_keyset_context(pg_session_factory, sort_by, direction):
    factory = pg_session_factory
    ad_ids = await seed(factory, [
        make_metric_evidence(impressions_min=value, impressions_max=value * 2) for value in (1000, 1000, 2000, 3000)
    ] + [None])
    await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids)
    service = search_service(factory)
    filters = LocalSearchFilters(estimation_context=make_metric_context())
    all_items = []
    cursor = None
    for _ in range(4):
        page = await service.search(LocalSearchQuery(filters=filters, sort_by=sort_by, sort_direction=direction, page_size=2, cursor=cursor))
        all_items.extend(page.items)
        if not page.has_more:
            break
        assert page.next_cursor
        cursor = page.next_cursor
    assert len(all_items) == len({item.library_id for item in all_items}) == 5
    assert getattr(all_items[-1], sort_by + "_min") is None
    values = [getattr(item, sort_by + "_min") for item in all_items[:-1]]
    assert values == sorted(values, reverse=direction == "desc")
    assert all(item.metric_estimates["spend"]["metric_classification"] == "TOOLNET_ESTIMATED" for item in all_items[:-1])
    filtered = await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(), estimated_spend_min=2, estimated_spend_max=4, estimated_reach_min=250, estimated_reach_max=500)))
    assert len(filtered.items) == 3  # Both min/max compare lower_bound, not a favourable interval endpoint.
    wrong_currency = await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(currency="EUR"), estimated_spend_min=0)))
    assert wrong_currency.items == []
    wrong_geo = await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(metric_scope=make_metric_scope(geographic_scope="region:EU")), estimated_reach_min=0)))
    assert wrong_geo.items == []
    if cursor:
        with pytest.raises(InvalidPaginationError):
            await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(currency="EUR")), sort_by=sort_by, sort_direction=direction, cursor=cursor))


@pytest.mark.asyncio
async def test_pg_decimal_cursor_preserves_micro_units_above_float_precision(pg_session_factory):
    factory = pg_session_factory
    ad_ids = await seed(factory, [make_metric_evidence(impressions_min=999_999_999_999_999_990 + index, impressions_max=999_999_999_999_999_990 + index) for index in range(4)])
    benchmark = make_metric_benchmark(lower_bound=Decimal("0.001"), upper_bound=Decimal("0.001"))
    await estimation_service(factory, benchmarks=BenchmarkRegistry((benchmark,))).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids)
    service = search_service(factory)
    seen = []
    cursor = None
    for _ in range(4):
        page = await service.search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context()), sort_by="estimated_spend", sort_direction="asc", page_size=1, cursor=cursor))
        assert len(page.items) == 1
        seen.append(page.items[0].estimated_spend_min)
        cursor = page.next_cursor
    assert len(set(seen)) == 4 and seen == sorted(seen)
    assert seen[1] - seen[0] == Decimal("0.000001")


@pytest.mark.asyncio
async def test_pg_empty_database_and_empty_id_list_do_not_create_scores(pg_session_factory):
    factory = pg_session_factory
    async with factory.begin() as session:
        assert await session.scalar(text("SELECT current_database()")) == "toolnet_ads_search_test"
        assert (await session.scalar(text("SHOW server_version"))).startswith("17.")
    result = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context())
    assert result.results == () and result.persisted_count == result.evaluated_count == 0
    result = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=[])
    assert result.results == ()
    for sort in ("estimated_spend", "estimated_reach"):
        page = await search_service(factory).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context()), sort_by=sort))
        assert page.items == [] and page.returned_count == 0 and not page.upstream_attempted
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEstimate)) == 0
        assert await session.scalar(select(func.count()).select_from(AdvertisementMetricEvidence)) == 0


@pytest.mark.asyncio
async def test_pg_estimation_benchmark_and_partial_indexes(pg_session_factory, pg_engine):
    factory = pg_session_factory
    ad_ids = await seed(factory, [make_metric_evidence(impressions_min=1000 * (index + 1), impressions_max=2000 * (index + 1)) for index in range(100)])
    query_count = 0

    def count_sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal query_count
        if statement.lstrip().split(None, 1)[0].upper() in {"SELECT", "INSERT", "UPDATE", "WITH"}:
            query_count += 1

    event.listen(pg_engine.sync_engine, "before_cursor_execute", count_sql)
    try:
        small = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids[:5])
        small_count = query_count
        query_count = 0
        started = perf_counter()
        large = await estimation_service(factory).estimate_advertisement_batch(context=make_metric_context(), advertisement_ids=ad_ids)
        elapsed = (perf_counter() - started) * 1000
        large_count = query_count
        query_count = 0
        page = await search_service(factory).search(LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(), estimated_spend_min=1), sort_by="estimated_spend"))
        search_count = query_count
    finally:
        event.remove(pg_engine.sync_engine, "before_cursor_execute", count_sql)
    assert small.evaluated_count == 5 and large.evaluated_count == 100
    assert small_count == large_count == 3
    assert len(page.items) == 20
    assert search_count == 4
    async with factory.begin() as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        plans = []
        for metric in ("spend", "reach"):
            plan = (await session.execute(text(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) SELECT lower_bound FROM advertisement_metric_estimates "
                "WHERE metric_name = :metric AND scope_key = :scope AND source_provider = 'meta_official' "
                "AND is_valid IS TRUE AND estimation_status = 'COMPUTED' AND currency = :currency "
                "ORDER BY lower_bound LIMIT 20"
            ), {"metric": metric, "scope": make_metric_scope().key, "currency": "USD" if metric == "spend" else ""})).scalars().all()
            assert any(f"ix_metric_estimates_{metric}" in line for line in plan)
            plans.append(metric)
    print(f"BENCHMARK_TASK11_PG17 ads=100 small_queries={small_count} batch_queries={large_count} batch_ms={elapsed:.2f} search_queries={search_count} indexes={','.join(plans)}")
