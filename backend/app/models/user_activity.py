"""Persistent user-owned tables completing TASK 13 & TASK 14 handoffs (TASK 15)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument


class CampaignDraftRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Tenant & owner isolated Campaign Builder drafts replacing offline memory store."""

    __tablename__ = "campaign_drafts"
    __table_args__ = (
        CheckConstraint("version >= 1", name="campaign_draft_version_positive"),
        CheckConstraint("status IN ('draft', 'archived')", name="campaign_draft_valid_status"),
        Index(
            "ix_campaign_drafts_owner_updated",
            "tenant_id",
            "owner_user_id",
            "updated_at",
            "id",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="draft")
    source_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_payload: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)
    source_refs: Mapped[dict[str, Any]] = mapped_column(JSONDocument, nullable=False)
    copied_from_draft_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("campaign_drafts.id", ondelete="SET NULL")
    )


class SearchHistoryRow(UUIDPrimaryKey, Base):
    """Owner-isolated Search History entries (no raw media bytes or secrets stored)."""

    __tablename__ = "search_history"
    __table_args__ = (
        CheckConstraint(
            "search_type IN ('keyword', 'image', 'video', 'url_reels')",
            name="search_history_valid_type",
        ),
        CheckConstraint(
            "status IN ('completed', 'empty', 'failed')",
            name="search_history_valid_status",
        ),
        CheckConstraint("returned_count >= 0", name="search_history_nonneg_count"),
        Index(
            "ix_search_history_owner_searched",
            "tenant_id",
            "owner_user_id",
            "searched_at",
            "id",
        ),
        Index("ix_search_history_retention_expires", "retention_expires_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    search_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    returned_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    searched_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    retention_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    keyword: Mapped[str | None] = mapped_column(String(250))
    image_sha256: Mapped[str | None] = mapped_column(String(64))
    video_sha256: Mapped[str | None] = mapped_column(String(64))
    source_platform: Mapped[str | None] = mapped_column(String(32))
    source_video_id: Mapped[str | None] = mapped_column(String(128))
    normalized_source_url: Mapped[str | None] = mapped_column(String(2048))
    country: Mapped[str | None] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default="keyword")
    publisher_platforms: Mapped[list[str]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    selected_filters: Mapped[dict[str, Any]] = mapped_column(
        JSONDocument, nullable=False, default=dict
    )
    replay_query: Mapped[dict[str, Any] | None] = mapped_column(JSONDocument)
    searchable_text: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class FavoriteCollectionRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Owner-isolated product/category/custom collections for Saved Ads."""

    __tablename__ = "favorite_collections"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "owner_user_id",
            "normalized_name",
            name="favorite_collection_owner_name_unique",
        ),
        CheckConstraint("length(trim(name)) > 0", name="favorite_collection_name_nonempty"),
        CheckConstraint(
            "kind IN ('product', 'category', 'custom')",
            name="favorite_collection_valid_kind",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, server_default="custom")
    description: Mapped[str | None] = mapped_column(String(500))


class FavoriteAdvertisementRow(UUIDPrimaryKey, TimestampMixin, Base):
    """Owner-isolated deduplicated saved advertisement references (zero ad payload copy)."""

    __tablename__ = "favorite_advertisements"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "owner_user_id",
            "platform",
            "library_id",
            name="favorite_owner_platform_library_unique",
        ),
        CheckConstraint("length(trim(platform)) > 0", name="favorite_platform_nonempty"),
        CheckConstraint("length(trim(library_id)) > 0", name="favorite_library_id_nonempty"),
        Index(
            "ix_favorite_ads_owner_created",
            "tenant_id",
            "owner_user_id",
            "created_at",
            "id",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    advertisement_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("advertisements.id", ondelete="SET NULL")
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    library_id: Mapped[str] = mapped_column(String(255), nullable=False)
    note: Mapped[str | None] = mapped_column(String(2000))


class FavoriteCollectionItemRow(Base):
    """Many-to-many join linking Saved Ads to owner's Favorite Collections."""

    __tablename__ = "favorite_collection_items"
    __table_args__ = (
        Index("ix_favorite_collection_items_favorite", "favorite_id"),
    )

    collection_id: Mapped[UUID] = mapped_column(
        ForeignKey("favorite_collections.id", ondelete="CASCADE"), primary_key=True
    )
    favorite_id: Mapped[UUID] = mapped_column(
        ForeignKey("favorite_advertisements.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
