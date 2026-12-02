"""Source metric evidence and separately persisted ToolNet modelled estimates."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument


class AdvertisementMetricEvidence(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "advertisement_metric_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["advertisement_id", "source_provider"],
            ["advertisement_sources.advertisement_id", "advertisement_sources.provider"],
            name="fk_metric_evidence_ad_source", ondelete="CASCADE",
        ),
        UniqueConstraint("advertisement_id", "source_provider", "metric_name", "scope_key", "currency", name="metric_identity"),
        CheckConstraint("metric_name IN ('spend', 'impressions', 'reach', 'eu_total_reach', 'estimated_audience_size', 'frequency', 'cpm', 'ctr', 'clicks', 'conversations', 'conversation_rate', 'cpc', 'cost_per_conversation')", name="valid_metric_name"),
        CheckConstraint("metric_classification IN ('SOURCE_REPORTED', 'SOURCE_ESTIMATED')", name="source_classification"),
        CheckConstraint("lower_bound IS NULL OR lower_bound >= 0", name="lower_nonnegative"),
        CheckConstraint("upper_bound IS NULL OR upper_bound >= 0", name="upper_nonnegative"),
        CheckConstraint("lower_bound IS NULL OR upper_bound IS NULL OR upper_bound >= lower_bound", name="range_order"),
        CheckConstraint("metric_name <> 'eu_total_reach' OR geographic_scope = 'region:EU'", name="eu_scope_only"),
        CheckConstraint("(metric_name IN ('spend', 'cpm', 'cpc', 'cost_per_conversation') AND length(currency) = 3) OR (metric_name NOT IN ('spend', 'cpm', 'cpc', 'cost_per_conversation') AND currency = '')", name="currency_scope"),
        CheckConstraint("(period_start IS NULL AND period_end IS NULL) OR (period_start IS NOT NULL AND period_end IS NOT NULL AND period_end >= period_start)", name="period_order"),
        CheckConstraint("length(scope_key) = 64 AND length(fingerprint) = 64", name="fingerprint_format"),
        Index("ix_metric_evidence_ad_scope", "advertisement_id", "source_provider", "scope_key"),
        Index("ix_metric_evidence_expiry", "expires_at", postgresql_where=text("expires_at IS NOT NULL")),
        Index("ix_metric_evidence_provider", "source_provider"),
    )

    advertisement_id: Mapped[UUID] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), nullable=False)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(32), nullable=False)
    metric_classification: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    geographic_scope: Mapped[str] = mapped_column(String(48), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="")
    lower_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)


class AdvertisementAnalytics(UUIDPrimaryKey, TimestampMixin, Base):
    """One cached, scoped analytics contract; evidence and benchmarks remain separate."""

    __tablename__ = "advertisement_analytics"
    __table_args__ = (
        ForeignKeyConstraint(["advertisement_id", "source_provider"],
            ["advertisement_sources.advertisement_id", "advertisement_sources.provider"],
            name="fk_ad_analytics_source", ondelete="CASCADE"),
        UniqueConstraint("advertisement_id", "source_provider", "context_key", name="analytics_context"),
        CheckConstraint("length(context_key) = 64 AND length(benchmark_fingerprint) = 64", name="fingerprint_format"),
        Index("ix_ad_analytics_scope", "advertisement_id", "source_provider", "scope_key", "calculated_at"),
        Index("ix_ad_analytics_expiry", "expires_at", postgresql_where=text("is_valid IS TRUE")),
        Index("ix_ad_analytics_benchmark", "benchmark_fingerprint", postgresql_where=text("is_valid IS TRUE")),
    )

    advertisement_id: Mapped[UUID] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), nullable=False)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    context_key: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    geographic_scope: Mapped[str] = mapped_column(String(48), nullable=False)
    benchmark_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_fingerprints: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)


class AdvertisementMetricEstimate(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "advertisement_metric_estimates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["advertisement_id", "source_provider"],
            ["advertisement_sources.advertisement_id", "advertisement_sources.provider"],
            name="fk_metric_estimate_ad_source", ondelete="CASCADE",
        ),
        UniqueConstraint("advertisement_id", "source_provider", "metric_name", "scope_key", "currency", "formula_version", name="estimate_identity"),
        CheckConstraint("metric_name IN ('spend', 'reach')", name="valid_metric_name"),
        CheckConstraint("estimation_status IN ('COMPUTED', 'INSUFFICIENT_DATA')", name="valid_status"),
        CheckConstraint("lower_bound IS NULL OR lower_bound >= 0", name="lower_nonnegative"),
        CheckConstraint("upper_bound IS NULL OR upper_bound >= 0", name="upper_nonnegative"),
        CheckConstraint("lower_bound IS NULL OR upper_bound IS NULL OR upper_bound >= lower_bound", name="range_order"),
        CheckConstraint("(estimation_status = 'COMPUTED' AND lower_bound IS NOT NULL AND upper_bound IS NOT NULL AND evidence_id IS NOT NULL AND evidence_fingerprint IS NOT NULL AND benchmark_valid_until IS NOT NULL AND expires_at IS NOT NULL) OR (estimation_status = 'INSUFFICIENT_DATA' AND lower_bound IS NULL AND upper_bound IS NULL)", name="computed_evidence_required"),
        CheckConstraint("(metric_name = 'spend' AND length(currency) = 3) OR (metric_name = 'reach' AND currency = '') OR estimation_status = 'INSUFFICIENT_DATA'", name="currency_scope"),
        CheckConstraint("period_end >= period_start", name="period_order"),
        Index("ix_metric_estimates_spend", "scope_key", "source_provider", "currency", "lower_bound", "advertisement_id", postgresql_where=text("metric_name = 'spend' AND is_valid IS TRUE AND estimation_status = 'COMPUTED'")),
        Index("ix_metric_estimates_reach", "scope_key", "source_provider", "lower_bound", "advertisement_id", postgresql_where=text("metric_name = 'reach' AND is_valid IS TRUE AND estimation_status = 'COMPUTED'")),
        Index("ix_metric_estimates_evidence", "evidence_id"),
        Index("ix_metric_estimates_expiry", "expires_at", postgresql_where=text("is_valid IS TRUE")),
    )

    advertisement_id: Mapped[UUID] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), nullable=False)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="")
    geographic_scope: Mapped[str] = mapped_column(String(48), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    formula_version: Mapped[str] = mapped_column(String(64), nullable=False)
    estimation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    lower_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    evidence_id: Mapped[UUID | None] = mapped_column(ForeignKey("advertisement_metric_evidence.id", ondelete="CASCADE"))
    evidence_fingerprint: Mapped[str | None] = mapped_column(String(64))
    benchmark_version: Mapped[str | None] = mapped_column(String(64))
    configuration_version: Mapped[str | None] = mapped_column(String(64))
    benchmark_valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    calculated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    invalidated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    invalidation_reason: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)
