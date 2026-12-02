"""Creative duplicate group and member persistence models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument, require_sha256

DUPLICATE_ALGORITHM_VERSION = "creative-dup-v1.0"

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement


class CreativeGroup(UUIDPrimaryKey, TimestampMixin, Base):
    """Persisted cluster of advertisements sharing byte-identical, near-duplicate, or similar content."""

    __tablename__ = "creative_groups"
    __table_args__ = (
        UniqueConstraint("group_key", name="group_key"),
        CheckConstraint(
            "media_type IN ('image', 'video', 'mixed', 'unknown')",
            name="valid_media_type",
        ),
        CheckConstraint(
            "classification IN ('EXACT_CREATIVE', 'NEAR_DUPLICATE_CREATIVE', 'SIMILAR_AD_CONTENT')",
            name="valid_classification",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 100)",
            name="valid_confidence_score",
        ),
        CheckConstraint("member_count >= 0", name="member_count_nonnegative"),
        CheckConstraint("active_member_count >= 0", name="active_count_nonnegative"),
        CheckConstraint("stopped_member_count >= 0", name="stopped_count_nonnegative"),
        CheckConstraint(
            "unknown_status_member_count >= 0", name="unknown_count_nonnegative"
        ),
        CheckConstraint(
            "distinct_fanpage_count >= 0", name="fanpage_count_nonnegative"
        ),
        CheckConstraint(
            "exact_creative_member_count >= 0", name="exact_count_nonnegative"
        ),
        CheckConstraint(
            "similar_creative_member_count >= 0", name="similar_count_nonnegative"
        ),
        CheckConstraint("last_observed_at >= first_observed_at", name="observed_order"),
        Index("ix_creative_groups_rep_ad_id", "representative_advertisement_id"),
        Index(
            "ix_creative_groups_rep_sha256",
            "representative_sha256",
            postgresql_where=text("representative_sha256 IS NOT NULL"),
        ),
        Index(
            "ix_creative_groups_rep_phash",
            "representative_perceptual_hash",
            postgresql_where=text("representative_perceptual_hash IS NOT NULL"),
        ),
        Index(
            "ix_creative_groups_classification_updated",
            "classification",
            text("updated_at DESC"),
        ),
        Index("ix_creative_groups_member_count", text("member_count DESC")),
    )

    group_key: Mapped[str] = mapped_column(String(160), nullable=False)
    representative_advertisement_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_creative_groups_rep_ad_id",
            ondelete="SET NULL",
        )
    )
    media_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown"
    )
    classification: Mapped[str] = mapped_column(String(32), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    matching_evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False
    )
    representative_sha256: Mapped[str | None] = mapped_column(String(64))
    representative_perceptual_hash: Mapped[str | None] = mapped_column(String(16))
    representative_perceptual_hash_algorithm: Mapped[str | None] = mapped_column(
        String(32)
    )
    confidence_score: Mapped[float | None] = mapped_column(Float)
    member_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_member_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    stopped_member_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    unknown_status_member_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    distinct_fanpage_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    exact_creative_member_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    similar_creative_member_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    first_observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    members: Mapped[list[CreativeGroupMember]] = relationship(
        back_populates="group", lazy="raise", cascade="all, delete-orphan"
    )
    representative_advertisement: Mapped[Advertisement | None] = relationship(
        foreign_keys=[representative_advertisement_id], lazy="raise"
    )

    @validates("representative_sha256")
    def validate_rep_sha256(self, key: str, value: str | None) -> str | None:
        del key
        return require_sha256(value)


class CreativeGroupMember(UUIDPrimaryKey, TimestampMixin, Base):
    """Per-advertisement membership inside an evaluated creative cluster."""

    __tablename__ = "creative_group_members"
    __table_args__ = (
        UniqueConstraint(
            "advertisement_id",
            "algorithm_version",
            name="advertisement_algorithm_version",
        ),
        UniqueConstraint("group_id", "advertisement_id", name="group_advertisement"),
        CheckConstraint(
            "classification IN ('EXACT_CREATIVE', 'NEAR_DUPLICATE_CREATIVE', 'SIMILAR_AD_CONTENT')",
            name="valid_classification",
        ),
        CheckConstraint(
            "similarity_score IS NULL OR (similarity_score >= 0 AND similarity_score <= 100)",
            name="valid_similarity_score",
        ),
        CheckConstraint(
            "hamming_distance IS NULL OR (hamming_distance >= 0 AND hamming_distance <= 64)",
            name="valid_hamming_distance",
        ),
        Index("ix_creative_group_members_group_id", "group_id"),
        Index("ix_creative_group_members_advertisement_id", "advertisement_id"),
        Index(
            "ix_creative_group_members_matched_creative_id",
            "matched_creative_id",
            postgresql_where=text("matched_creative_id IS NOT NULL"),
        ),
        Index("ix_creative_group_members_classification", "classification"),
    )

    group_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "creative_groups.id",
            name="fk_group_members_group_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_group_members_ad_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    classification: Mapped[str] = mapped_column(String(32), nullable=False)
    similarity_score: Mapped[float | None] = mapped_column(Float)
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    matched_creative_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "creatives.id",
            name="fk_group_members_creative_id",
            ondelete="SET NULL",
        )
    )
    hamming_distance: Mapped[int | None] = mapped_column(Integer)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)
    is_representative: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    group: Mapped[CreativeGroup] = relationship(back_populates="members", lazy="raise")
    advertisement: Mapped[Advertisement] = relationship(lazy="raise")
