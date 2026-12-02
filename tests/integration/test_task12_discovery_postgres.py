"""TASK 12 behavior and aggregation checks on rollback-isolated local PostgreSQL 17."""

from datetime import timedelta

import pytest
from sqlalchemy import update

from backend.app.models import AdvertisementSource
from backend.app.services.discovery import WinningProductService
from backend.app.services.matching.schemas import ProductProfile
from backend.app.services.search.local_schemas import LocalSearchQuery
from tests.fixtures.estimation import ESTIMATION_NOW
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import (
    search_service,
    seed,
    tx_factory,
)

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


@pytest.mark.asyncio
async def test_pg_verified_product_groups_are_distinct_from_creative_or_caption_groups(pg_session_factory):
    factory = pg_session_factory
    ad_ids = await seed(factory, [None, None, None], provider="toolzerhub")
    service = WinningProductService(local_search_service=search_service(factory, now=ESTIMATION_NOW),
        session_factory=tx_factory(factory), clock=lambda: ESTIMATION_NOW)
    shared = ProductProfile(name="Lamp A", brand="Brand", model="A-1", category="lighting",
        evidence_reference="caller-verified-product-attributes")
    distinct = ProductProfile(name="Lamp B", brand="Brand", model="B-2", category="lighting",
        evidence_reference="caller-verified-product-attributes")
    assert await service.record_verified_profile(advertisement_id=ad_ids[0], source_provider="toolzerhub",
        profile=shared, verification_reference="verified:fixture:shared", verified=True) == await service.record_verified_profile(
            advertisement_id=ad_ids[1], source_provider="toolzerhub", profile=shared,
            verification_reference="verified:fixture:shared", verified=True)
    await service.record_verified_profile(advertisement_id=ad_ids[2], source_provider="toolzerhub",
        profile=distinct, verification_reference="verified:fixture:distinct", verified=True)

    page = await service.discover(LocalSearchQuery(page_size=20))
    assert page.data_source == "local" and page.returned_count == 2
    grouped = next(item for item in page.items if item.profile.model == "a-1")
    assert grouped.observed_ads == 2
    assert grouped.product_group_id != next(item.product_group_id for item in page.items if item.profile.model == "b-2")
    assert len(grouped.representative_ads) == 2
    assert len(grouped.analytics.metric_values()) + 1 == 15
    assert grouped.analytics.budget_projection.projected_budget.status == "INSUFFICIENT_DATA"
    assert grouped.growth_history["interpolated"] is False
    assert grouped.growth_history["points"]
    assert grouped.data_coverage == "partial"
    assert "verified_product_attributes" in {reason.code for reason in grouped.ranking_reasons}

    with pytest.raises(ValueError):
        await service.record_verified_profile(advertisement_id=ad_ids[0], source_provider="toolzerhub",
            profile=shared, verification_reference="verified:fixture:forged", verified=False)


@pytest.mark.asyncio
async def test_pg_product_evidence_expiry_and_source_revocation_withhold_groups(pg_session_factory):
    factory = pg_session_factory
    [ad_id] = await seed(factory, [None], provider="toolzerhub")
    service = WinningProductService(local_search_service=search_service(factory, now=ESTIMATION_NOW),
        session_factory=tx_factory(factory), clock=lambda: ESTIMATION_NOW)
    profile = ProductProfile(name="Lamp", brand="Brand", model="L-1", category="lighting",
        evidence_reference="caller-verified-product-attributes")
    await service.record_verified_profile(advertisement_id=ad_id, source_provider="toolzerhub", profile=profile,
        verification_reference="verified:fixture:expiry", verified=True,
        expires_at=ESTIMATION_NOW + timedelta(hours=1))
    assert (await service.discover()).returned_count == 1

    later_search = search_service(factory, now=ESTIMATION_NOW + timedelta(hours=2))
    expired = WinningProductService(local_search_service=later_search, session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW + timedelta(hours=2))
    assert (await expired.discover()).items == []
    async with factory.begin() as session:
        await session.execute(update(AdvertisementSource).where(AdvertisementSource.advertisement_id == ad_id)
            .values(permission_status="revoked"))
    assert (await service.discover()).items == []
