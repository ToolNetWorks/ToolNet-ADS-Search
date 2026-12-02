from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.utils.text_normalization import normalize_optional_search_text
from backend.app.utils.url_safety import public_url_for_storage

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement


class Fanpage(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "fanpages"
    __table_args__ = (
        UniqueConstraint("platform", "page_id", name="platform_page_id"),
        CheckConstraint("length(trim(platform)) > 0", name="platform_nonempty"),
        CheckConstraint("length(trim(page_id)) > 0", name="page_id_nonempty"),
        CheckConstraint("length(trim(page_name)) > 0", name="page_name_nonempty"),
        CheckConstraint(
            "followers IS NULL OR followers >= 0", name="followers_nonnegative"
        ),
        CheckConstraint("likes IS NULL OR likes >= 0", name="likes_nonnegative"),
        CheckConstraint("last_seen_at >= first_seen_at", name="seen_order"),
        Index(
            "ix_fanpages_page_name_fts",
            text(
                "to_tsvector('simple'::regconfig, COALESCE(page_name_normalized, ''::text))"
            ),
            postgresql_using="gin",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_fanpages_page_name_trgm",
            "page_name_normalized",
            postgresql_using="gin",
            postgresql_ops={"page_name_normalized": "gin_trgm_ops"},
            postgresql_where=text("page_name_normalized IS NOT NULL"),
        ).ddl_if(dialect="postgresql"),
    )

    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    page_id: Mapped[str] = mapped_column(String(255), nullable=False)
    page_name: Mapped[str] = mapped_column(String(500), nullable=False)
    page_name_normalized: Mapped[str | None] = mapped_column(Text)
    page_url: Mapped[str | None] = mapped_column(String(2048))
    avatar_url: Mapped[str | None] = mapped_column(String(2048))
    followers: Mapped[int | None]
    likes: Mapped[int | None]
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    advertisements: Mapped[list[Advertisement]] = relationship(
        back_populates="fanpage", lazy="raise"
    )

    @validates("page_url", "avatar_url")
    def sanitize_public_links(self, key: str, value: str | None) -> str | None:
        del key
        return public_url_for_storage(value)

    @validates("platform")
    def normalize_platform(self, key: str, value: str) -> str:
        del key
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Platform must be a nonempty identifier.")
        return value.strip().casefold()

    @validates("page_name")
    def sync_normalized_page_name(self, key: str, value: str) -> str:
        del key
        self.page_name_normalized = normalize_optional_search_text(value)
        return value

    @validates("page_id")
    def validate_page_id(self, key: str, value: str) -> str:
        del key
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Page ID must be a nonempty identifier.")
        if value != value.strip():
            raise ValueError("Page ID may not include leading or trailing whitespace.")
        return value


@event.listens_for(Fanpage, "before_insert")
@event.listens_for(Fanpage, "before_update")
def _populate_fanpage_normalized_fields(
    mapper: object, connection: object, target: Fanpage
) -> None:
    del mapper, connection
    target.page_name_normalized = normalize_optional_search_text(target.page_name)
