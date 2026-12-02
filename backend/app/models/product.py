"""Verified product-attribute evidence used by TASK 12 discovery."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument


class AdvertisementProductEvidence(UUIDPrimaryKey, TimestampMixin, Base):
    """One provider-scoped, explicitly verified product profile for an advertisement."""

    __tablename__ = "advertisement_product_evidence"
    __table_args__ = (
        UniqueConstraint("advertisement_id", "source_provider", name="ad_product_evidence_identity"),
        CheckConstraint("verification_status IN ('verified', 'insufficient_data', 'revoked')", name="valid_product_evidence_status"),
        CheckConstraint("length(product_key) = 64 AND length(evidence_reference) > 0", name="product_evidence_identity_format"),
        Index("ix_product_evidence_product_key", "product_key", "source_provider"),
        Index("ix_product_evidence_expiry", "expires_at", postgresql_where=text("verification_status = 'verified'")),
    )

    advertisement_id: Mapped[UUID] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), nullable=False)
    source_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    product_key: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_reference: Mapped[str] = mapped_column(String(300), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False)
    profile: Mapped[dict] = mapped_column(JSONDocument, nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
