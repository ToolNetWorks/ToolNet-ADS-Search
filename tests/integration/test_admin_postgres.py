"""TASK 18 tests: Admin RBAC, Plan/Benchmark CRUD, Invalidations, Policies, Audit & Stats."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.api.v1 import deps
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models.estimation import (
    AdvertisementAnalytics,
    AdvertisementMetricEstimate,
    AdvertisementMetricEvidence,
)
from backend.app.repositories import PostgresMediaDownloadLedger
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.media_download import MediaDownloadRequestRecord
from backend.app.services.admin import (
    AdminAssignPlanRequest,
    AdminBenchmarkValidationError,
    AdminPolicyConfigRequest,
    AdminService,
    AdminUserStatusUpdate,
    BenchmarkCreateRequest,
    BenchmarkRevokeRequest,
    BenchmarkUpdateRequest,
    load_active_benchmark_registry,
)
from backend.app.services.auth import (
    AuthService,
    InsufficientRoleError,
    PostgresRateLimiter,
    RegisterRequest,
)
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.collector.exceptions import RetentionDisabledError
from backend.app.services.subscriptions import (
    SubscriptionPlanCreate,
    SubscriptionPlanUpdate,
    SubscriptionService,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import tx_factory

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory

TEST_JWT_SECRET = "task18-pg17-integration-test-jwt-secret-32chars"


def test_admin_api_v1_rbac_enforcement_offline() -> None:
    app = create_app()
    customer_actor = AuthenticatedActor(
        tenant_id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        role="customer",
        email="cust@example.com",
        full_name="Customer",
    )
    admin_actor = AuthenticatedActor(
        tenant_id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        role="admin",
        email="admin@example.com",
        full_name="Admin",
    )
    mock_admin_svc = AsyncMock()
    mock_admin_svc.list_audit_logs = AsyncMock(return_value=())
    app.dependency_overrides[deps.get_admin_service] = lambda: mock_admin_svc
    app.dependency_overrides[deps.get_current_actor] = lambda: customer_actor
    try:
        with TestClient(app) as client:
            for path in (
                "/api/v1/admin/overview",
                "/api/v1/admin/users",
                "/api/v1/admin/plans",
                "/api/v1/admin/benchmarks",
                "/api/v1/admin/policies",
                "/api/v1/admin/payments",
                "/api/v1/admin/webhooks",
                "/api/v1/admin/audit-logs",
            ):
                resp = client.get(path)
                assert resp.status_code == 403, (path, resp.text)
                assert resp.json()["error"]["code"] == "INSUFFICIENT_ROLE"

            app.dependency_overrides[deps.get_current_actor] = lambda: admin_actor
            ok = client.get("/api/v1/admin/audit-logs")
            assert ok.status_code == 200
            assert ok.json() == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_pg_admin_governance_benchmarks_invalidation_and_audit(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    tx = tx_factory(factory)
    now = datetime(2026, 12, 2, 18, 0, 0, tzinfo=UTC)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    policies = make_policy_registry(make_storable_policy("meta_official"))

    auth = AuthService(
        settings=settings,
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=lambda: now,
    )
    admin_reg = await auth.register(
        RegisterRequest(
            email="ops-admin@example.com",
            password="StrongPass123!",
            full_name="Ops Admin",
            workspace_name="Ops",
        )
    )
    cust_reg = await auth.register(
        RegisterRequest(
            email="buyer-admin-test@example.com",
            password="StrongPass123!",
            full_name="Buyer",
            workspace_name="Buyer Store",
        )
    )

    cust_actor = AuthenticatedActor(
        tenant_id=cust_reg.user.tenant_id,
        user_id=cust_reg.user.user_id,
        session_id=cust_reg.session_id,
        role="customer",
        email=cust_reg.user.email,
        full_name=cust_reg.user.full_name,
    )
    admin_actor = AuthenticatedActor(
        tenant_id=admin_reg.user.tenant_id,
        user_id=admin_reg.user.user_id,
        session_id=admin_reg.session_id,
        role="admin",
        email=admin_reg.user.email,
        full_name=admin_reg.user.full_name,
    )

    admin_svc = AdminService(
        settings=settings,
        session_factory=tx,
        policy_registry=policies,
        clock=lambda: now,
    )
    sub_svc = SubscriptionService(settings=settings, session_factory=tx, clock=lambda: now)

    # 1. Service-level fail-closed RBAC
    with pytest.raises(InsufficientRoleError):
        await admin_svc.get_overview(cust_actor)

    # 2. Plan creation & modification dynamically updates customer entitlements
    pro_plan = await admin_svc.create_plan(
        admin_actor,
        SubscriptionPlanCreate(
            plan_code="pro_dynamic",
            display_name="Pro Dynamic",
            price_amount=Decimal(599000),
            daily_search_limit=50,
            can_use_advanced_filters=True,
            can_use_campaign_builder=True,
            can_download_video=True,
        ),
    )
    assert pro_plan.daily_search_limit == 50

    await admin_svc.assign_tenant_plan(
        admin_actor,
        AdminAssignPlanRequest(
            tenant_id=cust_actor.tenant_id,
            plan_code="pro_dynamic",
            reason="Initial onboarding",
        ),
    )
    await admin_svc.update_plan(
        admin_actor, "pro_dynamic", SubscriptionPlanUpdate(daily_search_limit=75)
    )
    refreshed_ent = await sub_svc.resolve_entitlements(cust_actor.tenant_id)
    assert refreshed_ent.daily_search_limit == 75
    assert refreshed_ent.can_use_advanced_filters is True

    # 3. Record usage & media download grant (without completion) to verify admin stats separation
    await sub_svc.consume_customer_quota(
        cust_actor,
        operation_kind="search",
        idempotency_key="adm-stat-search-1",
        upstream_requests_made=0,
        ai_requests_made=0,
    )
    ledger = PostgresMediaDownloadLedger(session_factory=tx)
    await ledger.record_authorized_request(
        MediaDownloadRequestRecord(
            request_id=uuid4(),
            tenant_id=cust_actor.tenant_id,
            user_id=cust_actor.user_id,
            provider="meta_official",
            library_id="adm-lib-001",
            asset_kind="video",
            delivery_method="HTTP_302_REDIRECT",
            media_host="video.xx.fbcdn.net",
            requested_at=now,
            usage_day_utc=now.date(),
        ),
        daily_limit=10,
    )

    overview = await admin_svc.get_overview(admin_actor)
    assert overview.customer_operations_today["search"] == 1
    assert overview.upstream_requests_today == 0
    assert overview.ai_requests_today == 0
    assert overview.media_download_stats.authorized_requests_granted == 1
    assert overview.media_download_stats.reported_client_completions == 0

    # 4. Seed one ingested ad + valid Analytics/Estimate row, then verify Benchmark CRUD invalidates it
    collector = CollectorService(
        settings=make_collector_settings(), policy_registry=policies, session_factory=tx
    )
    await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    library_id="adm-bench-ad-1",
                    provider="meta_official",
                    observed_at=(now - timedelta(hours=1)).isoformat(),
                )
            ],
            provider="meta_official",
            response_received_at=now,
        )
    )
    async with tx() as session:
        from sqlalchemy import select

        from backend.app.models.advertisement import Advertisement

        ad_row = await session.scalar(
            select(Advertisement).where(Advertisement.library_id == "adm-bench-ad-1")
        )
        assert ad_row is not None
        ev_id = uuid4()
        session.add(
            AdvertisementMetricEvidence(
                id=ev_id,
                advertisement_id=ad_row.id,
                source_provider="meta_official",
                metric_name="impressions",
                metric_classification="SOURCE_REPORTED",
                scope_key="b" * 64,
                geographic_scope="country:VN",
                period_start=now.date(),
                period_end=now.date(),
                currency="",
                lower_bound=Decimal(1000),
                upper_bound=Decimal(2000),
                observed_at=now,
                fingerprint="c" * 64,
                payload={"sample": True},
            )
        )
        await session.flush()
        session.add(
            AdvertisementMetricEstimate(
                id=uuid4(),
                advertisement_id=ad_row.id,
                source_provider="meta_official",
                metric_name="spend",
                scope_key="b" * 64,
                currency="USD",
                geographic_scope="country:VN",
                period_start=now.date(),
                period_end=now.date(),
                formula_version="spend-cpm-v1.0",
                estimation_status="COMPUTED",
                lower_bound=Decimal("5.00"),
                upper_bound=Decimal("10.00"),
                evidence_id=ev_id,
                evidence_fingerprint="c" * 64,
                benchmark_version="bench-v1",
                configuration_version="cfg-1",
                benchmark_valid_until=now + timedelta(days=30),
                calculated_at=now,
                expires_at=now + timedelta(days=7),
                is_valid=True,
                payload={"sample": True},
            )
        )
        session.add(
            AdvertisementAnalytics(
                id=uuid4(),
                advertisement_id=ad_row.id,
                source_provider="meta_official",
                context_key="d" * 64,
                scope_key="b" * 64,
                geographic_scope="country:VN",
                benchmark_fingerprint="e" * 64,
                evidence_fingerprints={},
                calculated_at=now,
                expires_at=now + timedelta(days=7),
                is_valid=True,
                payload={},
            )
        )
        await session.flush()

    created_bm = await admin_svc.create_benchmark(
        admin_actor,
        BenchmarkCreateRequest(
            kind="cpm",
            geographic_scope="country:VN",
            platform="meta",
            currency="USD",
            lower_bound=Decimal("2.00"),
            upper_bound=Decimal("6.00"),
            base_value=Decimal("4.00"),
            valid_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=30),
            source_reference="internal-verified-study",
            methodology="Median observed auction CPM",
            benchmark_version="v1.0",
            configuration_version="2026-12",
            verified=True,
        ),
    )
    assert created_bm.estimates_invalidated >= 1
    assert created_bm.analytics_invalidated >= 1

    active_reg = await load_active_benchmark_registry(tx)
    assert len(active_reg.benchmarks) == 1

    # Reject invalid benchmark edit
    with pytest.raises(AdminBenchmarkValidationError):
        await admin_svc.update_benchmark(
            admin_actor,
            created_bm.benchmark.benchmark_id,
            BenchmarkUpdateRequest(lower_bound=Decimal("10.00"), upper_bound=Decimal("3.00")),
        )

    # Revoke excludes benchmark from active registry cleanly
    revoked_bm = await admin_svc.revoke_benchmark(
        admin_actor,
        created_bm.benchmark.benchmark_id,
        BenchmarkRevokeRequest(reason="Superseded by Q1 calibration"),
    )
    assert revoked_bm.benchmark.is_revoked is True
    assert len((await load_active_benchmark_registry(tx)).benchmarks) == 0

    # 5. Policy config, dry-run retention vs disabled live retention, user suspension & audit logs
    updated_pol = await admin_svc.update_policy_config(
        admin_actor,
        AdminPolicyConfigRequest(freshness_threshold_seconds=7200, history_retention_days=60),
    )
    assert updated_pol.freshness_threshold_seconds == 7200

    dry_rep = await admin_svc.run_retention_cleanup(admin_actor, dry_run=True)
    assert dry_rep.dry_run is True
    with pytest.raises(RetentionDisabledError):
        await admin_svc.run_retention_cleanup(admin_actor, dry_run=False)

    susp = await admin_svc.update_user_status(
        admin_actor,
        cust_actor.user_id,
        AdminUserStatusUpdate(status="suspended", reason="Policy abuse review"),
    )
    assert susp.status == "suspended"

    audit_entries = await admin_svc.list_audit_logs(admin_actor)
    actions = {entry.action for entry in audit_entries}
    assert {
        "plan_created",
        "plan_updated",
        "tenant_plan_assigned",
        "benchmark_created",
        "benchmark_revoked",
        "policy_updated",
        "retention_run",
        "user_status_updated",
    } <= actions


@pytest.mark.asyncio
async def test_pg_admin_benchmark_v2_metadata_scenarios_filters_and_audit(
    pg_session_factory,
) -> None:
    from datetime import date

    factory = pg_session_factory
    tx = tx_factory(factory)
    now = datetime(2026, 12, 2, 18, 0, 0, tzinfo=UTC)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    policies = make_policy_registry(make_storable_policy("meta_official"))

    auth = AuthService(
        settings=settings,
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=lambda: now,
    )
    admin_reg = await auth.register(
        RegisterRequest(
            email="bm-v2-admin@example.com",
            password="StrongPass123!",
            full_name="BM V2 Admin",
            workspace_name="Ops",
        )
    )
    admin_actor = AuthenticatedActor(
        tenant_id=admin_reg.user.tenant_id,
        user_id=admin_reg.user.user_id,
        session_id=admin_reg.session_id,
        role="admin",
        email=admin_reg.user.email,
        full_name=admin_reg.user.full_name,
    )
    admin_svc = AdminService(
        settings=settings,
        session_factory=tx,
        policy_registry=policies,
        clock=lambda: now,
    )

    created = await admin_svc.create_benchmark(
        admin_actor,
        BenchmarkCreateRequest(
            kind="cpm",
            geographic_scope="country:VN",
            platform="meta",
            publisher_platform="facebook",
            industry="ecommerce",
            ad_objective="messages",
            currency="VND",
            conservative_value=Decimal(55000),
            base_value=Decimal(40000),
            optimistic_value=Decimal(30000),
            valid_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=90),
            source_reference="internal:vn-ecom-2026",
            methodology="Admin verified VN ecommerce messaging CPM",
            benchmark_version="bm-v2.0",
            configuration_version="cfg-v2.0",
            formula_version="campaign-planner-v2.0",
            data_source_type="OBSERVED",
            sample_size=120,
            confidence_level="high",
            observation_period_start=date(2026, 11, 1),
            observation_period_end=date(2026, 11, 30),
            verified=True,
        ),
    )
    bm = created.benchmark
    assert bm.lower_bound == Decimal(30000)
    assert bm.upper_bound == Decimal(55000)
    assert bm.conservative_value == Decimal(55000)
    assert bm.optimistic_value == Decimal(30000)
    assert bm.data_source_type == "OBSERVED"
    assert bm.sample_size == 120
    assert bm.confidence_level == "high"
    assert bm.publisher_platform == "facebook"
    assert bm.methodology == "Admin verified VN ecommerce messaging CPM"

    # Update benchmark bounds & industry filter check
    updated = await admin_svc.update_benchmark(
        admin_actor,
        bm.benchmark_id,
        BenchmarkUpdateRequest(
            base_value=Decimal(42000),
            sample_size=180,
            benchmark_version="bm-v2.1",
        ),
    )
    assert updated.benchmark.base_value == Decimal(42000)
    assert updated.benchmark.sample_size == 180

    filtered = await admin_svc.list_benchmarks(
        admin_actor,
        geographic_scope="country:VN",
        industry="ecommerce",
        ad_objective="messages",
    )
    assert any(item.benchmark_id == bm.benchmark_id for item in filtered)

    active_reg = await load_active_benchmark_registry(tx)
    loaded = [b for b in active_reg.benchmarks if b.benchmark_version == "bm-v2.1"]
    assert len(loaded) == 1
    assert loaded[0].data_source_type == "OBSERVED"
    assert loaded[0].sample_size == 180
    assert loaded[0].confidence_level == "high"

    bm_audit = await admin_svc.list_audit_logs(
        admin_actor, target_type="benchmark", target_id=str(bm.benchmark_id)
    )
    assert {entry.action for entry in bm_audit} >= {"benchmark_created", "benchmark_updated"}

    # Persist V3 metadata via the regular admin mutation and registry loader.
    for kind, currency, basis, version in (
        ("daily_budget", "VND", None, "daily-v3"),
        ("conversation_rate", None, "clicks", "click-cvr-v3"),
    ):
        request = BenchmarkCreateRequest(
            kind=kind, currency=currency, conversion_basis=basis,
            budget_basis="shared_campaign_day" if kind == "daily_budget" else None,
            geographic_scope="country:VN", platform="meta", lower_bound=Decimal("0.02"),
            upper_bound=Decimal("0.04"), valid_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=90), source_reference="offline-registry-test",
            methodology="Verified experimental fixture", benchmark_version=version,
            configuration_version="v3", verified=True,
        )
        inserted = await admin_svc.create_benchmark(admin_actor, request)
        registry = await load_active_benchmark_registry(tx)
        item = next(item for item in registry.benchmarks if item.benchmark_version == version)
        assert item.kind == kind and item.conversion_basis == basis
        if basis is None:
            assert item.budget_basis == inserted.benchmark.budget_basis == "shared_campaign_day"
            updated = await admin_svc.update_benchmark(admin_actor, inserted.benchmark.benchmark_id,
                                                       BenchmarkUpdateRequest(budget_basis="per_ad_day"))
            assert updated.benchmark.budget_basis == "per_ad_day"
            continue
        updated = await admin_svc.update_benchmark(admin_actor, inserted.benchmark.benchmark_id,
                                                   BenchmarkUpdateRequest(conversion_basis="reach"))
        assert updated.benchmark.conversion_basis == "reach"
