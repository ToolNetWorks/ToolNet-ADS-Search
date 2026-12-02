from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, UTCDateTime, UUIDPrimaryKey
from backend.app.utils.perceptual_bands import compute_dhash64_bands
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement


class Creative(UUIDPrimaryKey, Base):
    __tablename__ = "creatives"
    __table_args__ = (
        ForeignKeyConstraint(
            ["advertisement_id"],
            ["advertisements.id"],
            name="advertisement",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "media_type IN ('image', 'video', 'unknown')", name="valid_media_type"
        ),
        CheckConstraint(
            "media_url_kind IN ('public', 'cdn_signed', 'temporary', 'unknown')",
            name="valid_media_url_kind",
        ),
        CheckConstraint(
            "media_url_kind IN ('public', 'cdn_signed') OR media_url IS NULL",
            name="no_temporary_media_url",
        ),
        CheckConstraint("width IS NULL OR width > 0", name="positive_width"),
        CheckConstraint("height IS NULL OR height > 0", name="positive_height"),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds > 0", name="positive_duration"
        ),
        CheckConstraint(
            "sha256 IS NULL OR (length(sha256) = 64 AND sha256 = lower(sha256))",
            name="sha256_format",
        ),
        CheckConstraint(
            "perceptual_hash IS NULL OR (length(perceptual_hash) = 16 AND perceptual_hash = lower(perceptual_hash))",
            name="perceptual_hash_format",
        ),
        CheckConstraint("last_seen_at >= first_seen_at", name="seen_order"),
        UniqueConstraint(
            "advertisement_id",
            "source_provider",
            "provider_creative_id",
            name="advertisement_provider_creative_id",
        ),
        Index("ix_creatives_advertisement_id", "advertisement_id"),
        Index(
            "ix_creatives_sha256", "sha256", postgresql_where=text("sha256 IS NOT NULL")
        ),
        Index(
            "ix_creatives_phash_algo_media_type",
            "perceptual_hash_algorithm",
            "media_type",
            postgresql_where=text("perceptual_hash IS NOT NULL"),
        ),
        Index(
            "ix_creatives_phash_bands",
            "phash_bands",
            postgresql_using="gin",
            postgresql_where=text("phash_bands IS NOT NULL"),
        ).ddl_if(dialect="postgresql"),
    )

    advertisement_id: Mapped[UUID] = mapped_column(nullable=False)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_creative_id: Mapped[str | None] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown"
    )
    media_url: Mapped[str | None] = mapped_column(String(4096))
    media_url_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown"
    )
    thumbnail_url: Mapped[str | None] = mapped_column(String(4096))
    width: Mapped[int | None]
    height: Mapped[int | None]
    duration_seconds: Mapped[float | None]
    sha256: Mapped[str | None] = mapped_column(String(64))
    perceptual_hash: Mapped[str | None] = mapped_column(String(16))
    perceptual_hash_algorithm: Mapped[str | None] = mapped_column(String(32))
    phash_bands: Mapped[list[int] | None] = mapped_column(
        JSON().with_variant(ARRAY(Integer), "postgresql")
    )
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    advertisement: Mapped[Advertisement] = relationship(
        back_populates="creatives", lazy="raise"
    )

    @validates("media_url")
    def keep_only_explicit_public_media_links(
        self, key: str, value: str | None
    ) -> str | None:
        del key
        if value is None:
            return None
        kind = getattr(self, "media_url_kind", "unknown")
        if kind == "cdn_signed":
            return cdn_media_url_for_storage(value)
        if kind != "public":
            raise ValueError("Temporary or unclassified media URLs cannot be stored.")
        return public_url_for_storage(value)

    @validates("thumbnail_url")
    def sanitize_thumbnail_url(self, key: str, value: str | None) -> str | None:
        del key
        if value is not None and is_approved_cdn_media_url(value):
            return cdn_media_url_for_storage(value)
        return public_url_for_storage(value)


@event.listens_for(Creative, "before_insert")
@event.listens_for(Creative, "before_update")
def _populate_creative_phash_bands(
    mapper: object, connection: object, target: Creative
) -> None:
    del mapper, connection
    target.phash_bands = compute_dhash64_bands(
        target.perceptual_hash, target.perceptual_hash_algorithm
    )
