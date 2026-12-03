"""Subscription plan, tenant entitlement, usage metering, and SePay models (TASK 16)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument


class SubscriptionPlanRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Configurable subscription tiers (Free / Basic / Pro / Unlimited); never hardcoded."""

    __tablename__ = "subscription_plans"
    __table_args__ = (
        UniqueConstraint("plan_code", name="subscription_plan_code_unique"),
        CheckConstraint("length(trim(plan_code)) > 0", name="sub_plan_code_nonempty"),
        CheckConstraint("billing_cycle_days >= 1", name="sub_plan_cycle_positive"),
        CheckConstraint("price_amount >= 0", name="sub_plan_price_nonneg"),
        CheckConstraint("length(currency) = 3", name="sub_plan_currency_len"),
        CheckConstraint("fair_use_rpm >= 1", name="sub_plan_rpm_positive"),
        CheckConstraint("max_concurrent_media_requests >= 1", name="sub_plan_concurrency_positive"),
    )

    plan_code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    tier_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    billing_cycle_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")
    price_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2), nullable=False, server_default="0.00"
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="VND")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

    cycle_search_limit: Mapped[int | None] = mapped_column(Integer)

    # Daily quotas (NULL means unlimited within fair-use / provider limits)
    daily_search_limit: Mapped[int | None] = mapped_column(Integer)
    daily_image_recognition_limit: Mapped[int | None] = mapped_column(Integer)
    daily_video_recognition_limit: Mapped[int | None] = mapped_column(Integer)
    daily_upstream_refresh_limit: Mapped[int | None] = mapped_column(Integer)
    daily_media_download_limit: Mapped[int | None] = mapped_column(Integer)

    # Feature flags
    can_use_advanced_filters: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    can_use_competitor_analytics: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    can_use_campaign_builder: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    can_export_campaign_plan: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    can_use_search_history: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_rerun_history_queries: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_save_favorites: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_manage_collections: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_download_video: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    can_download_image: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_download_thumbnail: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    can_refresh_expired_media_url: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )

    # Capacity & fair-use caps
    history_retention_days: Mapped[int | None] = mapped_column(Integer)
    max_history_entries: Mapped[int | None] = mapped_column(Integer)
    max_saved_favorites: Mapped[int | None] = mapped_column(Integer)
    max_collections: Mapped[int | None] = mapped_column(Integer)
    max_saved_drafts: Mapped[int | None] = mapped_column(Integer)
    max_media_declared_bytes: Mapped[int | None] = mapped_column(BigInteger)
    max_concurrent_media_requests: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="2"
    )
    fair_use_rpm: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")
    effective_from: Mapped[datetime | None] = mapped_column(UTCDateTime())
    notes: Mapped[str | None] = mapped_column(String(500))


class TenantSubscriptionRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Active or historical subscription assignment for one Tenant workspace."""

    __tablename__ = "tenant_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'expired', 'canceled', 'pending_payment')",
            name="valid_tenant_subscription_status",
        ),
        Index("ix_tenant_subscriptions_tenant_status", "tenant_id", "status", "expires_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    plan_id: Mapped[UUID] = mapped_column(
        ForeignKey("subscription_plans.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="active")
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    canceled_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    auto_renew: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    source_reference: Mapped[str | None] = mapped_column(String(128))


class UsageDailyCounterRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Atomic UTC daily quota counter per customer and operation kind."""

    __tablename__ = "usage_daily_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            "usage_day_utc",
            "operation_kind",
            name="usage_daily_counter_identity",
        ),
        CheckConstraint(
            "operation_kind IN ('search', 'image_recognition', 'video_recognition', 'upstream_refresh', 'media_download')",
            name="usage_daily_valid_op",
        ),
        CheckConstraint("used_count >= 0", name="usage_daily_nonneg_count"),
        Index("ix_usage_daily_counters_day", "usage_day_utc", "operation_kind"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    usage_day_utc: Mapped[date] = mapped_column(Date(), nullable=False)
    operation_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class UsageLedgerEntryRow(UUIDPrimaryKey, Base):
    """Idempotent audit log separating customer metering from upstream provider credit spend."""

    __tablename__ = "usage_ledger_entries"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "operation_kind",
            "idempotency_key",
            name="usage_ledger_idempotency_unique",
        ),
        CheckConstraint(
            "operation_kind IN ('search', 'image_recognition', 'video_recognition', 'upstream_refresh', 'media_download')",
            name="usage_ledger_valid_op",
        ),
        CheckConstraint("units_consumed >= 0", name="usage_ledger_nonneg_units"),
        CheckConstraint("upstream_requests_made >= 0", name="usage_ledger_nonneg_upstream"),
        CheckConstraint("ai_requests_made >= 0", name="usage_ledger_nonneg_ai"),
        Index("ix_usage_ledger_tenant_recorded", "tenant_id", "recorded_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    usage_day_utc: Mapped[date] = mapped_column(Date(), nullable=False)
    operation_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    units_consumed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    upstream_requests_made: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    ai_requests_made: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    provider_name: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, server_default="charged")
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class MediaDownloadLedgerRow(UUIDPrimaryKey, Base):
    """Persistent TASK 04.4 download authorization vs client completion tracking."""

    __tablename__ = "media_download_ledger_events"
    __table_args__ = (
        CheckConstraint(
            "asset_kind IN ('video', 'image', 'thumbnail')",
            name="dl_ledger_valid_asset_kind",
        ),
        CheckConstraint(
            "delivery_method IN ('DIRECT_CDN_DOWNLOAD', 'HTTP_302_REDIRECT')",
            name="dl_ledger_valid_delivery_method",
        ),
        CheckConstraint(
            "event_type IN ('authorized', 'pre_auth_rejected')",
            name="dl_ledger_valid_event_type",
        ),
        CheckConstraint(
            "client_completion_status IN ('unknown_external_cdn', 'reported_by_client', 'aborted_before_authorize')",
            name="dl_ledger_valid_completion_status",
        ),
        Index(
            "ix_dl_ledger_tenant_user_day",
            "tenant_id",
            "user_id",
            "usage_day_utc",
            "event_type",
        ),
    )

    tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE")
    )
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    library_id: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    delivery_method: Mapped[str] = mapped_column(String(32), nullable=False)
    media_host: Mapped[str] = mapped_column(String(253), nullable=False)
    usage_day_utc: Mapped[date] = mapped_column(Date(), nullable=False)
    counted_against_quota: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    client_completion_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="unknown_external_cdn"
    )
    reason_code: Mapped[str | None] = mapped_column(String(64))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class PaymentTransactionRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Customer checkout orders settled idempotently via SePay webhooks."""

    __tablename__ = "payment_transactions"
    __table_args__ = (
        UniqueConstraint("order_code", name="payment_order_code_unique"),
        CheckConstraint("amount_expected > 0", name="payment_amount_expected_pos"),
        CheckConstraint(
            "status IN ('pending', 'paid', 'amount_mismatch', 'expired', 'canceled')",
            name="payment_valid_status",
        ),
        Index("ix_payment_tx_tenant_created", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_id: Mapped[UUID] = mapped_column(
        ForeignKey("subscription_plans.id", ondelete="RESTRICT"), nullable=False
    )
    order_code: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, server_default="sepay")
    amount_expected: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    amount_paid: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="VND")
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="pending")
    external_reference: Mapped[str | None] = mapped_column(String(128))
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class PaymentWebhookEventRow(UUIDPrimaryKey, Base):
    """Idempotent webhook deduplication ledger preserving non-secret payload summary."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "external_event_id", name="payment_webhook_event_unique"),
        CheckConstraint(
            "processing_status IN ('processed', 'duplicate_ignored', 'unmatched', 'rejected')",
            name="payment_webhook_valid_status",
        ),
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    external_event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    order_code: Mapped[str | None] = mapped_column(String(64))
    processing_status: Mapped[str] = mapped_column(String(24), nullable=False)
    amount_received: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    summary_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False, default=dict
    )
    error_reason: Mapped[str | None] = mapped_column(Text())
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
