from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import (
    PERMISSION_METADATA_KEYS,
    JSONDocument,
    require_provider,
    require_sha256,
    safe_source_metadata,
)
from backend.app.utils.url_safety import public_url_for_storage

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement
    from backend.app.models.ingestion import IngestionBatch


class AdvertisementSource(UUIDPrimaryKey, Base):
    __tablename__ = "advertisement_sources"
    __table_args__ = (
        UniqueConstraint("advertisement_id", "provider", name="advertisement_provider"),
        CheckConstraint(
            "retention_policy IN ('unknown', 'allowed', 'temporary', 'until_expiry')",
            name="valid_retention_policy",
        ),
        CheckConstraint(
            "retention_policy != 'until_expiry' OR retention_expires_at IS NOT NULL",
            name="expiry_required",
        ),
        Index("ix_advertisement_sources_provider", "provider"),
        Index("ix_advertisement_sources_ingestion_batch_id", "ingestion_batch_id"),
        Index(
            "ix_advertisement_sources_retention_expires_at",
            "retention_expires_at",
            postgresql_where=text("retention_expires_at IS NOT NULL"),
        ),
    )

    advertisement_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "advertisements.id",
            name="fk_sources_advertisement_id_ads",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    ingestion_batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "ingestion_batches.id",
            name="fk_sources_ingestion_batch_id_batches",
            ondelete="SET NULL",
        )
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_record_id: Mapped[str | None] = mapped_column(String(255))
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    query_fingerprint: Mapped[str | None] = mapped_column(String(64))
    permission_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )
    permission_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    retention_policy: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown"
    )
    retention_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    advertisement: Mapped[Advertisement] = relationship(
        back_populates="sources", lazy="raise"
    )
    ingestion_batch: Mapped[IngestionBatch | None] = relationship(
        back_populates="advertisement_sources", lazy="raise"
    )

    @validates("provider")
    def validate_source_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("query_fingerprint")
    def validate_query_fingerprint(self, key: str, value: str | None) -> str | None:
        del key
        return require_sha256(value)

    @validates("permission_metadata")
    def validate_permission_metadata(
        self, key: str, value: object
    ) -> dict[str, Any] | None:
        del key
        metadata = safe_source_metadata(value, allowed_keys=PERMISSION_METADATA_KEYS)
        if metadata is None or not isinstance(metadata.get("terms_url"), str):
            return metadata
        metadata["terms_url"] = public_url_for_storage(metadata["terms_url"])
        return metadata
