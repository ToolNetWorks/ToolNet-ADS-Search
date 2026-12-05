from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.app.repositories.ad_detail import AdDetailRepository
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.search.local import load_authorized_stored_ad
from tests.fixtures.collector import (
    make_collector_settings,
    make_policy_registry,
    make_storable_policy,
)
from tests.integration import test_database_foundation_postgres as database
from tests.integration.test_estimation_postgres import tx_factory

allow_loopback_postgres = database.allow_loopback_postgres
pg_engine = database.pg_engine
pg_session_factory = database.pg_session_factory


@pytest.mark.asyncio
async def test_detail_lease_is_shared_and_loser_cannot_release_owner(pg_session_factory):
    now = datetime.now(UTC)
    key = f"ad_detail_refresh:test:{uuid4().hex}"
    async with pg_session_factory() as session:
        repo = AdDetailRepository(session)
        assert await repo.claim(key, token=101, now=now)
        assert not await repo.claim(key, token=102, now=now + timedelta(seconds=1))
        await repo.settle(key, token=102, now=now, ttl=0)
        assert not await repo.claim(key, token=103, now=now + timedelta(seconds=2))
        await repo.settle(key, token=101, now=now, ttl=300)
        assert await repo.claim(key, token=104, now=now + timedelta(seconds=301))


@pytest.mark.asyncio
async def test_detail_facts_survive_later_sparse_search_and_feed_history(pg_session_factory):
    now = datetime.now(UTC)
    policies = make_policy_registry(make_storable_policy())
    tx = tx_factory(pg_session_factory)
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    ad = NormalizedAd(provider="toolzerhub", library_id="29359699450323156", page_id="682924088585290",
                      page_name="Webshare", eu_total_reach=78, target_gender="All",
                      target_age_min=18, target_age_max=65, observed_at=now.isoformat())
    await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider="toolzerhub", operation="ad_details_enrichment", cache_state="hit"))
    await collector.ingest_ads(IngestAdsRequest(ads=[NormalizedAd(provider="toolzerhub", library_id=ad.library_id,
                                                               observed_at=(now + timedelta(seconds=1)).isoformat())],
                                              provider="toolzerhub", operation="search"))
    result = await load_authorized_stored_ad(platform="meta", library_id=ad.library_id, policies=policies,
                                            benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert result.eu_total_reach == 78
    assert result.target_gender == "All"
    assert result.ad_variant_count is None
    assert result.global_reach is None
    assert result.details_checked_at is not None
    assert result.reach_history[-1]["reach"] == 78


@pytest.mark.asyncio
async def test_crawl_lazy_enrichment_uses_existing_neon_and_preserves_original_source(pg_session_factory):
    import httpx
    from sqlalchemy import func, select

    from backend.app.models import AdvertisementObservation, AdvertisementSource
    from backend.app.providers.crawl_ads import CrawlAdsProvider
    from backend.app.providers.gateway import GatewayClient
    from backend.app.services.search.crawl_routing import CrawlAdsRouting
    from backend.app.services.search.customer import CustomerSearchService
    from backend.app.services.search.local import LocalSearchService
    from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
    from backend.app.services.search.provider_routing import OfficialFirstRouting
    from backend.app.services.search.service import SearchService
    from tests.unit.test_crawl_ads_provider import document, ready
    from tests.unit.test_provider_routing import StubMeta, make_policy

    now = datetime.now(UTC)
    tx = tx_factory(pg_session_factory)
    crawl_policy = make_storable_policy("crawl_ads", allowed_countries=frozenset({"VN"})).model_copy(
        update={"allow_cdn_media_urls": True})
    policies = make_policy_registry(make_storable_policy(), crawl_policy)
    settings = make_collector_settings(ads_live_requests_enabled=True, crawl_ads_enabled=True,
                                       crawl_ads_api_key="offline-crawl-key")
    collector = CollectorService(settings=settings, policy_registry=policies, session_factory=tx)
    original = NormalizedAd(provider="toolzerhub", library_id="123456789", page_id="987654321",
                            page_name="Original shop", title="Original title", eu_total_reach=5,
                            observed_at=now.isoformat())
    await collector.ingest_ads(IngestAdsRequest(ads=[original], provider="toolzerhub", country_code="VN"))
    async with tx() as session:
        expiry = await session.scalar(select(AdvertisementSource.retention_expires_at))
    requests = []
    payload = document()
    payload["collected_at"] = now.isoformat()

    def handler(request):
        requests.append(request.url.path)
        if request.url.path == "/ready":
            return httpx.Response(200, json=ready())
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json={"success": True, "cache": "miss", "data": None})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        routing = OfficialFirstRouting(StubMeta(), make_policy(), crawl=CrawlAdsRouting(CrawlAdsProvider(settings, http), policies))
        search = SearchService(GatewayClient(settings, client=http), routing=routing)
        local = LocalSearchService(settings=settings, policy_registry=policies, session_factory=tx)
        subscriptions = SimpleNamespace(consume_customer_quota=AsyncMock(return_value=SimpleNamespace(duplicate_replayed=False)))
        service = CustomerSearchService(LocalFirstSearchOrchestrator(local_service=local, search_service=search,
            collector_service=collector), subscriptions, SimpleNamespace(check_and_consume=AsyncMock(return_value=SimpleNamespace(allowed=True))))
        actor = SimpleNamespace(user_id=uuid4())
        result = await service.enrich_ad_detail(actor, library_id=original.library_id, idempotency_key="crawl")
        assert result.enrichment_status == "succeeded_details" and result.crawl_ads_requests_made == 1
        assert result.ad.title == "Original title" and result.ad.eu_total_reach == 5
        assert result.ad.uk_total_reach == 7 and result.ad.media and result.ad.creative_variants
        assert result.ad.cta_text == "Shop now" and result.ad.page_id == original.page_id
        assert result.ad.field_sources["uk_total_reach"] == "crawl_ads"
        count = len(requests)
        again = await service.enrich_ad_detail(actor, library_id=original.library_id, idempotency_key="reopen")
        assert again.enrichment_attempted is False and len(requests) == count
    async with tx() as session:
        assert await session.scalar(select(AdvertisementSource.retention_expires_at).where(AdvertisementSource.provider == "toolzerhub")) == expiry
        assert await session.scalar(select(func.count()).select_from(AdvertisementObservation).where(AdvertisementObservation.provider == "crawl_ads")) == 1


@pytest.mark.asyncio
async def test_search_cannot_attach_another_pages_details_to_same_library_id(pg_session_factory):
    policies = make_policy_registry(make_storable_policy())
    tx = tx_factory(pg_session_factory)
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    ad = NormalizedAd(provider="toolzerhub", library_id="2123444555", page_id="345",
                      title="Original detail", uk_total_reach=0, creative_count=3)
    await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=ad.provider, operation="ad_details_enrichment"))
    conflict = ad.model_copy(update={"page_id": "678", "title": "Incorrect page", "uk_total_reach": 500})
    result = await collector.ingest_ads(IngestAdsRequest(ads=[conflict], provider=ad.provider, operation="search"))
    assert result.counts.records_failed == 1
    assert result.counts.observations_inserted == 0
    stored = await load_authorized_stored_ad(platform="meta", library_id=ad.library_id, policies=policies,
                                             benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert (stored.page_id, stored.title, stored.uk_total_reach, stored.creative_count) == ("345", "Original detail", 0, 3)


@pytest.mark.asyncio
async def test_publication_displays_only_bound_observation_and_identity(pg_session_factory):
    from sqlalchemy import select

    from backend.app.core.exceptions import NotFoundError
    from backend.app.models import Advertisement, AdvertisementObservation
    from backend.app.services.collector.policy import PublishedDetail

    tx = tx_factory(pg_session_factory)
    policies = make_policy_registry(make_storable_policy(allowed_countries=frozenset({"PL"})))
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    ad = NormalizedAd(provider="toolzerhub", library_id="7621", page_id="5489", eu_total_reach=9)
    await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=ad.provider, country_code="PL", operation="ad_details_enrichment"))
    async with tx() as session:
        obs = (await session.scalars(select(AdvertisementObservation).join(Advertisement).where(Advertisement.library_id == ad.library_id))).one()
    await collector.ingest_ads(IngestAdsRequest(ads=[ad.model_copy(update={"eu_total_reach": 88, "title": "Other snapshot"})],
                                               provider=ad.provider, country_code="PL", operation="search"))
    publication = PublishedDetail(platform="meta", country="PL", page_id=ad.page_id, library_id=ad.library_id, observation_id=obs.id)
    base = make_storable_policy(allowed_countries=frozenset({"VN"}))

    async def read(grant):
        registry = make_policy_registry(base.model_copy(update={"published_details": (grant,)}))
        return await load_authorized_stored_ad(platform="meta", library_id=ad.library_id, policies=registry,
                                                benchmarks=BenchmarkRegistry(), session_factory=tx)

    shown = await read(publication)
    assert shown.eu_total_reach == 9 and shown.title is None
    for mismatch in ({"country": "GB"}, {"page_id": "123"}, {"observation_id": uuid4()}, {"library_id": "123"}):
        with pytest.raises(NotFoundError):
            await read(publication.model_copy(update=mismatch))


@pytest.mark.asyncio
@pytest.mark.parametrize("cache_hit", [True, False])
async def test_meta_enrichment_persists_only_supplemental_fields_and_reuses_neon(pg_session_factory, cache_hit):
    import httpx
    from sqlalchemy import select

    from backend.app.models import AdvertisementSource
    from backend.app.providers.gateway import GatewayClient
    from backend.app.services.search.customer import CustomerSearchService
    from backend.app.services.search.local import LocalSearchService
    from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
    from backend.app.services.search.service import SearchService

    now = datetime.now(UTC)
    tx = tx_factory(pg_session_factory)
    policies = make_policy_registry(make_storable_policy("meta_official", retention_period_days=1), make_storable_policy())
    settings = make_collector_settings(ads_live_requests_enabled=True)
    collector = CollectorService(settings=settings, policy_registry=policies, session_factory=tx)
    primary = NormalizedAd(provider="meta_official", library_id="7123456", page_id="91234", title="Official shirt",
                           eu_total_reach=17, observed_at=now.isoformat())
    await collector.ingest_ads(IngestAdsRequest(ads=[primary], provider=primary.provider, country_code="PL"))
    async with tx() as session:
        original_expiry = await session.scalar(select(AdvertisementSource.retention_expires_at).where(AdvertisementSource.provider == "meta_official"))
    supplemental = NormalizedAd(provider="toolzerhub", library_id=primary.library_id, page_id=primary.page_id,
        title="Different gateway title", eu_total_reach=999, cta_text="Buy now", landing_url="https://shop.example/shirt",
        creative_variants=[{"title": "Blue shirt"}], page_avatar_url="https://cdn.example/page.jpg", page_likes=0,
        observed_at=now.isoformat(), media=[{"type": "video", "url": "https://cdn.example/ad.mp4", "thumbnail_url": "https://cdn.example/thumb.jpg"}])
    requests = []

    def handler(request):
        import json

        body = json.loads(request.content)
        assert body["provider"] == "toolzerhub"
        assert body["library_id"] == primary.library_id and body["page_id"] == primary.page_id
        requests.append(body)
        if body.get("cache_only") and not cache_hit:
            return httpx.Response(200, json={"success": True, "cache": "miss", "data": None})
        return httpx.Response(200, json={"success": True, "provider": "toolzerhub", "cache": "hit" if cache_hit else "miss",
                                       "data": supplemental.model_dump(mode="json")})

    search = SearchService(GatewayClient(settings, httpx.MockTransport(handler)))
    local = LocalSearchService(settings=settings, policy_registry=policies, session_factory=tx)
    subscriptions = SimpleNamespace(consume_customer_quota=AsyncMock(return_value=SimpleNamespace(duplicate_replayed=False)))
    service = CustomerSearchService(LocalFirstSearchOrchestrator(local_service=local, search_service=search, collector_service=collector),
                                   subscriptions, SimpleNamespace(check_and_consume=AsyncMock(return_value=SimpleNamespace(allowed=True))))
    response = await service.enrich_ad_detail(SimpleNamespace(user_id=uuid4()), library_id=primary.library_id, idempotency_key="detail")
    assert response.enrichment_status == "succeeded_details"
    assert len(requests) == (1 if cache_hit else 2)
    assert subscriptions.consume_customer_quota.await_count == (0 if cache_hit else 2)
    stored = await load_authorized_stored_ad(platform="meta", library_id=primary.library_id, policies=policies,
                                            benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert stored.title == "Official shirt" and stored.eu_total_reach == 17
    assert stored.landing_url == supplemental.landing_url and stored.cta_text == "Buy now"
    assert stored.page_likes == 0 and stored.creative_variants == supplemental.creative_variants
    assert stored.media[0].thumbnail_url == "https://cdn.example/thumb.jpg"
    assert stored.field_sources["eu_total_reach"] == "meta_official"
    again = await service.enrich_ad_detail(SimpleNamespace(user_id=uuid4()), library_id=primary.library_id, idempotency_key="other-user")
    assert not again.enrichment_attempted and len(requests) == (1 if cache_hit else 2)
    async with tx() as session:
        expiry = await session.scalar(select(AdvertisementSource.retention_expires_at).where(AdvertisementSource.provider == "meta_official"))
        assert expiry == original_expiry


@pytest.mark.asyncio
@pytest.mark.parametrize("attested", [True, False])
async def test_reopening_gateway_cache_does_not_extend_source_retention(pg_session_factory, attested):
    from sqlalchemy import select

    from backend.app.models import Advertisement, AdvertisementSource

    now = datetime.now(UTC)
    tx = tx_factory(pg_session_factory)
    policies = make_policy_registry(make_storable_policy(retention_period_days=1))
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    ad = NormalizedAd(provider="toolzerhub", library_id="123788", page_id="12789", observed_at=now.isoformat() if attested else None, title="Source title")
    for hours in (0, 4):
        await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=ad.provider, operation="ad_details_enrichment",
            cache_state="hit", response_received_at=now + timedelta(hours=hours)))
    async with tx() as session:
        assert await session.scalar(select(AdvertisementSource.retention_expires_at).join(Advertisement).where(
            Advertisement.library_id == ad.library_id,
        )) == now + timedelta(days=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("expired_provider", ["meta_official", "toolzerhub"])
async def test_retention_purges_expired_source_without_deleting_valid_source_or_usage(pg_session_factory, expired_provider):
    from sqlalchemy import func, select

    from backend.app.models import (
        Advertisement,
        AdvertisementObservation,
        AdvertisementSource,
    )
    from backend.app.models.subscription import UsageLedgerEntryRow
    from backend.app.services.collector.retention import (
        RetentionCleanupRequest,
        RetentionService,
    )

    now = datetime.now(UTC)
    tx = tx_factory(pg_session_factory)
    policies = make_policy_registry(*(make_storable_policy(provider, retention_period_days=1 if provider == expired_provider else 30)
                                     for provider in ("meta_official", "toolzerhub")))
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    primary = NormalizedAd(provider="meta_official", library_id="135789", page_id="2468", title="Official", page_name="Official page", observed_at=now.isoformat())
    valid = primary.model_copy(update={"provider": "toolzerhub", "title": "Gateway", "page_name": "Gateway page",
                                       "cta_text": "Buy now", "landing_url": "https://shop.example.com/product"})
    surviving_provider = "toolzerhub" if expired_provider == "meta_official" else "meta_official"
    expected_title = "Gateway" if surviving_provider == "toolzerhub" else "Official"
    for ad in (primary, valid):
        await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=ad.provider))
    async with tx() as session:
        ad_id = await session.scalar(select(Advertisement.id).where(Advertisement.library_id == primary.library_id))
        usage_before = await session.scalar(select(func.count()).select_from(UsageLedgerEntryRow))
    cleanup = RetentionService(settings=make_collector_settings(ads_retention_cleanup_enabled=True), policy_registry=policies,
                               session_factory=tx, clock=lambda: now + timedelta(days=2))
    preview = await cleanup.run_cleanup()
    assert preview.mixed_source_ads_quarantined == 0 and preview.mixed_source_ads_rebuilt == 1
    async with tx() as session:
        assert await session.scalar(select(func.count()).select_from(AdvertisementObservation).where(AdvertisementObservation.advertisement_id == ad_id)) == 2
    report = await cleanup.run_cleanup(RetentionCleanupRequest(dry_run=False))
    assert report.ads_deleted == 0 and report.observations_deleted == 1
    assert report.mixed_source_ads_rebuilt == 1 and report.expired_sources_deleted == 1
    async with tx() as session:
        assert await session.scalar(select(Advertisement.id).where(Advertisement.id == ad_id)) == ad_id
        assert (await session.scalars(select(AdvertisementObservation.provider).where(AdvertisementObservation.advertisement_id == ad_id))).all() == [surviving_provider]
        assert await session.scalar(select(AdvertisementSource.permission_status).where(AdvertisementSource.provider == surviving_provider,
                                    AdvertisementSource.advertisement_id == ad_id)) == "mock_verified"
        assert await session.scalar(select(func.count()).select_from(UsageLedgerEntryRow)) == usage_before
        assert await session.scalar(select(Advertisement.title).where(Advertisement.id == ad_id)) == expected_title
    visible = await load_authorized_stored_ad(platform="meta", library_id=primary.library_id, policies=policies,
                                             benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert visible.title == expected_title and visible.providers == [surviving_provider]
    assert visible.page_name == expected_title + " page"
    assert visible.cta_text == ("Buy now" if surviving_provider == "toolzerhub" else None)
    assert visible.landing_url == ("https://shop.example.com/product" if surviving_provider == "toolzerhub" else None)
    if surviving_provider == "meta_official":
        assert not visible.verified_domains
    repeated = await cleanup.run_cleanup(RetentionCleanupRequest(dry_run=False))
    assert repeated.observations_deleted == 0 and repeated.ads_deleted == 0


@pytest.mark.asyncio
async def test_concurrent_detail_claims_across_connections_have_one_owner(pg_engine):
    import asyncio

    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession

    from backend.app.models.user import ApiRateLimitBucket

    key = f"ad_detail_refresh:concurrency:{uuid4().hex}"
    now = datetime.now(UTC)

    async def claim(token):
        async with pg_engine.begin() as connection, AsyncSession(connection) as session:
            return await AdDetailRepository(session).claim(key, token=token, now=now)

    try:
        results = await asyncio.gather(*(claim(token) for token in range(1, 13)))
        assert sum(results) == 1
    finally:
        async with pg_engine.begin() as connection:
            await connection.execute(delete(ApiRateLimitBucket).where(ApiRateLimitBucket.scope_key == key))


@pytest.mark.asyncio
async def test_fresh_source_does_not_renew_previous_metric_observation(pg_session_factory):
    now = datetime.now(UTC)
    policy = make_storable_policy(retention_period_days=1)
    policies = make_policy_registry(policy)
    tx = tx_factory(pg_session_factory)
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    for stamp, fields in [(now - timedelta(days=2), {"eu_total_reach": 17, "spend_text": "EUR 15"}),
                          (now, {"title": "Current observation"})]:
        ad = NormalizedAd(provider=policy.provider, library_id="4739201", page_id="99231",
                          observed_at=stamp.isoformat(), **fields)
        await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=policy.provider, operation="search"))
    result = await load_authorized_stored_ad(platform="meta", library_id=ad.library_id, policies=policies,
                                            benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert result.title == "Current observation"
    assert result.spend_min is None and result.eu_total_reach is None and not result.reach_history


@pytest.mark.asyncio
async def test_parallel_metric_for_existing_ad_is_persisted_only_for_its_source(pg_session_factory):
    from sqlalchemy import select

    from backend.app.models import AdvertisementSource
    from backend.app.services.search.local import LocalSearchService
    from backend.app.services.search.local_schemas import LocalFirstSearchRequest
    from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
    from backend.app.services.search.parallel import ParallelSearchService
    from tests.fixtures.local_search import (
        make_granted_upstream_access,
        make_local_query,
    )
    from tests.unit.test_parallel_search import FakeMeta

    now = datetime.now(UTC)
    tx = tx_factory(pg_session_factory)
    gateway = make_storable_policy("toolzerhub", retention_period_days=30)
    meta = make_storable_policy("meta_official", retention_period_days=1, allowed_countries=frozenset({"PL"}))
    policies = make_policy_registry(gateway, meta)
    settings = make_collector_settings(ads_live_requests_enabled=True)
    collector = CollectorService(settings=settings, policy_registry=policies, session_factory=tx)
    original = NormalizedAd(provider=gateway.provider, library_id="4739202", page_id="99231",
                            observed_at=(now-timedelta(hours=2)).isoformat(), title="Cotton shirt", eu_total_reach=21)
    await collector.ingest_ads(IngestAdsRequest(ads=[original], provider=gateway.provider, country_code="PL"))
    stamp = now - timedelta(hours=1)
    official = NormalizedAd(provider=meta.provider, library_id=original.library_id, page_id=original.page_id,
                            observed_at=stamp.isoformat(), uk_total_reach=0)
    local = LocalSearchService(settings=settings, policy_registry=policies, session_factory=tx)
    request = LocalFirstSearchRequest(query=make_local_query("Cotton shirt", country="PL"), execution_mode="refresh",
                                      upstream_access=make_granted_upstream_access(), idempotency_key="regional-metrics")
    before = await local.search(request.query)
    assert before.items[0].advertisement_id and before.items[0].uk_total_reach is None
    parallel = ParallelSearchService(settings=settings, local_service=local, policies=policies,
                                     meta_client=FakeMeta({None: ([official], None)}))
    orchestrator = LocalFirstSearchOrchestrator(local_service=local, search_service=AsyncMock(),
        collector_service=collector, policy_registry=policies, source_policy=meta, parallel_search=parallel)
    result = await orchestrator.search(request, local_result=before)
    assert result.items[0].uk_total_reach == 0
    stored = await load_authorized_stored_ad(platform="meta", library_id=original.library_id, policies=policies,
                                            benchmarks=BenchmarkRegistry(), session_factory=tx)
    assert (stored.eu_total_reach, stored.uk_total_reach, stored.vn_total_reach) == (21, 0, None)
    assert stored.field_sources["eu_total_reach"] == gateway.provider
    assert stored.field_sources["uk_total_reach"] == meta.provider
    async with tx() as session:
        expiries = dict((await session.execute(select(AdvertisementSource.provider, AdvertisementSource.retention_expires_at)
                       .where(AdvertisementSource.advertisement_id == before.items[0].advertisement_id))).all())
    assert expiries[meta.provider] == stamp + timedelta(days=1)
    assert expiries[gateway.provider] == now - timedelta(hours=2) + timedelta(days=30)
