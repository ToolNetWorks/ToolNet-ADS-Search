from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import (
    OBSERVATION_METADATA_KEYS,
    JSONDocument,
    require_provider,
    require_sha256,
    safe_source_metadata,
)

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement


class AdvertisementObservation(UUIDPrimaryKey, Base):
    __tablename__ = "advertisement_observations"
    __table_args__ = (
        CheckConstraint(
            "status IS NULL OR status IN ('active', 'inactive', 'paused', 'unknown')",
            name="valid_status",
        ),
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="date_order",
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
            "length(observation_fingerprint) = 64 "
            "AND observation_fingerprint = lower(observation_fingerprint)",
            name="fingerprint_sha256_format",
        ),
        CheckConstraint(
            "confirmation_count >= 1",
            name="confirmation_count_positive",
        ),
        CheckConstraint(
            "creative_count IS NULL OR creative_count >= 0",
            name="creative_count_nonnegative",
        ),
        CheckConstraint(
            "last_confirmed_at IS NULL OR last_confirmed_at >= observed_at",
            name="confirmed_after_observed",
        ),
        UniqueConstraint(
            "advertisement_id",
            "provider",
            "observation_fingerprint",
            name="advertisement_provider_fingerprint",
        ),
        Index("ix_advertisement_observations_advertisement_id", "advertisement_id"),
        Index(
            "ix_advertisement_observations_ad_observed_at",
            "advertisement_id",
            text("observed_at DESC"),
        ),
        Index(
            "ix_advertisement_observations_verified_observed",
            "advertisement_id",
            "observed_at",
            postgresql_where=text("is_verified_observation IS TRUE"),
        ),
        Index(
            "ix_advertisement_observations_provider_observed_at",
            "provider",
            "observed_at",
        ),
        Index("ix_advertisement_observations_observed_at", "observed_at"),
    )

    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_observations_advertisement_id_ads",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    confirmation_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    is_verified_observation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    creative_count: Mapped[int | None] = mapped_column(Integer)
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str | None] = mapped_column(String(16))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    impressions_min: Mapped[int | None] = mapped_column(BigInteger)
    impressions_max: Mapped[int | None] = mapped_column(BigInteger)
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    observation_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    advertisement: Mapped[Advertisement] = relationship(
        back_populates="observations", lazy="raise"
    )

    @validates("provider")
    def validate_source_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("observation_fingerprint")
    def validate_observation_fingerprint(self, key: str, value: str) -> str:
        del key
        validated = require_sha256(value)
        assert validated is not None
        return validated

    @validates("source_metadata")
    def validate_source_metadata(
        self, key: str, value: object
    ) -> dict[str, Any] | None:
        del key
        return safe_source_metadata(value, allowed_keys=OBSERVATION_METADATA_KEYS)
