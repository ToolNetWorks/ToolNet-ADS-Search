"""TASK 16 PostgreSQL 17 integration tests: Subscriptions, Quota Metering, SePay & Media Ledger."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.core.config import Settings
from backend.app.repositories import PostgresMediaDownloadLedger
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.media_download import MediaDownloadRequestRecord
from backend.app.services.auth import AuthService, PostgresRateLimiter, RegisterRequest
from backend.app.services.media.downloads.exceptions import (
    MediaDownloadConcurrencyError,
)
from backend.app.services.subscriptions import (
    CheckoutIntentRequest,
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
