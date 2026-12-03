"""Admin Benchmark Database, Runtime Policy Configuration, and Audit Log models (TASK 18)."""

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
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument


class BenchmarkRecordRow(UUIDPrimaryKey, TimestampMixin, Base):
    """DB-persisted benchmark configuration backing TASK 11.1 estimation formulas."""

    __tablename__ = "benchmark_records"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('daily_budget', 'cpm', 'frequency', 'ctr', 'conversation_rate', 'cpc', 'cost_per_conversation')",
            name="valid_benchmark_kind",
        ),
        CheckConstraint("rate_unit IN ('fraction', 'percent')", name="valid_rate_unit"),
        CheckConstraint("lower_bound >= 0", name="benchmark_lower_nonneg"),
        CheckConstraint("upper_bound >= lower_bound", name="benchmark_range_order"),
        CheckConstraint(
            "base_value IS NULL OR (base_value >= lower_bound AND base_value <= upper_bound)",
            name="benchmark_base_in_range",
        ),
        CheckConstraint("valid_until > valid_from", name="benchmark_validity_order"),
        Index(
            "ix_benchmark_lookup",
            "kind",
            "geographic_scope",
            "platform",
            "verified",
            "is_revoked",
        ),
    )

    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    geographic_scope: Mapped[str] = mapped_column(String(48), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="meta")
    media_type: Mapped[str | None] = mapped_column(String(16))
    currency: Mapped[str | None] = mapped_column(String(3))
    industry: Mapped[str | None] = mapped_column(String(120))
    ad_objective: Mapped[str | None] = mapped_column(String(120))
    rate_unit: Mapped[str] = mapped_column(String(16), nullable=False, default="fraction")
    lower_bound: Mapped[Decimal] = mapped_column(Numeric(24, 6), nullable=False)
    upper_bound: Mapped[Decimal] = mapped_column(Numeric(24, 6), nullable=False)
    base_value: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    valid_from: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(500), nullable=False)
    methodology: Mapped[str] = mapped_column(String(2000), nullable=False)
    benchmark_version: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_version: Mapped[str] = mapped_column(String(64), nullable=False)
    verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_revoked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoked_reason: Mapped[str | None] = mapped_column(String(500))
    updated_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class AdminPolicyConfigRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Configurable local freshness, collector safety bounds, and retention policies."""

    __tablename__ = "admin_policy_settings"
    __table_args__ = (
        UniqueConstraint("policy_key", name="uq_admin_policy_key"),
        CheckConstraint(
            "freshness_threshold_seconds >= 60 AND freshness_threshold_seconds <= 2592000",
            name="valid_freshness_threshold",
        ),
        CheckConstraint(
            "collector_batch_size >= 1 AND collector_batch_size <= 500",
            name="valid_collector_batch_size",
        ),
        CheckConstraint(
            "collector_max_pages_per_job >= 1 AND collector_max_pages_per_job <= 5",
            name="valid_collector_max_pages",
        ),
        CheckConstraint(
            "collector_max_concurrent_jobs >= 1 AND collector_max_concurrent_jobs <= 16",
            name="valid_collector_concurrency",
        ),
        CheckConstraint(
            "history_retention_days >= 1 AND history_retention_days <= 3650",
            name="valid_history_retention_days",
        ),
        CheckConstraint(
            "retention_batch_size >= 1 AND retention_batch_size <= 500",
            name="valid_retention_batch_size",
        ),
        CheckConstraint(
            "discovery_feed_page_size >= 5 AND discovery_feed_page_size <= 50",
            name="valid_discovery_feed_page_size",
        ),
    )

    policy_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    freshness_threshold_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=86400
    )
    collector_batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    collector_max_pages_per_job: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    collector_max_concurrent_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    history_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    retention_batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    allow_live_refresh_for_paid_tiers: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    discovery_feed_page_size: Mapped[int] = mapped_column(
        Integer, nullable=False, default=20, server_default=text("20")
    )
    discovery_prioritize_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    discovery_prioritize_media: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    discovery_prioritize_recent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    discovery_prioritize_scored: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    discovery_diversity_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    effective_from: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500))
    updated_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class AdminAuditLogRow(UUIDPrimaryKey, Base):
    """Sanitized immutable admin configuration & moderation audit trail."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_created", "created_at"),
        Index("ix_admin_audit_target", "target_type", "target_id"),
    )

    actor_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_email: Mapped[str] = mapped_column(String(320), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    effective_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class DiscoveryTelemetryDailyRow(Base):
    """Aggregate UTC daily telemetry for Shared ADS Discovery serves vs local/gateway routes."""

    __tablename__ = "discovery_telemetry_daily"
    __table_args__ = (
        CheckConstraint(
            "discovery_feed_serves >= 0",
            name="nonneg_discovery_feed_serves",
        ),
        CheckConstraint(
            "local_search_served >= 0",
            name="nonneg_local_search_served",
        ),
        CheckConstraint(
            "gateway_search_served >= 0",
            name="nonneg_gateway_search_served",
        ),
    )

    telemetry_day_utc: Mapped[date] = mapped_column(Date(), primary_key=True)
    discovery_feed_serves: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    local_search_served: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    gateway_search_served: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, server_default=text("now()")
    )
