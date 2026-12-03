"""Offline unit tests for TASK 16 Subscriptions, Entitlements, Quota Errors, and SePay Webhooks."""

from __future__ import annotations

from contextlib import asynccontextmanager

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError

from backend.app.api.v1 import deps
from backend.app.core.config import Settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.main import create_app
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.subscriptions import (
    ImageRecognitionQuotaExceededError,
    PaymentService,
    PaymentWebhookVerificationError,
    SearchQuotaExceededError,
    SePayWebhookPayload,
    SubscriptionExpiredError,
    SubscriptionPlanCreate,
    SubscriptionPlanSummary,
    UpstreamProviderQuotaExhaustedError,
    UpstreamRefreshQuotaExceededError,
    VideoRecognitionQuotaExceededError,
    WebhookProcessResult,
)
from backend.app.services.subscriptions.exceptions import PaymentDisabledError
from backend.app.services.subscriptions.payments import _extract_order_code
from backend.app.services.subscriptions.schemas import CheckoutIntentRequest
from backend.app.services.subscriptions.service import (
    _fail_closed_entitlements,
    _plan_to_entitlements,
)

FIXED_NOW = datetime(2026, 12, 2, 18, 0, 0, tzinfo=UTC)


def test_configurable_plan_schema_allows_unlimited_none_and_rejects_invalid_values() -> (
    None
):
    unlimited = SubscriptionPlanCreate(
        plan_code="unlimited_pro",
        display_name="Unlimited Pro",
        price_amount=Decimal(990000),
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
        fair_use_rpm=120,
    )
    assert unlimited.daily_search_limit is None
    assert unlimited.fair_use_rpm == 120

    with pytest.raises(PydanticValidationError):
        SubscriptionPlanCreate(
            plan_code="bad-neg",
            display_name="Invalid",
            price_amount=Decimal(-1),
        )

    with pytest.raises(PydanticValidationError):
        SubscriptionPlanCreate(
            plan_code="Bad Upper!",
            display_name="Invalid Code",
        )


def test_entitlement_projection_gates_expired_and_fail_closed_workspaces() -> None:
    unsub = _fail_closed_entitlements()
    assert unsub.plan_code == "unsubscribed"
    assert unsub.subscription_status == "expired"
    assert unsub.daily_search_limit == 0
    assert unsub.can_use_advanced_filters is False
    assert unsub.campaign.can_use_campaign_builder is False
    assert unsub.media_download.can_download_image is False
    assert unsub.history_favorites.can_save_favorites is False

    pro_summary = SubscriptionPlanSummary(
        plan_id=uuid4(),
        plan_code="pro",
        display_name="Pro",
        tier_order=20,
        billing_cycle_days=30,
        price_amount=Decimal(490000),
        currency="VND",
        is_active=True,
        is_public=True,
        daily_search_limit=500,
        daily_image_recognition_limit=100,
        daily_video_recognition_limit=50,
        daily_upstream_refresh_limit=80,
        daily_media_download_limit=200,
        can_use_advanced_filters=True,
        can_use_competitor_analytics=True,
        can_use_campaign_builder=True,
        can_export_campaign_plan=True,
        can_use_search_history=True,
        can_rerun_history_queries=True,
        can_save_favorites=True,
        can_manage_collections=True,
        can_download_video=True,
        can_download_image=True,
        can_download_thumbnail=True,
        can_refresh_expired_media_url=True,
        history_retention_days=180,
        max_history_entries=5000,
        max_saved_favorites=1000,
        max_collections=50,
        max_saved_drafts=100,
        max_media_declared_bytes=104_857_600,
        max_concurrent_media_requests=4,
        fair_use_rpm=90,
    )
    active_ent = _plan_to_entitlements(pro_summary, status="active")
    assert active_ent.can_use_advanced_filters is True
    assert active_ent.campaign.can_use_campaign_builder is True
    assert active_ent.media_download.can_download_video is True
    assert active_ent.daily_search_limit == 500

    expired_ent = _plan_to_entitlements(pro_summary, status="expired")
    assert expired_ent.subscription_status == "expired"
    assert expired_ent.daily_search_limit == 0
    assert expired_ent.can_use_advanced_filters is False
    assert expired_ent.campaign.can_use_campaign_builder is False
    assert expired_ent.media_download.can_download_video is False


def test_quota_and_provider_error_codes_remain_distinct() -> None:
    assert SearchQuotaExceededError().code == "SEARCH_QUOTA_EXCEEDED"
    assert (
        ImageRecognitionQuotaExceededError().code == "IMAGE_RECOGNITION_QUOTA_EXCEEDED"
    )
    assert (
        VideoRecognitionQuotaExceededError().code == "VIDEO_RECOGNITION_QUOTA_EXCEEDED"
    )
    assert UpstreamRefreshQuotaExceededError().code == "UPSTREAM_REFRESH_QUOTA_EXCEEDED"
    assert UpstreamProviderQuotaExhaustedError().code == "PROVIDER_QUOTA_EXHAUSTED"
    assert SubscriptionExpiredError().code == "SUBSCRIPTION_EXPIRED"
    assert PaymentWebhookVerificationError().code == "PAYMENT_WEBHOOK_UNAUTHORIZED"


def test_sepay_order_code_extraction_and_secret_verification() -> None:
    payload_from_code = SePayWebhookPayload(
        id=101,
        code=" tn123456abcdef ",
        content="noise",
        transferType="in",
        transferAmount=Decimal(199000),
    )
    assert _extract_order_code(payload_from_code) == "TN123456ABCDEF"

    payload_from_content = SePayWebhookPayload(
        id="evt-202",
        code=None,
        content="MBBANK CK THANH TOAN DON TNABCD1234EF56 TOOLNET",
        transferType="in",
        transferAmount=Decimal(199000),
    )
    assert _extract_order_code(payload_from_content) == "TNABCD1234EF56"

    unconfigured = PaymentService(settings=Settings(_env_file=None))  # type: ignore[call-arg]
    with pytest.raises(ConfigurationError):
        unconfigured._verify_webhook_secret("Apikey anything")

    configured = PaymentService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        explicit_webhook_secret="my-sepay-secret-key",
    )
    with pytest.raises(PaymentWebhookVerificationError):
        configured._verify_webhook_secret(None)
    with pytest.raises(PaymentWebhookVerificationError):
        configured._verify_webhook_secret("Basic my-sepay-secret-key")
    with pytest.raises(PaymentWebhookVerificationError):
        configured._verify_webhook_secret("Apikey wrong-secret")

    configured._verify_webhook_secret("Apikey my-sepay-secret-key")
    configured._verify_webhook_secret("Bearer my-sepay-secret-key")


@pytest.mark.asyncio
async def test_checkout_and_webhook_are_disabled_without_payment_secret() -> None:
    service = PaymentService(settings=Settings(_env_file=None))
    actor = AuthenticatedActor(
        tenant_id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        role="customer",
        email="customer@example.com",
        full_name="Customer",
    )
    checkout = CheckoutIntentRequest(plan_code="pro")
    webhook = SePayWebhookPayload(
        id="evt", transferType="in", transferAmount=Decimal(100)
    )
    assert service.settings.payment_enabled is False
    with pytest.raises(PaymentDisabledError):
        await service.create_checkout_intent(actor, checkout)
    with pytest.raises(PaymentDisabledError):
        await service.process_sepay_webhook(authorization_header=None, payload=webhook)

    configured = Settings(_env_file=None, sepay_webhook_secret="configured")
    assert configured.payment_enabled is True


def test_subscription_and_webhook_api_v1_routes_offline(csrf_write_headers) -> None:
    app = create_app()
    with TestClient(app, headers=csrf_write_headers) as client:
        for method, path in [
            ("GET", "/api/v1/subscriptions/me"),
            ("GET", "/api/v1/subscriptions/usage"),
            ("POST", "/api/v1/subscriptions/checkout"),
        ]:
            resp = client.request(method, path)
            assert resp.status_code == 401
            assert resp.json()["error"]["code"] == "AUTHENTICATION_ERROR"

        # Webhook fails closed when SEPAY_WEBHOOK_SECRET is missing (500 CONFIGURATION_ERROR)
        # or 401 when mocked secret fails.
        mock_sub = AsyncMock()
        @asynccontextmanager
        async def local_quota(*_):
            await mock_sub.consume_customer_quota()
            yield None

        mock_sub.metered_local_search = local_quota
        mock_sub.list_plans = AsyncMock(return_value=())
        mock_sub.consume_customer_quota = AsyncMock(
            side_effect=SearchQuotaExceededError()
        )

        mock_pay = AsyncMock()
        mock_pay.process_sepay_webhook = AsyncMock(
            return_value=WebhookProcessResult(
                status="processed", order_code="TN1234567890AB"
            )
        )

        actor = AuthenticatedActor(
            tenant_id=uuid4(),
            user_id=uuid4(),
            session_id=uuid4(),
            role="customer",
            email="u@example.com",
            full_name="Tester",
        )
        app.dependency_overrides[deps.get_subscription_service] = lambda: mock_sub
        app.dependency_overrides[deps.get_payment_service] = lambda: mock_pay
        app.dependency_overrides[deps.get_current_actor] = lambda: actor
        app.dependency_overrides[deps.get_actor_entitlements] = lambda: (
            deps.ActorEntitlementBundle(
                plan_code="free", can_use_advanced_filters=False
            )
        )
        app.dependency_overrides[deps.get_local_search_service] = lambda: AsyncMock()
        try:
            plans_resp = client.get("/api/v1/subscriptions/plans")
            assert plans_resp.status_code == 200
            assert plans_resp.json() == []

            wh_resp = client.post(
                "/api/v1/webhooks/sepay",
                headers={"Authorization": "Apikey any"},
                json={"id": 55, "transferType": "in", "transferAmount": "490000"},
            )
            assert wh_resp.status_code == 200
            assert wh_resp.json()["status"] == "processed"

            # Free tier cannot use advanced filters -> 403 before consuming quota
            adv_resp = client.post(
                "/api/v1/search/local",
                json={"keyword": "serum", "filters": {"burst_index_min": 2.0}},
            )
            assert adv_resp.status_code == 403

            # Exhausted customer quota -> 429 SEARCH_QUOTA_EXCEEDED
            quota_resp = client.post(
                "/api/v1/search/local",
                headers={"Idempotency-Key": "req-1"},
                json={"keyword": "serum"},
            )
            assert quota_resp.status_code == 429
            assert quota_resp.json()["error"]["code"] == "SEARCH_QUOTA_EXCEEDED"

            # Exhausted upstream provider quota -> 503 PROVIDER_QUOTA_EXHAUSTED
            mock_sub.consume_customer_quota = AsyncMock(
                side_effect=UpstreamProviderQuotaExhaustedError()
            )
            provider_resp = client.post(
                "/api/v1/search/local",
                headers={"Idempotency-Key": "req-2"},
                json={"keyword": "serum"},
            )
            assert provider_resp.status_code == 503
            assert provider_resp.json()["error"]["code"] == "PROVIDER_QUOTA_EXHAUSTED"
        finally:
            app.dependency_overrides.clear()
