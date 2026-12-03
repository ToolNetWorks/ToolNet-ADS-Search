"""Configurable Subscription, Quota Metering, and SePay Webhook schemas (TASK 16)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.campaign import CampaignEntitlementSpec
from backend.app.schemas.history_favorites import UserActivityEntitlementSpec
from backend.app.schemas.media_download import MediaDownloadEntitlementSpec

UsageOperationKind = Literal[
    "search",
    "image_recognition",
    "video_recognition",
    "upstream_refresh",
    "media_download",
]
SubscriptionStatus = Literal["active", "expired", "canceled", "pending_payment"]


class SubscriptionPlanCreate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_code: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]{1,63}$")
    display_name: str = Field(min_length=1, max_length=120)
    tier_order: int = Field(default=0, ge=0, le=1000)
    billing_cycle_days: int = Field(default=30, ge=1, le=3650)
    price_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    currency: str = Field(default="VND", pattern=r"^[A-Z]{3}$")
    is_active: bool = True
    is_public: bool = True

    cycle_search_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_search_limit: int | None = Field(default=10, ge=0, le=1_000_000)
    daily_image_recognition_limit: int | None = Field(default=3, ge=0, le=1_000_000)
    daily_video_recognition_limit: int | None = Field(default=1, ge=0, le=1_000_000)
    daily_upstream_refresh_limit: int | None = Field(default=2, ge=0, le=1_000_000)
    daily_media_download_limit: int | None = Field(default=5, ge=0, le=1_000_000)

    can_use_advanced_filters: bool = False
    can_use_competitor_analytics: bool = False
    can_use_campaign_builder: bool = False
    can_export_campaign_plan: bool = False
    can_use_search_history: bool = True
    can_rerun_history_queries: bool = True
    can_save_favorites: bool = True
    can_manage_collections: bool = True
    can_download_video: bool = False
    can_download_image: bool = True
    can_download_thumbnail: bool = True
    can_refresh_expired_media_url: bool = False

    history_retention_days: int | None = Field(default=30, ge=1, le=3650)
    max_history_entries: int | None = Field(default=200, ge=0, le=1_000_000)
    max_saved_favorites: int | None = Field(default=50, ge=0, le=1_000_000)
    max_collections: int | None = Field(default=3, ge=0, le=10_000)
    max_saved_drafts: int | None = Field(default=5, ge=0, le=100_000)
    max_media_declared_bytes: int | None = Field(default=52_428_800, ge=1, le=1_073_741_824)
    max_concurrent_media_requests: int = Field(default=2, ge=1, le=64)
    fair_use_rpm: int = Field(default=30, ge=1, le=10_000)
    effective_from: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)


class SubscriptionPlanUpdate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    tier_order: int | None = Field(default=None, ge=0, le=1000)
    billing_cycle_days: int | None = Field(default=None, ge=1, le=3650)
    price_amount: Decimal | None = Field(default=None, ge=0)
    is_active: bool | None = None
    is_public: bool | None = None
    cycle_search_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_search_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_image_recognition_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_video_recognition_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_upstream_refresh_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_media_download_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    can_use_advanced_filters: bool | None = None
    can_use_competitor_analytics: bool | None = None
    can_use_campaign_builder: bool | None = None
    can_export_campaign_plan: bool | None = None
    can_use_search_history: bool | None = None
    can_rerun_history_queries: bool | None = None
    can_save_favorites: bool | None = None
    can_manage_collections: bool | None = None
    can_download_video: bool | None = None
    can_download_image: bool | None = None
    can_download_thumbnail: bool | None = None
    can_refresh_expired_media_url: bool | None = None
    history_retention_days: int | None = Field(default=None, ge=1, le=3650)
    max_history_entries: int | None = Field(default=None, ge=0, le=1_000_000)
    max_saved_favorites: int | None = Field(default=None, ge=0, le=1_000_000)
    max_collections: int | None = Field(default=None, ge=0, le=10_000)
    max_saved_drafts: int | None = Field(default=None, ge=0, le=100_000)
    max_media_declared_bytes: int | None = Field(default=None, ge=1, le=1_073_741_824)
    max_concurrent_media_requests: int | None = Field(default=None, ge=1, le=64)
    fair_use_rpm: int | None = Field(default=None, ge=1, le=10_000)
    notes: str | None = Field(default=None, max_length=500)


class SubscriptionPlanSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_id: UUID
    plan_code: str
    display_name: str
    tier_order: int
    billing_cycle_days: int
    price_amount: Decimal
    currency: str
    is_active: bool
    is_public: bool
    cycle_search_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_search_limit: int | None
    daily_image_recognition_limit: int | None
    daily_video_recognition_limit: int | None
    daily_upstream_refresh_limit: int | None
    daily_media_download_limit: int | None
    can_use_advanced_filters: bool
    can_use_competitor_analytics: bool
    can_use_campaign_builder: bool
    can_export_campaign_plan: bool
    can_use_search_history: bool
    can_rerun_history_queries: bool
    can_save_favorites: bool
    can_manage_collections: bool
    can_download_video: bool
    can_download_image: bool
    can_download_thumbnail: bool
    can_refresh_expired_media_url: bool
    history_retention_days: int | None
    max_history_entries: int | None
    max_saved_favorites: int | None
    max_collections: int | None
    max_saved_drafts: int | None
    max_media_declared_bytes: int | None
    max_concurrent_media_requests: int
    fair_use_rpm: int
    effective_from: AwareDatetime | None = None
    notes: str | None = None


class TenantSubscriptionSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    subscription_id: UUID | None = None
    tenant_id: UUID
    status: SubscriptionStatus
    starts_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    plan: SubscriptionPlanSummary
    unlimited_fair_use_note: str = (
        "All tiers remain subject to fair-use rate limits, concurrency bounds, and upstream provider quota availability."
    )


class ResolvedEntitlementSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    plan_code: str
    subscription_status: SubscriptionStatus
    can_use_advanced_filters: bool
    can_use_competitor_analytics: bool
    cycle_search_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    daily_search_limit: int | None
    daily_image_recognition_limit: int | None
    daily_video_recognition_limit: int | None
    daily_upstream_refresh_limit: int | None
    daily_media_download_limit: int | None
    fair_use_rpm: int
    history_favorites: UserActivityEntitlementSpec
    campaign: CampaignEntitlementSpec
    media_download: MediaDownloadEntitlementSpec


class QuotaConsumptionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    operation_kind: UsageOperationKind
    usage_day_utc: date
    used_today: int = Field(ge=0)
    daily_limit: int | None = None
    remaining_today: int | None = None
    duplicate_replayed: bool = False
    reservation_id: UUID | None = None
    uses_cycle: bool = False


class OperationUsageSummary(BaseModel):
    cycle_used: int | None = None
    cycle_limit: int | None = None
    cycle_resets_at: datetime | None = None

    model_config = ConfigDict(frozen=True)

    operation_kind: UsageOperationKind
    used_today: int = Field(ge=0)
    daily_limit: int | None = None
    remaining_today: int | None = None


class WorkspaceUsageSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: UUID
    user_id: UUID
    usage_day_utc: date
    plan_code: str
    operations: tuple[OperationUsageSummary, ...]


class CheckoutIntentRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_code: str = Field(min_length=2, max_length=64)

    @field_validator("plan_code")
    @classmethod
    def norm_code(cls, value: str) -> str:
        return value.strip().casefold()


class CheckoutOrderResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    transaction_id: UUID
    order_code: str
    plan_code: str
    amount_expected: Decimal
    currency: str
    status: str
    expires_at: AwareDatetime
    payment_instruction: str


class SePayWebhookPayload(BaseModel):
    """Sanitized SePay payment notification contract verified by backend secret."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    id: int | str
    gateway: str | None = None
    transactionDate: str | None = None
    accountNumber: str | None = None
    code: str | None = None
    content: str | None = None
    transferType: Literal["in", "out"] = "in"
    transferAmount: Decimal = Field(gt=0)
    referenceCode: str | None = None


class WebhookProcessResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["processed", "duplicate_ignored", "unmatched", "rejected"]
    order_code: str | None = None
    transaction_status: str | None = None
    subscription_status: str | None = None
