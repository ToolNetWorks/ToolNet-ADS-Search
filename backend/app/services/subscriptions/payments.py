"""SePay checkout intent creation and idempotent webhook verification (TASK 16)."""

from __future__ import annotations

import hmac
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.db.session import session_transaction
from backend.app.repositories.subscriptions import (
    PaymentRepository,
    SubscriptionRepository,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.subscriptions.exceptions import (
    PaymentDisabledError,
    PaymentOrderInvalidError,
    PaymentWebhookVerificationError,
    SubscriptionPlanNotFoundError,
)
from backend.app.services.subscriptions.schemas import (
    CheckoutIntentRequest,
    CheckoutOrderResponse,
    SePayWebhookPayload,
    WebhookProcessResult,
)
from backend.app.services.subscriptions.service import SubscriptionService

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
_ORDER_CODE_RE = re.compile(r"\bTN[A-Z0-9]{10,20}\b")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _extract_order_code(payload: SePayWebhookPayload) -> str | None:
    if payload.code and _ORDER_CODE_RE.fullmatch(payload.code.strip().upper()):
        return payload.code.strip().upper()
    if payload.content:
        match = _ORDER_CODE_RE.search(payload.content.upper())
        if match:
            return match.group(0)
    return None


class PaymentService:
    """Offline-capable SePay checkout & idempotent payment webhook reconciliation."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session_factory: SessionFactory | None = None,
        explicit_webhook_secret: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._explicit_webhook_secret = explicit_webhook_secret
        self._clock = clock or _utc_now

    def _verify_webhook_secret(self, authorization_header: str | None) -> None:
        expected_secret = self._explicit_webhook_secret or (
            self.settings.sepay_webhook_secret.get_secret_value()
            if self.settings.sepay_webhook_secret is not None
            else ""
        )
        expected = expected_secret.strip()
        if not expected:
            raise ConfigurationError()
        if not authorization_header or not authorization_header.strip():
            raise PaymentWebhookVerificationError()
        raw = authorization_header.strip()
        scheme, _, token = raw.partition(" ")
        if scheme.casefold() not in {"apikey", "bearer"} or not token:
            raise PaymentWebhookVerificationError()
        if not hmac.compare_digest(token.strip(), expected):
            raise PaymentWebhookVerificationError()

    async def create_checkout_intent(
        self, actor: AuthenticatedActor, payload: CheckoutIntentRequest
    ) -> CheckoutOrderResponse:
        if not self.settings.payment_enabled and not self._explicit_webhook_secret:
            raise PaymentDisabledError()
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            plan = await SubscriptionRepository(session).get_plan_by_code(
                payload.plan_code
            )
            if plan is None or not plan.is_active or not plan.is_public:
                raise SubscriptionPlanNotFoundError()
            if Decimal(plan.price_amount) <= 0:
                raise PaymentOrderInvalidError()
            order_code = f"TN{uuid4().hex[:12].upper()}"
            expires_at = now + timedelta(hours=24)
            tx = await PaymentRepository(session).create_transaction(
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                plan_id=plan.id,
                order_code=order_code,
                provider="sepay",
                amount_expected=Decimal(plan.price_amount),
                currency=plan.currency,
                expires_at=expires_at,
            )
            return CheckoutOrderResponse(
                transaction_id=tx.id,
                order_code=tx.order_code,
                plan_code=plan.plan_code,
                amount_expected=Decimal(tx.amount_expected),
                currency=tx.currency,
                status=tx.status,
                expires_at=tx.expires_at,
                payment_instruction=f"Transfer exact amount {tx.amount_expected} {tx.currency} with content {tx.order_code}.",
            )

    async def process_sepay_webhook(
        self,
        *,
        authorization_header: str | None,
        payload: SePayWebhookPayload,
    ) -> WebhookProcessResult:
        if not self.settings.payment_enabled and not self._explicit_webhook_secret:
            raise PaymentDisabledError()
        self._verify_webhook_secret(authorization_header)
        now = self._clock().astimezone(UTC)
        ext_id = str(payload.id).strip()
        order_code = _extract_order_code(payload)
        sanitized_summary = {
            "gateway": payload.gateway,
            "transferType": payload.transferType,
            "referenceCode": payload.referenceCode,
            "order_code": order_code,
        }

        async with self._session_factory() as session:
            pay_repo = PaymentRepository(session)
            sub_repo = SubscriptionRepository(session)

            if payload.transferType != "in":
                is_new = await pay_repo.record_webhook_event_if_new(
                    provider="sepay",
                    external_event_id=ext_id,
                    order_code=order_code,
                    processing_status="rejected",
                    amount_received=payload.transferAmount,
                    summary_payload=sanitized_summary,
                    error_reason="non_inbound_transfer",
                    received_at=now,
                )
                return WebhookProcessResult(
                    status="rejected" if is_new else "duplicate_ignored",
                    order_code=order_code,
                )

            tx = await pay_repo.get_by_order_code(order_code) if order_code else None
            if tx is None:
                is_new = await pay_repo.record_webhook_event_if_new(
                    provider="sepay",
                    external_event_id=ext_id,
                    order_code=order_code,
                    processing_status="unmatched",
                    amount_received=payload.transferAmount,
                    summary_payload=sanitized_summary,
                    error_reason="order_not_found",
                    received_at=now,
                )
                return WebhookProcessResult(
                    status="unmatched" if is_new else "duplicate_ignored",
                    order_code=order_code,
                )

            is_new = await pay_repo.record_webhook_event_if_new(
                provider="sepay",
                external_event_id=ext_id,
                order_code=order_code,
                processing_status="processed",
                amount_received=payload.transferAmount,
                summary_payload=sanitized_summary,
                error_reason=None,
                received_at=now,
            )
            if not is_new:
                return WebhookProcessResult(
                    status="duplicate_ignored",
                    order_code=tx.order_code,
                    transaction_status=tx.status,
                )

            if tx.status == "paid":
                return WebhookProcessResult(
                    status="duplicate_ignored",
                    order_code=tx.order_code,
                    transaction_status=tx.status,
                )

            if Decimal(payload.transferAmount) < Decimal(tx.amount_expected):
                tx.status = "amount_mismatch"
                tx.amount_paid = payload.transferAmount
                tx.external_reference = payload.referenceCode
                tx.updated_at = now
                await session.flush()
                return WebhookProcessResult(
                    status="rejected",
                    order_code=tx.order_code,
                    transaction_status=tx.status,
                )

            plan = await sub_repo.get_plan_by_id(tx.plan_id)
            if plan is None:
                raise SubscriptionPlanNotFoundError()

            tx.status = "paid"
            tx.amount_paid = payload.transferAmount
            tx.external_reference = payload.referenceCode
            tx.paid_at = now
            tx.updated_at = now

            current_pair = await sub_repo.get_active_subscription(tx.tenant_id)
            if current_pair is not None and current_pair[0].plan_id == plan.id:
                existing_sub = current_pair[0]
                _, new_expiry = (
                    SubscriptionService.activate_or_extend_subscription_in_session(
                        existing=existing_sub, plan=plan, now=now
                    )
                )
                await sub_repo.extend_subscription_expiry(
                    subscription_id=existing_sub.id, new_expires_at=new_expiry, now=now
                )
            else:
                await sub_repo.expire_or_cancel_previous(
                    tenant_id=tx.tenant_id, new_status="canceled", now=now
                )
                _, new_expiry = (
                    SubscriptionService.activate_or_extend_subscription_in_session(
                        existing=None, plan=plan, now=now
                    )
                )
                await sub_repo.create_subscription(
                    tenant_id=tx.tenant_id,
                    plan_id=plan.id,
                    status="active",
                    starts_at=now,
                    expires_at=new_expiry,
                    source_reference=f"sepay:{tx.order_code}",
                )

            return WebhookProcessResult(
                status="processed",
                order_code=tx.order_code,
                transaction_status="paid",
                subscription_status="active",
            )
