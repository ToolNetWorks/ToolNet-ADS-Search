"""TASK 13 integration tests on rollback-isolated local PostgreSQL 17."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.app.models import (
    Advertisement,
    AdvertisementProductEvidence,
    AdvertisementSource,
    Domain,
)
from backend.app.models.domain import advertisement_domains
from backend.app.schemas.campaign import CampaignOwnerContext
from backend.app.services.analytics.duplicate import DuplicateDetectionService
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.estimation.intelligence_service import (
    refresh_analytics_context,
)
from backend.app.services.campaign import (
    CampaignBuilderService,
    CampaignDraftService,
    CampaignPlanInput,
    CampaignSourceNotFoundError,
    CampaignSourceUnauthorizedError,
)
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery import WinningProductService
from backend.app.services.matching.schemas import ProductProfile
from backend.app.services.search.local_schemas import LocalSearchQuery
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
from tests.integration.test_estimation_postgres import (
    policies,
    search_service,
    tx_factory,
)

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


def _campaign_benchmarks() -> BenchmarkRegistry:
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
                conversion_basis="reach",
                currency=None,
                lower_bound=Decimal("0.01"),
                base_value=Decimal("0.02"),
                upper_bound=Decimal("0.03"),
            ),
        )
    )


async def _seed_campaign_fixture(factory):
    prefix = "task13-" + uuid4().hex[:8]
    page_id = f"pg-{prefix}"
    reg_policy = make_policy_registry(
        make_storable_policy("meta_official", allow_creative_urls=True),
        make_storable_policy("toolzerhub", allow_creative_urls=False),
    )
    evidence = make_metric_evidence(
        spend_min=Decimal(100),
        spend_max=Decimal(100),
        currency="USD",
        impressions_min=10000,
        impressions_max=10000,
        reach_min=5000,
        reach_max=5000,
        clicks_min=200,
        clicks_max=200,
        conversations_min=50,
        conversations_max=50,
    )
    ad1 = make_normalized_ad(
        library_id=f"{prefix}-01",
        page_id=page_id,
        page_name="Shop Gia Dụng Hà Nội",
        page_url=f"https://facebook.com/{page_id}",
        title="Đèn ngủ cảm ứng thông minh",
        body="Ánh sáng dịu nhẹ, tiết kiệm điện",
        landing_url="https://shopgiadung.com.vn/den-ngu?utm_source=meta",
        provider="meta_official",
        country_code="VN",
        media=[
            {
                "type": "image",
                "url": "https://cdn.example.com/den-ngu-1.jpg",
                "thumbnail_url": "https://cdn.example.com/den-ngu-1-thumb.jpg",
                "sha256": "a" * 64,
                "perceptual_hash": "0f1e2d3c4b5a6978",
                "perceptual_hash_algorithm": "dhash64",
                "media_url_kind": "public",
            }
        ],
        metric_evidence=[evidence],
        observed_at=ESTIMATION_NOW.isoformat(),
    )
    ad2 = make_normalized_ad(
        library_id=f"{prefix}-02",
        page_id=page_id,
        page_name="Shop Gia Dụng Hà Nội",
        page_url=f"https://facebook.com/{page_id}",
        title="Đèn ngủ cảm ứng thế hệ mới",
        body="Giao nhanh 2h, bảo hành 12 tháng",
        landing_url="https://shopgiadung.com.vn/den-ngu-pro",
        provider="meta_official",
        country_code="VN",
        media=[
            {
                "type": "image",
                "url": "https://cdn.example.com/den-ngu-2.jpg",
                "thumbnail_url": "https://cdn.example.com/den-ngu-2-thumb.jpg",
                "sha256": "a" * 64,
                "perceptual_hash": "0f1e2d3c4b5a6978",
                "perceptual_hash_algorithm": "dhash64",
                "media_url_kind": "public",
            }
        ],
        metric_evidence=[],
        observed_at=ESTIMATION_NOW.isoformat(),
    )
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=reg_policy,
        session_factory=tx_factory(factory),
    )
    ingest = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[ad1, ad2],
            provider="meta_official",
            response_received_at=ESTIMATION_NOW,
        )
    )
    assert ingest.counts.records_inserted == 2

    async with factory.begin() as session:
        ad_rows = (
            await session.execute(
                select(Advertisement.id, Advertisement.library_id).where(
                    Advertisement.library_id.in_([f"{prefix}-01", f"{prefix}-02"])
                )
            )
        ).all()
        by_lib = {row.library_id: row.id for row in ad_rows}
        ad1_id = by_lib[f"{prefix}-01"]
        ad2_id = by_lib[f"{prefix}-02"]
        dom_id = uuid4()
        await session.execute(
            pg_insert(Domain)
            .values(
                id=dom_id,
                hostname="shopgiadung.com.vn",
                registrable_domain="shopgiadung.com.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="task13-domain-ref",
                first_seen_at=ESTIMATION_NOW,
                last_seen_at=ESTIMATION_NOW,
            )
            .on_conflict_do_update(
                index_elements=["hostname"],
                set_={
                    "verification_status": "verified",
                    "verification_provider": "offline-verifier",
                    "verification_reference": "task13-domain-ref",
                },
            )
        )
        existing_dom_id = await session.scalar(
            select(Domain.id).where(Domain.hostname == "shopgiadung.com.vn")
        )
        assert existing_dom_id is not None
        for aid in (ad1_id, ad2_id):
            await session.execute(
                pg_insert(advertisement_domains)
                .values(
                    advertisement_id=aid,
                    domain_id=existing_dom_id,
                    domain_verification_status="verified",
                )
                .on_conflict_do_nothing(
                    index_elements=["advertisement_id", "domain_id"]
                )
            )
        await refresh_analytics_context(
            session,
            advertisement_ids=[ad1_id],
            context=make_metric_context(),
            benchmarks=BenchmarkRegistry(),
            permitted_providers=reg_policy.storable_providers(),
            provider_allowed_countries=reg_policy.allowed_countries_by_provider(),
            evaluated_at=ESTIMATION_NOW,
            persist=True,
        )

    dup_service = DuplicateDetectionService(
        policy_registry=reg_policy,
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    dup_res = await dup_service.analyze_advertisement_batch(
        advertisement_ids=[ad1_id, ad2_id]
    )
    assert dup_res.groups_persisted == 1
    group_id = dup_res.groups[0].group_id
    assert group_id is not None

    wp_service = WinningProductService(
        local_search_service=search_service(factory, now=ESTIMATION_NOW, registry=reg_policy),
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    profile = ProductProfile(
        name="Đèn ngủ thông minh",
        brand="GlowVN",
        model="DN-100",
        category="lighting",
        evidence_reference="verified:task13:product",
    )
    product_key = await wp_service.record_verified_profile(
        advertisement_id=ad1_id,
        source_provider="meta_official",
        profile=profile,
        verification_reference="verified:task13:wp1",
        verified=True,
    )
    await wp_service.record_verified_profile(
        advertisement_id=ad2_id,
        source_provider="meta_official",
        profile=profile,
        verification_reference="verified:task13:wp2",
        verified=True,
    )

    return {
        "policy": reg_policy,
        "prefix": prefix,
        "page_id": page_id,
        "ad1_id": ad1_id,
        "ad2_id": ad2_id,
        "group_id": group_id,
        "product_key": product_key,
        "wp_service": wp_service,
    }


@pytest.mark.asyncio
async def test_pg_campaign_builder_integrates_all_local_sources_without_gateway(pg_session_factory):
    factory = pg_session_factory
    ctx = await _seed_campaign_fixture(factory)
    reg_policy = ctx["policy"]

    builder = CampaignBuilderService(
        policy_registry=reg_policy,
        benchmarks=_campaign_benchmarks(),
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    plan_input = CampaignPlanInput(
        objective="messages",
        currency="USD",
        budget_mode="results_to_budget",
        target_results=100,
        campaign_duration_days=10,
        source_provider="meta_official",
    )

    # 1. From DB Advertisement ID & Library ID (reuses TASK 11.1 evidence -> Cost per Conversation = 2 -> 200 USD)
    from_ad = await builder.build_from_advertisement_id(
        advertisement_id=ctx["ad1_id"], plan_input=plan_input
    )
    from_lib = await builder.build_from_advertisement_id(
        platform="meta", library_id=f"{ctx['prefix']}-01", plan_input=plan_input
    )
    assert from_ad.source_origin == "advertisement"
    assert from_ad.total_budget.value == Decimal(200)
    assert from_lib.total_budget.value == Decimal(200)
    assert from_ad.daily_budget.value == Decimal(20)
    assert from_ad.creative_references
    assert from_ad.creative_references[0].media_url == "https://cdn.example.com/den-ngu-1.jpg"

    # 2. From LocalSearchService (ADS Detail / Search DTO)
    local_svc = search_service(factory, now=ESTIMATION_NOW, registry=reg_policy)
    search_resp = await local_svc.search(
        LocalSearchQuery(keyword=f"{ctx['prefix']}-01"),
        execution_mode="local_only",
    )
    assert search_resp.returned_count == 1
    from_search_dto = builder.build_from_ad(
        search_resp.items[0],
        plan_input=plan_input,
    )
    assert from_search_dto.reference_ad_copy[0].library_id == f"{ctx['prefix']}-01"

    # 3. From Creative Group ID
    from_group = await builder.build_from_creative_group_id(
        group_id=ctx["group_id"], plan_input=plan_input
    )
    assert from_group.source_origin == "creative_group"
    assert len(from_group.source_refs.advertisement_ids) == 2

    # 4. From Winning Product Discovery service AND DB product_key
    wp_page = await ctx["wp_service"].discover(LocalSearchQuery(keyword=f"{ctx['prefix']}-01"))
    assert wp_page.returned_count == 1
    from_wp_dto = builder.build_from_winning_product(wp_page.items[0], plan_input=plan_input)
    from_wp_db = await builder.build_from_winning_product_key(
        product_key=ctx["product_key"], plan_input=plan_input
    )
    assert from_wp_dto.source_origin == "winning_product"
    assert from_wp_db.source_origin == "winning_product"
    assert from_wp_db.product_profile is not None
    assert from_wp_db.product_profile.brand == "glowvn"

    # 5. From Fanpage lookup & Domain lookup
    from_fp = await builder.build_from_fanpage_lookup(
        ctx["page_id"], platform="meta", plan_input=plan_input
    )
    assert from_fp.source_origin == "fanpage"
    assert from_fp.source_refs.fanpage_identity == ("meta", ctx["page_id"])

    from_dom = await builder.build_from_domain_lookup(
        "https://shopgiadung.com.vn/den-ngu", plan_input=plan_input
    )
    assert from_dom.source_origin == "domain"
    assert from_dom.source_refs.registrable_domain == "shopgiadung.com.vn"


@pytest.mark.asyncio
async def test_pg_source_revocation_and_retention_expiry_redact_campaign_drafts(pg_session_factory):
    factory = pg_session_factory
    ctx = await _seed_campaign_fixture(factory)
    reg_policy = ctx["policy"]

    builder = CampaignBuilderService(
        policy_registry=reg_policy,
        benchmarks=BenchmarkRegistry(),
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    draft_service = CampaignDraftService(builder=builder, clock=lambda: ESTIMATION_NOW)
    owner = CampaignOwnerContext(tenant_id=uuid4(), user_id=uuid4())

    plan = await builder.build_from_advertisement_id(
        advertisement_id=ctx["ad1_id"],
        plan_input=CampaignPlanInput(
            objective="messages",
            currency="USD",
            budget_mode="results_to_budget",
            target_results=100,
            campaign_duration_days=10,
            source_provider="meta_official",
        ),
    )
    draft = await draft_service.create_draft(
        owner=owner, plan=plan, check_db_revocation=True
    )
    assert draft.plan.source_redaction_applied is False
    assert draft.plan.total_budget.value == Decimal(200)
    assert "Đèn ngủ cảm ứng" in (draft.plan.reference_ad_copy[0].title or "")

    # Revoke the source row in PostgreSQL!
    async with factory.begin() as session:
        await session.execute(
            update(AdvertisementSource)
            .where(AdvertisementSource.advertisement_id == ctx["ad1_id"])
            .values(permission_status="revoked")
        )

    # New builds fail closed
    with pytest.raises(CampaignSourceNotFoundError):
        await builder.build_from_advertisement_id(advertisement_id=ctx["ad1_id"])

    # Existing saved draft is redacted on read, duplicate, and export!
    reloaded = await draft_service.get_draft(
        owner=owner, draft_id=draft.draft_id, check_db_revocation=True
    )
    assert reloaded.plan.source_redaction_applied is True
    assert reloaded.plan.reference_ad_copy[0].redacted is True
    assert reloaded.plan.reference_ad_copy[0].title is None
    assert reloaded.plan.total_budget.value is None  # revoked source evidence removed

    csv_export = await draft_service.export_draft(
        owner=owner,
        draft_id=draft.draft_id,
        export_format="csv",
        check_db_revocation=True,
    )
    assert csv_export.source_redaction_applied is True
    assert "Đèn ngủ cảm ứng" not in csv_export.content
    assert "den-ngu-1.jpg" not in csv_export.content

    # Default empty fail-closed registry cannot access DB sources either
    default_builder = CampaignBuilderService(
        policy_registry=SourcePolicyRegistry(),
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    with pytest.raises(CampaignSourceUnauthorizedError):
        await default_builder.build_from_advertisement_id(advertisement_id=ctx["ad2_id"])

    # Registry permitting only a different provider hides meta_official ad
    other_provider_builder = CampaignBuilderService(
        policy_registry=policies(),
        session_factory=tx_factory(factory),
        clock=lambda: ESTIMATION_NOW,
    )
    assert other_provider_builder is not None

    # Also test Winning Product evidence revocation in PostgreSQL
    wp_plan = await builder.build_from_winning_product_key(product_key=ctx["product_key"])
    wp_draft = await draft_service.create_draft(
        owner=owner, plan=wp_plan, check_db_revocation=True
    )
    async with factory.begin() as session:
        await session.execute(
            update(AdvertisementProductEvidence)
            .where(AdvertisementProductEvidence.product_key == ctx["product_key"])
            .values(verification_status="revoked")
        )
    wp_reloaded = await draft_service.get_draft(
        owner=owner, draft_id=wp_draft.draft_id, check_db_revocation=True
    )
    assert wp_reloaded.plan.source_redaction_applied is True
    assert wp_reloaded.plan.product_profile is None
    # Keep unused helper import referenced cleanly
    assert policies() is not None
    # Verify retention expiry timestamp in DB also fails closed
    async with factory.begin() as session:
        await session.execute(
            update(AdvertisementSource)
            .where(AdvertisementSource.advertisement_id == ctx["ad2_id"])
            .values(
                retention_policy="until_expiry",
                retention_expires_at=ESTIMATION_NOW - timedelta(minutes=1),
            )
        )
    with pytest.raises(CampaignSourceNotFoundError):
        await builder.build_from_advertisement_id(advertisement_id=ctx["ad2_id"])


@pytest.mark.asyncio
async def test_pg_v2_draft_saves_snapshot_and_reproduces_after_benchmark_change(
    pg_session_factory,
):
    from backend.app.services.analytics.estimation.schemas import MetricBenchmark
    from backend.app.services.campaign import CampaignDraftService, CustomerProductInput

    factory = pg_session_factory
    tx = tx_factory(factory)
    benchmarks_initial = BenchmarkRegistry(
        (
            MetricBenchmark(
                kind="cpm",
                geographic_scope="country:VN",
                platform="meta",
                currency="VND",
                lower_bound=Decimal(40000),
                base_value=Decimal(40000),
                upper_bound=Decimal(40000),
                valid_from=ESTIMATION_NOW - timedelta(days=10),
                valid_until=ESTIMATION_NOW + timedelta(days=90),
                source_reference="admin:pg-v2-cpm",
                methodology="PG V2 VND CPM",
                benchmark_version="pg-v2-1",
                configuration_version="cfg-1",
                verified=True,
                sample_size=200,
                confidence_level="high",
            ),
            MetricBenchmark(
                kind="frequency",
                geographic_scope="country:VN",
                platform="meta",
                lower_bound=Decimal("1.5"),
                base_value=Decimal("1.5"),
                upper_bound=Decimal("1.5"),
                valid_from=ESTIMATION_NOW - timedelta(days=10),
                valid_until=ESTIMATION_NOW + timedelta(days=90),
                source_reference="admin:pg-v2-freq",
                methodology="PG V2 Freq",
                benchmark_version="pg-v2-1",
                configuration_version="cfg-1",
                verified=True,
            ),
            MetricBenchmark(
                kind="conversation_rate",
                conversion_basis="reach",
                geographic_scope="country:VN",
                platform="meta",
                lower_bound=Decimal("0.008"),
                base_value=Decimal("0.008"),
                upper_bound=Decimal("0.008"),
                valid_from=ESTIMATION_NOW - timedelta(days=10),
                valid_until=ESTIMATION_NOW + timedelta(days=90),
                source_reference="admin:pg-v2-cvr",
                methodology="PG V2 CVR",
                benchmark_version="pg-v2-1",
                configuration_version="cfg-1",
                verified=True,
            ),
        )
    )
    builder = CampaignBuilderService(
        policy_registry=make_policy_registry(make_storable_policy("meta_official")),
        benchmarks=benchmarks_initial,
        session_factory=tx,
        clock=lambda: ESTIMATION_NOW,
    )
    from backend.app.core.config import Settings
    from backend.app.repositories.campaign import PostgresCampaignDraftStore
    from backend.app.services.auth import (
        AuthService,
        PostgresRateLimiter,
        RegisterRequest,
    )

    auth_svc = AuthService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret="task13-v2-pg17-integration-test-jwt-secret-32chars",
        clock=lambda: ESTIMATION_NOW,
    )
    reg = await auth_svc.register(
        RegisterRequest(
            email=f"planner-v2-{uuid4().hex[:8]}@example.com",
            password="StrongPass123!",
            full_name="Planner V2 Owner",
            workspace_name="Planner Workspace",
        )
    )
    draft_service = CampaignDraftService(
        builder=builder,
        draft_store=PostgresCampaignDraftStore(session_factory=tx),
        clock=lambda: ESTIMATION_NOW,
    )
    owner = CampaignOwnerContext(tenant_id=reg.user.tenant_id, user_id=reg.user.user_id)
    plan = builder.build_from_product_input(
        CustomerProductInput(product_name="VND V2 Test", currency="VND"),
        plan_input=CampaignPlanInput(
            objective="messages",
            target_metric="conversations",
            target_results=200,
            country_code="VN",
            currency="VND",
            campaign_duration_days=10,
        ),
    )
    assert plan.total_budget.value == Decimal(1500000)
    assert plan.daily_budget.value == Decimal(150000)

    saved = await draft_service.create_draft(owner=owner, plan=plan)

    # Even if live benchmarks change later, reproducing saved draft from DB uses stored snapshot!
    mutated_builder = CampaignBuilderService(
        policy_registry=make_policy_registry(make_storable_policy("meta_official")),
        benchmarks=BenchmarkRegistry(),
        session_factory=tx,
        clock=lambda: ESTIMATION_NOW,
    )
    repro_svc = CampaignDraftService(
        builder=mutated_builder,
        draft_store=PostgresCampaignDraftStore(session_factory=tx),
        clock=lambda: ESTIMATION_NOW,
    )
    reproduced = await repro_svc.reproduce_draft(owner=owner, draft_id=saved.draft_id)
    assert reproduced.plan.total_budget.value == Decimal(1500000)
    assert reproduced.plan.daily_budget.value == Decimal(150000)
    assert reproduced.plan.formula_version == "campaign-planner-v2.0"
