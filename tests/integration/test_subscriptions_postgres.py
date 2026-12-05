"""TASK 16 PostgreSQL 17 integration tests: Subscriptions, Quota Metering, SePay & Media Ledger."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.api.v1 import deps
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models.user import Tenant, User
from backend.app.repositories import PostgresMediaDownloadLedger
from backend.app.repositories.subscriptions import UsageMeteringRepository
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.media_download import MediaDownloadRequestRecord
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.auth import AuthService, PostgresRateLimiter, RegisterRequest
from backend.app.services.matching import (
    ProductMatchingService,
    ProductProfile,
)
from backend.app.services.media.downloads.exceptions import (
    MediaDownloadConcurrencyError,
)
from backend.app.services.media.recognition_schemas import (
    AnalyzedVideoFrame,
    VideoProductRecognitionResult,
)
from backend.app.services.media.schemas import FrameQuality
from backend.app.services.media.sources import VideoSearchPipelineResult
from backend.app.services.media.sources.schemas import VideoURLRecognitionResult
from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    FreshnessAssessment,
    LocalFirstSearchResponse,
)
from backend.app.services.subscriptions import (
    CheckoutIntentRequest,
    DuplicateIdempotencyKeyError,
    ImageRecognitionQuotaExceededError,
    PaymentOrderInvalidError,
    PaymentService,
    PaymentWebhookVerificationError,
    SearchQuotaExceededError,
    SePayWebhookPayload,
    SubscriptionExpiredError,
    SubscriptionPlanConflictError,
    SubscriptionPlanCreate,
    SubscriptionPlanUpdate,
    SubscriptionService,
    UpstreamProviderQuotaExhaustedError,
    VideoRecognitionQuotaExceededError,
)
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import tx_factory

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory

TEST_JWT_SECRET = "task16-pg17-integration-test-jwt-secret-32chars"
TEST_WEBHOOK_SECRET = "task16-pg17-sepay-webhook-secret"


class _Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


def _sample_plans() -> tuple[SubscriptionPlanCreate, ...]:
    return (
        SubscriptionPlanCreate(
            plan_code="free",
            display_name="Free",
            tier_order=1,
            billing_cycle_days=30,
            price_amount=Decimal("0.00"),
            daily_search_limit=2,
            daily_image_recognition_limit=1,
            daily_video_recognition_limit=1,
            daily_upstream_refresh_limit=1,
            daily_media_download_limit=2,
            can_use_advanced_filters=False,
            can_use_competitor_analytics=False,
            can_use_campaign_builder=False,
            can_export_campaign_plan=False,
            can_download_video=False,
            fair_use_rpm=15,
        ),
        SubscriptionPlanCreate(
            plan_code="pro",
            display_name="Pro",
            tier_order=20,
            billing_cycle_days=30,
            price_amount=Decimal("499000.00"),
            daily_search_limit=100,
            daily_image_recognition_limit=30,
            daily_video_recognition_limit=15,
            daily_upstream_refresh_limit=40,
            daily_media_download_limit=100,
            can_use_advanced_filters=True,
            can_use_competitor_analytics=True,
            can_use_campaign_builder=True,
            can_export_campaign_plan=True,
            can_download_video=True,
            can_refresh_expired_media_url=True,
            fair_use_rpm=60,
        ),
        SubscriptionPlanCreate(
            plan_code="unlimited",
            display_name="Unlimited Fair-Use",
            tier_order=30,
            billing_cycle_days=30,
            price_amount=Decimal("1299000.00"),
            daily_search_limit=None,
            daily_image_recognition_limit=None,
            daily_video_recognition_limit=None,
            daily_upstream_refresh_limit=None,
            daily_media_download_limit=None,
            can_use_advanced_filters=True,
            can_use_competitor_analytics=True,
            can_use_campaign_builder=True,
            can_export_campaign_plan=True,
            can_download_video=True,
            can_refresh_expired_media_url=True,
            fair_use_rpm=90,
        ),
        SubscriptionPlanCreate(
            plan_code="vip_private",
            display_name="Hidden Private Tier",
            tier_order=99,
            billing_cycle_days=365,
            price_amount=Decimal("5000000.00"),
            is_active=True,
            is_public=False,
        ),
    )


@pytest.mark.asyncio
async def test_pg_configurable_plans_quota_metering_and_sepay_lifecycle(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    clock = _Clock(datetime(2026, 12, 2, 16, 0, 0, tzinfo=UTC))
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    tx = tx_factory(factory)

    sub_svc = SubscriptionService(settings=settings, session_factory=tx, clock=clock)
    pay_svc = PaymentService(
        settings=settings,
        session_factory=tx,
        explicit_webhook_secret=TEST_WEBHOOK_SECRET,
        clock=clock,
    )
    auth = AuthService(
        settings=settings,
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=clock,
        on_tenant_registered=sub_svc.provision_default_free_subscription,
    )

    # 1. Fail-closed unsubscribed entitlement check before plans exist
    orphan_ent = await sub_svc.resolve_entitlements(uuid4())
    assert orphan_ent.plan_code == "unsubscribed"
    assert orphan_ent.subscription_status == "expired"
    assert orphan_ent.daily_search_limit == 0

    # 2. Seed configurable plans + test duplicate conflict & live config update without code change
    inserted = await sub_svc.seed_plans(_sample_plans())
    assert inserted == 4
    assert await sub_svc.seed_plans(_sample_plans()) == 0

    with pytest.raises(SubscriptionPlanConflictError):
        await sub_svc.create_plan(SubscriptionPlanCreate(plan_code="free", display_name="Dup"))

    public_plans = await sub_svc.list_plans()
    assert [p.plan_code for p in public_plans] == ["free", "pro", "unlimited"]

    updated_free = await sub_svc.update_plan(
        "free", SubscriptionPlanUpdate(daily_search_limit=2, can_download_image=True)
    )
    assert updated_free.daily_search_limit == 2

    # 3. Registration automatically binds configured 'free' plan
    reg = await auth.register(
        RegisterRequest(
            email="sub-buyer@example.com",
            password="StrongPass123!",
            full_name="Subscriber",
            workspace_name="Subscriber Shop",
        )
    )
    actor = AuthenticatedActor(
        tenant_id=reg.user.tenant_id,
        user_id=reg.user.user_id,
        session_id=reg.session_id,
        role=reg.user.role,
        email=reg.user.email,
        full_name=reg.user.full_name,
    )

    ent_free = await sub_svc.resolve_entitlements(actor.tenant_id)
    assert ent_free.plan_code == "free"
    assert ent_free.daily_search_limit == 2
    assert ent_free.can_use_advanced_filters is False
    assert ent_free.media_download.can_download_video is False

    # 4. Atomic quota metering + idempotent replay + upstream provider separation
    with pytest.raises(UpstreamProviderQuotaExhaustedError):
        await sub_svc.consume_customer_quota(
            actor,
            operation_kind="upstream_refresh",
            idempotency_key="upstream-fail-1",
            upstream_requests_made=1,
            provider_name="toolzerhub",
            upstream_provider_quota_remaining=0,
        )

    q1 = await sub_svc.consume_customer_quota(
        actor, operation_kind="search", idempotency_key="search-key-1"
    )
    assert q1.used_today == 1
    assert q1.remaining_today == 1
    assert q1.duplicate_replayed is False

    q2 = await sub_svc.consume_customer_quota(
        actor, operation_kind="search", idempotency_key="search-key-2"
    )
    assert q2.used_today == 2
    assert q2.remaining_today == 0

    # Replaying an already-charged idempotency_key must NOT double charge or fail
    q_replay = await sub_svc.consume_customer_quota(
        actor, operation_kind="search", idempotency_key="search-key-1"
    )
    assert q_replay.duplicate_replayed is True
    assert q_replay.used_today == 2

    with pytest.raises(SearchQuotaExceededError):
        await sub_svc.consume_customer_quota(
            actor, operation_kind="search", idempotency_key="search-key-3"
        )

    # Separate quota counter for video_recognition
    await sub_svc.consume_customer_quota(
        actor, operation_kind="video_recognition", idempotency_key="vid-1", ai_requests_made=1
    )
    with pytest.raises(VideoRecognitionQuotaExceededError):
        await sub_svc.consume_customer_quota(
            actor, operation_kind="video_recognition", idempotency_key="vid-2"
        )

    summary = await sub_svc.get_usage_summary(actor)
    summary_map = {op.operation_kind: op for op in summary.operations}
    assert summary_map["search"].used_today == 2
    assert summary_map["video_recognition"].used_today == 1
    assert summary_map["upstream_refresh"].used_today == 0

    # 5. SePay checkout intent + webhook validation + upgrade + idempotency + renewal extension
    with pytest.raises(PaymentOrderInvalidError):
        await pay_svc.create_checkout_intent(actor, CheckoutIntentRequest(plan_code="free"))

    order = await pay_svc.create_checkout_intent(actor, CheckoutIntentRequest(plan_code="pro"))
    assert order.amount_expected == Decimal("499000.00")
    assert order.order_code.startswith("TN")

    with pytest.raises(PaymentWebhookVerificationError):
        await pay_svc.process_sepay_webhook(
            authorization_header="Apikey invalid",
            payload=SePayWebhookPayload(
                id="wh-bad-auth",
                content=order.order_code,
                transferAmount=Decimal(499000),
            ),
        )

    # Outbound transfer ignored cleanly
    out_res = await pay_svc.process_sepay_webhook(
        authorization_header=f"Apikey {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-out-1",
            transferType="out",
            content=order.order_code,
            transferAmount=Decimal(499000),
        ),
    )
    assert out_res.status == "rejected"

    # Unmatched order code
    unmatched = await pay_svc.process_sepay_webhook(
        authorization_header=f"Apikey {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-unmatched-1",
            content="TRANSFER WITHOUT ORDER",
            transferAmount=Decimal(499000),
        ),
    )
    assert unmatched.status == "unmatched"

    # Underpayment rejected and keeps free plan active
    short_order = await pay_svc.create_checkout_intent(
        actor, CheckoutIntentRequest(plan_code="pro")
    )
    short_res = await pay_svc.process_sepay_webhook(
        authorization_header=f"Apikey {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-short-1",
            content=short_order.order_code,
            transferAmount=Decimal(100000),
        ),
    )
    assert short_res.status == "rejected"
    assert short_res.transaction_status == "amount_mismatch"
    assert (await sub_svc.resolve_entitlements(actor.tenant_id)).plan_code == "free"

    # Exact payment activates Pro
    paid_res = await pay_svc.process_sepay_webhook(
        authorization_header=f"Apikey {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-paid-1",
            gateway="MBBank",
            content=f"THANH TOAN {order.order_code}",
            transferAmount=Decimal(499000),
            referenceCode="FT263360001",
        ),
    )
    assert paid_res.status == "processed"
    assert paid_res.transaction_status == "paid"
    assert paid_res.subscription_status == "active"

    pro_sub = await sub_svc.get_tenant_subscription(actor.tenant_id)
    assert pro_sub is not None
    assert pro_sub.plan.plan_code == "pro"
    first_expiry = pro_sub.expires_at
    assert first_expiry is not None

    # Duplicate webhook delivery does not double-extend
    dup_res = await pay_svc.process_sepay_webhook(
        authorization_header=f"Bearer {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-paid-1",
            content=order.order_code,
            transferAmount=Decimal(499000),
        ),
    )
    assert dup_res.status == "duplicate_ignored"
    pro_sub_after_dup = await sub_svc.get_tenant_subscription(actor.tenant_id)
    assert pro_sub_after_dup is not None
    assert pro_sub_after_dup.expires_at == first_expiry

    # Renewal checkout extends active expiry by billing_cycle_days (30d)
    renew_order = await pay_svc.create_checkout_intent(
        actor, CheckoutIntentRequest(plan_code="pro")
    )
    renew_res = await pay_svc.process_sepay_webhook(
        authorization_header=f"Apikey {TEST_WEBHOOK_SECRET}",
        payload=SePayWebhookPayload(
            id="wh-paid-2",
            content=renew_order.order_code,
            transferAmount=Decimal(499000),
        ),
    )
    assert renew_res.status == "processed"
    extended_sub = await sub_svc.get_tenant_subscription(actor.tenant_id)
    assert extended_sub is not None
    assert extended_sub.expires_at == first_expiry + timedelta(days=30)

    # 6. Upgrade to Unlimited honors fair_use_rpm + remaining=None, and expires cleanly
    unlim_sub = await sub_svc.assign_plan(tenant_id=actor.tenant_id, plan_code="unlimited")
    assert unlim_sub.plan.plan_code == "unlimited"
    unlim_q = await sub_svc.consume_customer_quota(
        actor, operation_kind="search", idempotency_key="search-key-3"
    )
    assert unlim_q.daily_limit is None
    assert unlim_q.remaining_today is None
    assert unlim_q.used_today == 3

    clock.advance(days=31)
    expired_sub = await sub_svc.get_tenant_subscription(actor.tenant_id)
    assert expired_sub is not None
    assert expired_sub.status == "expired"
    with pytest.raises(SubscriptionExpiredError):
        await sub_svc.consume_customer_quota(
            actor, operation_kind="search", idempotency_key="search-after-expire"
        )


@pytest.mark.asyncio
async def test_pg_media_download_ledger_quota_and_admin_stats(pg_session_factory) -> None:
    factory = pg_session_factory
    tx = tx_factory(factory)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    now = datetime(2026, 12, 2, 17, 0, 0, tzinfo=UTC)
    auth = AuthService(
        settings=settings,
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=lambda: now,
    )
    reg = await auth.register(
        RegisterRequest(
            email="media-dl-buyer@example.com",
            password="StrongPass123!",
            full_name="Media Buyer",
        )
    )
    t_id, u_id = reg.user.tenant_id, reg.user.user_id
    ledger = PostgresMediaDownloadLedger(session_factory=tx)

    lease = await ledger.acquire_slot(tenant_id=t_id, user_id=u_id, max_concurrent_requests=1)
    with pytest.raises(MediaDownloadConcurrencyError):
        await ledger.acquire_slot(tenant_id=t_id, user_id=u_id, max_concurrent_requests=1)
    lease.release()

    req_id = uuid4()
    snap = await ledger.record_authorized_request(
        MediaDownloadRequestRecord(
            request_id=req_id,
            tenant_id=t_id,
            user_id=u_id,
            provider="meta_official",
            library_id="ad-lib-999",
            asset_kind="video",
            delivery_method="HTTP_302_REDIRECT",
            media_host="video.xx.fbcdn.net",
            requested_at=now,
            usage_day_utc=now.date(),
            counted_against_quota=True,
        ),
        daily_limit=5,
    )
    assert snap.authorized_requests_today == 1
    assert snap.remaining_requests == 4
    assert await ledger.count_daily_authorized(tenant_id=t_id, user_id=u_id, usage_day_utc=now.date()) == 1

    await ledger.record_pre_auth_rejection(
        reason_code="MEDIA_URL_EXPIRED",
        provider="meta_official",
        recorded_at=now,
    )
    assert await ledger.count_daily_authorized(tenant_id=t_id, user_id=u_id, usage_day_utc=now.date()) == 1

    marked = await ledger.mark_client_completed(request_id=req_id, tenant_id=t_id, user_id=u_id)
    assert marked is True

    stats_tenant = await ledger.get_usage_stats(tenant_id=t_id)
    assert stats_tenant.authorized_requests_granted == 1
    assert stats_tenant.reported_client_completions == 1
    assert stats_tenant.by_delivery_method == {"HTTP_302_REDIRECT": 1}
    assert stats_tenant.by_asset_kind == {"video": 1}

    stats_all = await ledger.get_usage_stats()
    assert stats_all.rejected_before_authorization >= 1
    assert stats_all.by_reason_code["MEDIA_URL_EXPIRED"] >= 1


@pytest.mark.asyncio
async def test_pg_ai_search_routes_reserve_quota_and_reject_duplicate_idempotency(
    pg_session_factory,
    csrf_write_headers,
) -> None:
    """Verify limit=2 cannot be bypassed by sending the same Idempotency-Key 20 times."""
    from backend.app.services.vision import (
        KeywordSuggestions,
        ProductRecognition,
        ProductRecognitionResult,
    )

    factory = pg_session_factory
    tx = tx_factory(factory)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    now = datetime(2026, 12, 2, 18, 0, 0, tzinfo=UTC)
    sub_svc = SubscriptionService(settings=settings, session_factory=tx, clock=lambda: now)
    await sub_svc.seed_plans(
        [
            SubscriptionPlanCreate(
                plan_code="ai_cap_2",
                display_name="AI Cap 2",
                tier_order=10,
                billing_cycle_days=30,
                price_amount=Decimal("0.00"),
                daily_search_limit=10,
                daily_image_recognition_limit=2,
                daily_video_recognition_limit=2,
                daily_upstream_refresh_limit=2,
                daily_media_download_limit=2,
                fair_use_rpm=30,
            )
        ]
    )
    auth = AuthService(
        settings=settings,
        session_factory=tx,
        rate_limiter=PostgresRateLimiter(session_factory=tx),
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=lambda: now,
    )
    reg = await auth.register(
        RegisterRequest(
            email="ai-quota-guard@example.com",
            password="StrongPass123!",
            full_name="Quota Guard",
        )
    )
    await sub_svc.assign_plan(tenant_id=reg.user.tenant_id, plan_code="ai_cap_2")
    actor = AuthenticatedActor(
        tenant_id=reg.user.tenant_id,
        user_id=reg.user.user_id,
        session_id=reg.session_id,
        role=reg.user.role,
        email=reg.user.email,
        full_name=reg.user.full_name,
    )

    sample_recog = ProductRecognition(
        product_name="Ao thun cotton",
        product_category="Thoi trang",
        product_subcategory=None,
        brand=None,
        model_name=None,
        colors=["den"],
        materials=["cotton"],
        visible_text=[],
        distinguishing_features=[],
        primary_keyword="Ao thun cotton",
        alternative_keywords_vi=[],
        alternative_keywords_en=[],
        confidence=0.9,
        uncertainties=[],
    )
    mock_recog = AsyncMock()
    mock_recog.recognize = AsyncMock(
        return_value=ProductRecognitionResult(
            recognition=sample_recog,
            keywords=KeywordSuggestions(
                primary_keyword="Ao thun cotton",
                alternative_keywords_vi=[],
                alternative_keywords_en=[],
            ),
            image_sha256="a" * 64,
            search_queries=[SearchQuery(keyword="Ao thun cotton", country="VN")],
        )
    )
    mock_video = AsyncMock()
    mock_video.recognize = AsyncMock(
        return_value=VideoProductRecognitionResult(
            video_sha256="b" * 64,
            duration_seconds=5.0,
            analyzed_frames=(
                AnalyzedVideoFrame(
                    timestamp_seconds=1.0,
                    sha256="c" * 64,
                    width=640,
                    height=640,
                    quality=FrameQuality(
                        brightness=0.5,
                        dark_fraction=0.05,
                        clipped_fraction=0.02,
                        sharpness=100.0,
                        detail_coverage=0.8,
                        score=0.9,
                    ),
                ),
            ),
            recognition=sample_recog,
            keywords=KeywordSuggestions(
                primary_keyword="Ao thun cotton",
                alternative_keywords_vi=[],
                alternative_keywords_en=[],
            ),
            search_queries=[SearchQuery(keyword="Ao thun cotton", country="VN")],
            elapsed_ms=10.0,
        )
    )
    url_profile = ProductProfile(origin="video_recognition", name="Ao thun cotton")
    mock_pipeline = AsyncMock()
    mock_pipeline.search_by_url = AsyncMock(
        return_value=VideoSearchPipelineResult(
            url_recognition=VideoURLRecognitionResult(
                source_platform="instagram",
                source_video_id="123456",
                normalized_source_url="https://www.instagram.com/reel/C0123456789/",
                video_sha256="b" * 64,
                duration_seconds=5.0,
                recognition=sample_recog,
                keywords=KeywordSuggestions(
                    primary_keyword="Ao thun cotton",
                    alternative_keywords_vi=[],
                    alternative_keywords_en=[],
                ),
                search_queries=[SearchQuery(keyword="Ao thun cotton", country="VN")],
                processing_time_ms=10.0,
            ),
            product_profile=url_profile,
            executed_query=None,
            search_source="none",
            search_items=[],
            matching=ProductMatchingService().match(url_profile, ()),
        )
    )
    mock_local = AsyncMock()
    mock_local.search = AsyncMock(
        return_value=LocalFirstSearchResponse(
            items=[],
            returned_count=0,
            has_more=False,
            next_cursor=None,
            search_mode="local_only",
            data_source="local",
            freshness_status="empty",
            coverage_status="empty",
            last_observed_at=None,
            upstream_attempted=False,
            upstream_status="not_requested",
            partial_result=False,
            query_fingerprint="d" * 64,
            freshness=FreshnessAssessment(
                status="empty",
                freshness_threshold_seconds=3600,
                note="Empty local scope.",
            ),
            coverage=CoverageAssessment(
                status="empty",
                returned_count=0,
                has_more=False,
                min_results_threshold=1,
                effective_min_results=1,
                scope_description="Local PG",
            ),
        )
    )

    app = create_app()
    app.dependency_overrides[deps.get_current_actor] = lambda: actor
    app.dependency_overrides[deps.get_subscription_service] = lambda: sub_svc
    app.dependency_overrides[deps.get_product_recognition_service] = lambda: mock_recog
    app.dependency_overrides[deps.get_video_recognition_service] = lambda: mock_video
    app.dependency_overrides[deps.get_video_pipeline_service] = lambda: mock_pipeline
    app.dependency_overrides[deps.get_local_search_service] = lambda: mock_local
    # The route must never open the configured production database while this
    # test runs against the isolated PostgreSQL database.
    app.dependency_overrides[deps.get_active_benchmark_registry] = lambda: BenchmarkRegistry()

    buf = BytesIO()
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=csrf_write_headers,
        ) as client:
            # 1. Image search: 20 calls with identical Idempotency-Key -> 1 HTTP 200, 19 HTTP 409, 1 AI call
            statuses = []
            for _ in range(20):
                resp = await client.post(
                    "/api/v1/search/image",
                    headers={"Idempotency-Key": "img-replay-key"},
                    files={"file": ("item.png", png_bytes, "image/png")},
                    data={"country": "VN"},
                )
                statuses.append(resp.status_code)
            assert statuses == [200] + [409] * 19
            assert mock_recog.recognize.await_count == 1

            # Second distinct key succeeds (2/2), third distinct key hits 429 BEFORE AI
            ok2 = await client.post(
                "/api/v1/search/image",
                headers={"Idempotency-Key": "img-distinct-2"},
                files={"file": ("item.png", png_bytes, "image/png")},
                data={"country": "VN"},
            )
            assert ok2.status_code == 200
            assert mock_recog.recognize.await_count == 2

            over_img = await client.post(
                "/api/v1/search/image",
                headers={"Idempotency-Key": "img-distinct-3"},
                files={"file": ("item.png", png_bytes, "image/png")},
                data={"country": "VN"},
            )
            assert over_img.status_code == 429
            assert over_img.json()["error"]["code"] == "IMAGE_RECOGNITION_QUOTA_EXCEEDED"
            assert mock_recog.recognize.await_count == 2

            # Direct service reject_duplicate check also enforces long (>128 char) key normalization
            long_key = "k" * 160
            await sub_svc.consume_customer_quota(
                actor,
                operation_kind="search",
                idempotency_key=long_key,
                reject_duplicate=True,
            )
            with pytest.raises(DuplicateIdempotencyKeyError):
                await sub_svc.consume_customer_quota(
                    actor,
                    operation_kind="search",
                    idempotency_key=long_key,
                    reject_duplicate=True,
                )

            # 2. Video + URL share video_recognition limit=2: duplicate key -> 409, 3rd distinct -> 429
            vid_ok = await client.post(
                "/api/v1/search/video",
                headers={"Idempotency-Key": "vid-replay-key"},
                files={"file": ("clip.mp4", mp4_bytes, "video/mp4")},
                data={"country": "VN"},
            )
            assert vid_ok.status_code == 200
            vid_dup = await client.post(
                "/api/v1/search/video",
                headers={"Idempotency-Key": "vid-replay-key"},
                files={"file": ("clip.mp4", mp4_bytes, "video/mp4")},
                data={"country": "VN"},
            )
            assert vid_dup.status_code == 409
            assert vid_dup.json()["error"]["code"] == "DUPLICATE_IDEMPOTENCY_KEY"
            assert mock_video.recognize.await_count == 1

            url_ok = await client.post(
                "/api/v1/search/url",
                headers={"Idempotency-Key": "url-replay-key"},
                json={"url": "https://www.instagram.com/reel/C0123456789/", "country": "VN"},
            )
            assert url_ok.status_code == 200
            url_dup = await client.post(
                "/api/v1/search/url",
                headers={"Idempotency-Key": "url-replay-key"},
                json={"url": "https://www.instagram.com/reel/C0123456789/", "country": "VN"},
            )
            assert url_dup.status_code == 409
            assert url_dup.json()["error"]["code"] == "DUPLICATE_IDEMPOTENCY_KEY"
            assert mock_pipeline.search_by_url.await_count == 1

            url_over = await client.post(
                "/api/v1/search/url",
                headers={"Idempotency-Key": "url-distinct-3"},
                json={"url": "https://www.instagram.com/reel/C0123456789/", "country": "VN"},
            )
            assert url_over.status_code == 429
            assert url_over.json()["error"]["code"] == "VIDEO_RECOGNITION_QUOTA_EXCEEDED"
            assert mock_pipeline.search_by_url.await_count == 1
    finally:
        app.dependency_overrides.clear()

    summary = await sub_svc.get_usage_summary(actor)
    usage_map = {item.operation_kind: item.used_today for item in summary.operations}
    assert usage_map["image_recognition"] == 2
    assert usage_map["video_recognition"] == 2
    with pytest.raises(ImageRecognitionQuotaExceededError):
        await sub_svc.consume_customer_quota(
            actor,
            operation_kind="image_recognition",
            idempotency_key="after-cap",
            reject_duplicate=True,
        )


@pytest.mark.asyncio
async def test_free_cycle_reserves_last_slot_and_only_settles_success(pg_session_factory):
    now = _Clock(datetime(2026, 12, 2, 16, tzinfo=UTC))
    tx = tx_factory(pg_session_factory)
    settings = Settings(_env_file=None)
    service = SubscriptionService(settings=settings, session_factory=tx, clock=now)
    await service.seed_plans([_sample_plans()[0].model_copy(update={
        "daily_search_limit": None, "cycle_search_limit": 2, "daily_upstream_refresh_limit": 0,
    })])
    auth = AuthService(settings=settings, session_factory=tx, rate_limiter=PostgresRateLimiter(session_factory=tx),
                       explicit_jwt_secret=TEST_JWT_SECRET, clock=now,
                       on_tenant_registered=service.provision_default_free_subscription)
    reg = await auth.register(RegisterRequest(email="cycle@example.com", password="StrongPass123!", full_name="Buyer"))
    actor = AuthenticatedActor(tenant_id=reg.user.tenant_id, user_id=reg.user.user_id,
        session_id=reg.session_id, role=reg.user.role, email=reg.user.email, full_name=reg.user.full_name)

    async def reserve(key):
        return await service.consume_customer_quota(actor, operation_kind="search", idempotency_key=key, reserve_search=True)

    with pytest.raises(RuntimeError, match="local read failed"):
        async with service.metered_local_search(actor, "failed-local"):
            raise RuntimeError("local read failed")
    first = await reserve("first")
    await service.finish_search(first.reservation_id, success=True)
    await service.finish_search(first.reservation_id, success=True)
    await service.finish_search(first.reservation_id, success=False)
    assert (await reserve("first")).duplicate_replayed
    now.advance(days=29)
    last = await reserve("second")
    with pytest.raises(SearchQuotaExceededError):
        await reserve("third")
    await service.finish_search(last.reservation_id, success=False)
    retry = await reserve("second")
    await service.finish_search(retry.reservation_id, success=True)
    usage = await service.get_usage_summary(actor)
    search = next(row for row in usage.operations if row.operation_kind == "search")
    assert search.cycle_used == search.cycle_limit == 2 and search.used_today == 1
    assert search.cycle_resets_at == now() + timedelta(days=1)
    now.advance(days=1)
    assert (await reserve("next-cycle")).remaining_today == 1

@pytest.mark.asyncio
@pytest.mark.parametrize("charge_local", [False, True])
async def test_concurrent_search_admission_has_one_winner(pg_engine, charge_local):
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    tenant, user = uuid4(), uuid4()
    async with factory.begin() as session:
        session.add(Tenant(id=tenant, name="Quota test", slug=str(tenant)))
        await session.flush()
        session.add(User(id=user, tenant_id=tenant, email=f"{user}@example.invalid",
                         full_name="Quota test", password_hash="test-only", role="customer"))

    async def admit(key):
        async with factory.begin() as session:
            return await UsageMeteringRepository(session).reserve_search(
                tenant, user, key, now - timedelta(days=1), now + timedelta(days=1),
                now, 1, charge_local=charge_local,
            )

    try:
        results = await asyncio.gather(admit("a"), admit("b"))
        assert sorted(status for status, _, _ in results) == ["exhausted", "reserved"]
        winner = next(key for key, result in zip(("a", "b"), results) if result[0] == "reserved")
        assert (await admit(winner))[0] == ("replay" if charge_local else "pending")
    finally:
        async with factory.begin() as session:
            await session.execute(delete(Tenant).where(Tenant.id == tenant))
