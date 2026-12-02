"""Point-in-time tracking snapshot persistence models (TASK 09)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import (
    OBSERVATION_METADATA_KEYS,
    JSONDocument,
    require_provider,
    require_sha256,
    safe_source_metadata,
)

ad_snapshot_domains = Table(
    "ad_snapshot_domains",
    Base.metadata,
    Column("snapshot_id", Uuid(as_uuid=True), nullable=False),
    Column("domain_id", Uuid(as_uuid=True), nullable=False),
    Column(
        "domain_verification_status", String(16), nullable=False, default="verified"
    ),
    ForeignKeyConstraint(
        ["snapshot_id"],
        ["ad_tracking_snapshots.id"],
        name="fk_ad_snapshot_domains_snapshot_id",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["domain_id", "domain_verification_status"],
        ["domains.id", "domains.verification_status"],
        name="fk_ad_snapshot_domains_verified_domain",
        ondelete="RESTRICT",
    ),
    UniqueConstraint("snapshot_id", "domain_id", name="snapshot_domain"),
    CheckConstraint(
        "domain_verification_status = 'verified'",
        name="verified_domain_only",
    ),
)

Index(
    "ix_ad_snapshot_domains_domain_snapshot",
    ad_snapshot_domains.c.domain_id,
    ad_snapshot_domains.c.snapshot_id,
)


class AdTrackingSnapshot(UUIDPrimaryKey, TimestampMixin, Base):
    """Immutable point-in-time tracking snapshot per (ad, provider, day, state)."""

    __tablename__ = "ad_tracking_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "advertisement_id",
            "provider",
            "snapshot_date",
            "state_fingerprint",
            name="ad_provider_date_state",
        ),
        CheckConstraint(
            "status IN ('active', 'inactive', 'paused', 'unknown')",
            name="valid_status",
        ),
        CheckConstraint(
            "data_quality IN ('verified', 'partial_metadata')",
            name="valid_data_quality",
        ),
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="date_order",
        ),
        CheckConstraint(
            "last_confirmed_at >= observed_at",
            name="confirmed_after_observed",
        ),
        CheckConstraint(
            "confirmation_count >= 1",
            name="confirmation_count_positive",
        ),
        CheckConstraint(
            "creative_count >= 0",
            name="creative_count_nonnegative",
        ),
        CheckConstraint(
            "impressions_min IS NULL OR impressions_min >= 0",
            name="impressions_min_nonnegative",
        ),
        CheckConstraint(
            "impressions_max IS NULL OR impressions_max >= 0",
            name="impressions_max_nonnegative",
        ),
        CheckConstraint(
            "impressions_min IS NULL OR impressions_max IS NULL OR impressions_max >= impressions_min",
            name="impressions_range_order",
        ),
        CheckConstraint(
            "length(state_fingerprint) = 64 AND state_fingerprint = lower(state_fingerprint)",
            name="state_fp_sha256",
        ),
        Index(
            "ix_ad_tracking_snapshots_ad_observed_at",
            "advertisement_id",
            text("observed_at DESC"),
        ),
        Index(
            "ix_ad_tracking_snapshots_ad_date",
            "advertisement_id",
            "snapshot_date",
        ),
        Index(
            "ix_ad_tracking_snapshots_page_date",
            "platform",
            "page_id",
            "snapshot_date",
            postgresql_where=text("page_id IS NOT NULL"),
        ),
        Index(
            "ix_ad_tracking_snapshots_date_ad",
            "snapshot_date",
            "advertisement_id",
        ),
        Index(
            "ix_ad_tracking_snapshots_provider_observed",
            "provider",
            "observed_at",
        ),
    )

    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_ad_tracking_snapshots_ad_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    library_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    page_id: Mapped[str | None] = mapped_column(String(255))
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    confirmation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    impressions_min: Mapped[int | None] = mapped_column(BigInteger)
    impressions_max: Mapped[int | None] = mapped_column(BigInteger)
    creative_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    creative_signature: Mapped[str | None] = mapped_column(String(64))
    observed_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    data_quality: Mapped[str] = mapped_column(
        String(32), nullable=False, default="verified", server_default=text("'verified'")
    )
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    state_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    @validates("provider")
    def validate_source_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("creative_signature", "state_fingerprint")
    def validate_sha256_fields(self, key: str, value: str | None) -> str | None:
        del key
        return require_sha256(value)

    @validates("evidence")
    def validate_evidence(self, key: str, value: object) -> dict[str, Any] | None:
        del key
        return safe_source_metadata(value, allowed_keys=OBSERVATION_METADATA_KEYS)


class FanpageTrackingSnapshot(UUIDPrimaryKey, TimestampMixin, Base):
    """Point-in-time Fanpage metadata snapshot scoped strictly by provider."""

    __tablename__ = "fanpage_tracking_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "platform",
            "page_id",
            "provider",
            "snapshot_date",
            "metadata_fingerprint",
            name="fanpage_provider_date_meta",
        ),
        CheckConstraint(
            "followers IS NULL OR followers >= 0",
            name="followers_nonnegative",
        ),
        CheckConstraint(
            "likes IS NULL OR likes >= 0",
            name="likes_nonnegative",
        ),
        CheckConstraint(
            "last_confirmed_at >= observed_at",
            name="confirmed_after_observed",
        ),
        CheckConstraint(
            "confirmation_count >= 1",
            name="confirmation_count_positive",
        ),
        CheckConstraint(
            "length(metadata_fingerprint) = 64 AND metadata_fingerprint = lower(metadata_fingerprint)",
            name="meta_fp_sha256",
        ),
        Index(
            "ix_fanpage_tracking_snapshots_page_date",
            "platform",
            "page_id",
            "snapshot_date",
            text("observed_at DESC"),
        ),
        Index("ix_fanpage_tracking_snapshots_fanpage_id", "fanpage_id"),
    )

    fanpage_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "fanpages.id",
            name="fk_fanpage_snapshots_fanpage_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    page_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    confirmation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    page_name: Mapped[str] = mapped_column(String(500), nullable=False)
    followers: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    metadata_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    @validates("provider")
    def validate_source_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("metadata_fingerprint")
    def validate_meta_fp(self, key: str, value: str) -> str:
        del key
        validated = require_sha256(value)
        assert validated is not None
        return validated


class CreativeGroupSnapshotRecord(UUIDPrimaryKey, TimestampMixin, Base):
    """Immutable point-in-time snapshot of a creative cluster (survives splits/merges)."""

    __tablename__ = "creative_group_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "group_key",
            "algorithm_version",
            "snapshot_date",
            "state_fingerprint",
            name="cg_key_algo_date_state",
        ),
        CheckConstraint(
            "classification IN ('EXACT_CREATIVE', 'NEAR_DUPLICATE_CREATIVE', 'SIMILAR_AD_CONTENT')",
            name="valid_classification",
        ),
        CheckConstraint(
            "media_type IN ('image', 'video', 'mixed', 'unknown')",
            name="valid_media_type",
        ),
        CheckConstraint(
            "last_confirmed_at >= observed_at",
            name="confirmed_after_observed",
        ),
        CheckConstraint(
            "confirmation_count >= 1",
            name="confirmation_count_positive",
        ),
        CheckConstraint(
            "length(state_fingerprint) = 64 AND state_fingerprint = lower(state_fingerprint)",
            name="state_fp_sha256",
        ),
        Index(
            "ix_cg_snapshots_group_id_date",
            "observed_group_id",
            "snapshot_date",
            text("observed_at DESC"),
        ),
        Index(
            "ix_cg_snapshots_group_key_date",
            "group_key",
            "snapshot_date",
            text("observed_at DESC"),
        ),
        Index(
            "ix_cg_snapshots_date",
            "snapshot_date",
            text("observed_at DESC"),
        ),
    )

    observed_group_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    group_key: Mapped[str] = mapped_column(String(160), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    classification: Mapped[str] = mapped_column(String(32), nullable=False)
    media_type: Mapped[str] = mapped_column(String(16), nullable=False)
    representative_advertisement_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_cg_snapshots_rep_ad_id",
            ondelete="SET NULL",
        )
    )
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    confirmation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    matching_evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False
    )
    state_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    @validates("state_fingerprint")
    def validate_state_fp(self, key: str, value: str) -> str:
        del key
        validated = require_sha256(value)
        assert validated is not None
        return validated


class CreativeGroupSnapshotMember(UUIDPrimaryKey, Base):
    """Per-advertisement membership inside a point-in-time creative group snapshot."""

    __tablename__ = "creative_group_snapshot_members"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "advertisement_id",
            name="snapshot_advertisement",
        ),
        CheckConstraint(
            "classification IN ('EXACT_CREATIVE', 'NEAR_DUPLICATE_CREATIVE', 'SIMILAR_AD_CONTENT')",
            name="valid_classification",
        ),
        CheckConstraint(
            "ad_status IN ('active', 'inactive', 'paused', 'unknown')",
            name="valid_ad_status",
        ),
        Index(
            "ix_cg_snapshot_members_ad_snapshot",
            "advertisement_id",
            "snapshot_id",
        ),
        Index("ix_cg_snapshot_members_snapshot_id", "snapshot_id"),
        Index(
            "ix_cg_snapshot_members_page_snapshot",
            "platform",
            "page_id",
            "snapshot_id",
            postgresql_where=text("page_id IS NOT NULL"),
        ),
    )

    snapshot_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "creative_group_snapshots.id",
            name="fk_cg_snapshot_members_snapshot_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_cg_snapshot_members_ad_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    classification: Mapped[str] = mapped_column(String(32), nullable=False)
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    ad_status: Mapped[str] = mapped_column(String(16), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    page_id: Mapped[str | None] = mapped_column(String(255))
    is_representative: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
