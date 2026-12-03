from datetime import UTC, datetime, timedelta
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
    from backend.app.models import AdvertisementObservation
    from backend.app.services.collector.policy import PublishedDetail

    tx = tx_factory(pg_session_factory)
    policies = make_policy_registry(make_storable_policy(allowed_countries=frozenset({"PL"})))
    collector = CollectorService(settings=make_collector_settings(), policy_registry=policies, session_factory=tx)
    ad = NormalizedAd(provider="toolzerhub", library_id="7621", page_id="5489", eu_total_reach=9)
    await collector.ingest_ads(IngestAdsRequest(ads=[ad], provider=ad.provider, country_code="PL", operation="ad_details_enrichment"))
    async with tx() as session:
        obs = (await session.scalars(select(AdvertisementObservation))).one()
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
