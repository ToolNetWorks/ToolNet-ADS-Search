"""Persisted explainable Burst Index & Scaling Score records (TASK 10)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument

SCORING_ALGORITHM_VERSION = "scoring-v1.0"
SCORING_CONFIG_VERSION = "heuristic-v1.0"


class AdvertisementScore(UUIDPrimaryKey, TimestampMixin, Base):
    """Cached deterministic Burst Index & Scaling Score per `(ad, algorithm, config)`."""

    __tablename__ = "advertisement_scores"
    __table_args__ = (
        UniqueConstraint(
            "advertisement_id",
            "algorithm_version",
            "config_version",
            name="ad_algo_config",
        ),
        CheckConstraint(
            "scoring_status IN ('COMPUTED', 'INSUFFICIENT_DATA', 'STALE_DATA', "
            "'INCOMPATIBLE_SCOPE', 'INVALID_BASELINE')",
            name="valid_scoring_status",
        ),
        CheckConstraint(
            "burst_index IS NULL OR (burst_index >= 0 AND burst_index <= 100)",
            name="valid_burst_range",
        ),
        CheckConstraint(
            "scaling_score IS NULL OR (scaling_score >= 0 AND scaling_score <= 100)",
            name="valid_scaling_range",
        ),
        CheckConstraint(
            "(scoring_status = 'COMPUTED' AND burst_index IS NOT NULL AND scaling_score IS NOT NULL) "
            "OR (scoring_status <> 'COMPUTED' AND burst_index IS NULL AND scaling_score IS NULL)",
            name="computed_requires_scores",
        ),
        CheckConstraint("window_end >= window_start", name="window_order"),
        CheckConstraint(
            "context_scope_kind IN ('fanpage', 'verified_domain', 'advertisement')",
            name="valid_context_kind",
        ),
        Index("ix_advertisement_scores_ad_id", "advertisement_id"),
        Index(
            "ix_advertisement_scores_burst_index",
            "algorithm_version",
            "config_version",
            text("burst_index DESC"),
            "advertisement_id",
            postgresql_where=text("burst_index IS NOT NULL AND is_valid IS TRUE"),
        ),
        Index(
            "ix_advertisement_scores_scaling_score",
            "algorithm_version",
            "config_version",
            text("scaling_score DESC"),
            "advertisement_id",
            postgresql_where=text("scaling_score IS NOT NULL AND is_valid IS TRUE"),
        ),
        Index(
            "ix_advertisement_scores_ready_to_scale",
            "algorithm_version",
            "config_version",
            text("scaling_score DESC"),
            "advertisement_id",
            postgresql_where=text(
                "ready_to_scale_eligible IS TRUE AND is_valid IS TRUE"
            ),
        ),
        Index(
            "ix_advertisement_scores_weekly_breakout",
            "algorithm_version",
            "config_version",
            text("burst_index DESC"),
            "advertisement_id",
            postgresql_where=text(
                "weekly_breakout_eligible IS TRUE AND is_valid IS TRUE"
            ),
        ),
        Index(
            "ix_advertisement_scores_status_calc",
            "scoring_status",
            text("calculated_at DESC"),
        ),
        Index(
            "ix_advertisement_scores_expires_at",
            "score_expires_at",
            postgresql_where=text("score_expires_at IS NOT NULL AND is_valid IS TRUE"),
        ),
        Index(
            "ix_advertisement_scores_providers_gin",
            "evaluated_providers",
            postgresql_using="gin",
        ).ddl_if(dialect="postgresql"),
    )

    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_ad_scores_ad_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    library_id: Mapped[str] = mapped_column(String(255), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default=SCORING_ALGORITHM_VERSION
    )
    config_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default=SCORING_CONFIG_VERSION
    )
    scoring_status: Mapped[str] = mapped_column(String(32), nullable=False)
    burst_index: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    scaling_score: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    ready_to_scale_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    weekly_breakout_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_valid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    invalidation_reason: Mapped[str | None] = mapped_column(String(128))
    invalidated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    evaluated_providers: Mapped[list[str]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    score_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    calculated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    report_cutoff: Mapped[date] = mapped_column(Date, nullable=False)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)
    latest_confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    context_scope_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    context_scope_key: Mapped[str] = mapped_column(String(320), nullable=False)
    eligibility_reasons: Mapped[list[str]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    score_components: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    data_coverage: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False, default=dict
    )
    snapshot_references: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False, default=dict
    )
    evidence_references: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    data_limitations: Mapped[list[str]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
