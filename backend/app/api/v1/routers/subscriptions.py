"""Subscription plans, usage tracking, SePay checkout, and webhook routes (TASK 16)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from backend.app.api.v1.deps import (
    get_current_actor,
    get_payment_service,
    get_subscription_service,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.subscriptions import (
    CheckoutIntentRequest,
    CheckoutOrderResponse,
    PaymentService,
    SePayWebhookPayload,
    SubscriptionPlanSummary,
    SubscriptionService,
    TenantSubscriptionSummary,
    WebhookProcessResult,
    WorkspaceUsageSummary,
)

subscriptions_router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])
webhooks_router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@subscriptions_router.get("/plans", response_model=tuple[SubscriptionPlanSummary, ...])
async def list_public_plans(
    service: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> tuple[SubscriptionPlanSummary, ...]:
    """Return active public subscription tiers configured in PostgreSQL."""
    return await service.list_plans(include_inactive=False, include_private=False)


@subscriptions_router.get("/me", response_model=TenantSubscriptionSummary | None)
async def get_my_subscription(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> TenantSubscriptionSummary | None:
    return await service.get_tenant_subscription(actor.tenant_id)


@subscriptions_router.get("/usage", response_model=WorkspaceUsageSummary)
async def get_my_usage(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> WorkspaceUsageSummary:
    return await service.get_usage_summary(actor)


@subscriptions_router.post(
    "/checkout",
    response_model=CheckoutOrderResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_checkout_order(
    payload: CheckoutIntentRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    payments: Annotated[PaymentService, Depends(get_payment_service)],
) -> CheckoutOrderResponse:
    return await payments.create_checkout_intent(actor, payload)


@webhooks_router.post("/sepay", response_model=WebhookProcessResult)
async def sepay_payment_webhook(
    payload: SePayWebhookPayload,
    payments: Annotated[PaymentService, Depends(get_payment_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> WebhookProcessResult:
    return await payments.process_sepay_webhook(
        authorization_header=authorization, payload=payload
    )
