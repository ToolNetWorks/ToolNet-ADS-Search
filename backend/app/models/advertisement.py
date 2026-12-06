from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import NUMERIC, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import JSONDocument
from backend.app.models.domain import advertisement_domains
from backend.app.utils.text_normalization import normalize_optional_search_text
from backend.app.utils.url_safety import public_url_for_storage

if TYPE_CHECKING:
    from backend.app.models.advertisement_source import AdvertisementSource
    from backend.app.models.creative import Creative
    from backend.app.models.domain import Domain
    from backend.app.models.fanpage import Fanpage
    from backend.app.models.observation import AdvertisementObservation


class Advertisement(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "advertisements"
    __table_args__ = (
        UniqueConstraint("platform", "library_id", name="platform_library_id"),
        ForeignKeyConstraint(
            ["platform", "page_id"],
            ["fanpages.platform", "fanpages.page_id"],
            name="fanpage",
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(trim(platform)) > 0", name="platform_nonempty"),
        CheckConstraint("length(trim(library_id)) > 0", name="library_id_nonempty"),
        CheckConstraint(
            "page_id IS NULL OR length(trim(page_id)) > 0", name="page_id_nonempty"
        ),
        CheckConstraint(
            "status IN ('active', 'inactive', 'paused', 'unknown')",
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
            "budget IS NULL OR budget >= 0",
            name="budget_nonnegative",
        ),
        CheckConstraint(
            "daily_budget IS NULL OR daily_budget >= 0",
            name="daily_budget_nonnegative",
        ),
        CheckConstraint(
            "lifetime_budget IS NULL OR lifetime_budget >= 0",
            name="lifetime_budget_nonnegative",
        ),
        CheckConstraint(
            "current_week_spend IS NULL OR current_week_spend >= 0",
            name="current_week_spend_nonnegative",
        ),
        CheckConstraint(
            "video_views IS NULL OR video_views >= 0",
            name="video_views_nonnegative",
        ),
        CheckConstraint(
            "reaction_count IS NULL OR reaction_count >= 0",
            name="reaction_count_nonnegative",
        ),
        CheckConstraint(
            "clicks IS NULL OR clicks >= 0",
            name="clicks_nonnegative",
        ),
        CheckConstraint(
            "cpm IS NULL OR cpm >= 0",
            name="cpm_nonnegative",
        ),
        CheckConstraint(
            "cpc IS NULL OR cpc >= 0",
            name="cpc_nonnegative",
        ),
        CheckConstraint(
            "ctr IS NULL OR (ctr >= 0 AND ctr <= 1)",
            name="ctr_range",
        ),
        CheckConstraint(
            "frequency IS NULL OR frequency >= 0",
            name="frequency_nonnegative",
        ),
        CheckConstraint(
            "paid_impressions IS NULL OR paid_impressions >= 0",
            name="paid_impressions_nonnegative",
        ),
        CheckConstraint(
            "global_reach IS NULL OR global_reach >= 0",
            name="global_reach_nonnegative",
        ),
        CheckConstraint(
            "vn_reach IS NULL OR vn_reach >= 0",
            name="vn_reach_nonnegative",
        ),
        CheckConstraint(
            "budget_currency IS NULL OR (length(budget_currency) = 3 AND budget_currency = upper(budget_currency))",
            name="budget_currency_format",
        ),
        CheckConstraint(
            "ad_delivery_start_time IS NULL OR ad_delivery_stop_time IS NULL OR ad_delivery_stop_time >= ad_delivery_start_time",
            name="ad_delivery_time_order",
        ),
        CheckConstraint(
            "country_code IS NULL OR (length(country_code) = 2 AND country_code = upper(country_code))",
            name="country_code_format",
        ),
        CheckConstraint("last_seen_at >= first_seen_at", name="seen_order"),
        CheckConstraint(
            "jsonb_typeof(publisher_platforms) = 'array'",
            name="publisher_platforms_array",
        ).ddl_if(dialect="postgresql"),
        Index("ix_advertisements_platform_page_id", "platform", "page_id"),
        Index(
            "ix_advertisements_status_last_seen_at",
            "status",
            text("last_seen_at DESC"),
        ),
        Index(
            "ix_advertisements_start_date",
            "start_date",
            postgresql_where=text("start_date IS NOT NULL"),
        ),
        Index("ix_advertisements_last_seen_at", text("last_seen_at DESC")),
        Index("ix_advertisements_first_seen_at", text("first_seen_at DESC")),
        Index("ix_advertisements_library_id", "library_id"),
        Index(
            "ix_advertisements_page_id",
            "page_id",
            postgresql_where=text("page_id IS NOT NULL"),
        ),
        Index(
            "ix_advertisements_publisher_platforms",
            "publisher_platforms",
            postgresql_using="gin",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_advertisements_search_text_fts",
            text(
                "to_tsvector('simple'::regconfig, "
                "(((COALESCE(title, ''::character varying)::text || ' '::text) "
                "|| COALESCE(body, ''::text)) || ' '::text) "
                "|| COALESCE(description, ''::text))"
            ),
            postgresql_using="gin",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_advertisements_search_vector",
            "search_vector",
            postgresql_using="gin",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_advertisements_title_norm_trgm",
            "title_normalized",
            postgresql_using="gin",
            postgresql_ops={"title_normalized": "gin_trgm_ops"},
            postgresql_where=text("title_normalized IS NOT NULL"),
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "duplicate_evidence_status IS NULL OR duplicate_evidence_status IN "
            "('clustered', 'evaluated_unique', 'insufficient_evidence')",
            name="valid_duplicate_evidence_status",
        ),
        Index(
            "ix_advertisements_duplicate_status",
            "duplicate_evidence_status",
            postgresql_where=text("duplicate_evidence_status IS NOT NULL"),
        ),
    )

    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="meta")
    library_id: Mapped[str] = mapped_column(String(255), nullable=False)
    page_id: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(1000))
    body: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    title_normalized: Mapped[str | None] = mapped_column(Text)
    body_normalized: Mapped[str | None] = mapped_column(Text)
    description_normalized: Mapped[str | None] = mapped_column(Text)
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "(setweight(to_tsvector('simple'::regconfig, COALESCE(title_normalized, ''::text)), 'A'::\"char\") "
            "|| setweight(to_tsvector('simple'::regconfig, COALESCE(body_normalized, ''::text)), 'B'::\"char\")) "
            "|| setweight(to_tsvector('simple'::regconfig, COALESCE(description_normalized, ''::text)), 'C'::\"char\")",
            persisted=True,
        ),
    )
    cta: Mapped[str | None] = mapped_column(String(255))
    landing_url: Mapped[str | None] = mapped_column(String(2048))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    publisher_platforms: Mapped[list[str]] = mapped_column(
        JSONDocument, nullable=False, default=list
    )
    country_code: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str | None] = mapped_column(String(35))
    category: Mapped[str | None] = mapped_column(String(255))
    impressions_min: Mapped[int | None] = mapped_column(BigInteger)
    impressions_max: Mapped[int | None] = mapped_column(BigInteger)
    budget: Mapped[int | None] = mapped_column(BigInteger)
    daily_budget: Mapped[int | None] = mapped_column(BigInteger)
    lifetime_budget: Mapped[int | None] = mapped_column(BigInteger)
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    current_week_spend: Mapped[int | None] = mapped_column(BigInteger)
    spend_scope: Mapped[str | None] = mapped_column(String(32))
    measurement_period: Mapped[str | None] = mapped_column(String(64))
    video_views: Mapped[int | None] = mapped_column(BigInteger)
    reaction_count: Mapped[int | None] = mapped_column(BigInteger)
    clicks: Mapped[int | None] = mapped_column(BigInteger)
    cpm: Mapped[float | None] = mapped_column(NUMERIC(10, 4))
    cpc: Mapped[float | None] = mapped_column(NUMERIC(10, 4))
    ctr: Mapped[float | None] = mapped_column(NUMERIC(10, 4))
    frequency: Mapped[float | None] = mapped_column(NUMERIC(10, 4))
    ad_delivery_start_time: Mapped[datetime | None] = mapped_column(UTCDateTime())
    ad_delivery_stop_time: Mapped[datetime | None] = mapped_column(UTCDateTime())
    paid_impressions: Mapped[int | None] = mapped_column(BigInteger)
    global_reach: Mapped[int | None] = mapped_column(BigInteger)
    vn_reach: Mapped[int | None] = mapped_column(BigInteger)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    duplicate_evidence_status: Mapped[str | None] = mapped_column(String(32))
    duplicate_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    @validates("platform")
    def normalize_platform(self, key: str, value: str) -> str:
        del key
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Platform must be a nonempty identifier.")
        return value.strip().casefold()

    @validates("library_id")
    def validate_library_id(self, key: str, value: str) -> str:
        del key
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Library ID must be a nonempty identifier.")
        if value != value.strip():
            raise ValueError(
                "Library ID may not include leading or trailing whitespace."
            )
        return value

    @validates("publisher_platforms")
    def validate_publisher_platforms(self, key: str, value: object) -> list[str]:
        del key
        if not isinstance(value, list) or any(
            not isinstance(platform, str) or not platform.strip() for platform in value
        ):
            raise ValueError("Publisher platforms must be a list of nonempty strings.")
        return sorted({platform.strip().casefold() for platform in value})

    @validates("country_code")
    def normalize_country_code(self, key: str, value: str | None) -> str | None:
        del key
        return value.upper() if value is not None else None

    fanpage: Mapped[Fanpage | None] = relationship(
        back_populates="advertisements",
        lazy="raise",
    )
    creatives: Mapped[list[Creative]] = relationship(
        back_populates="advertisement", lazy="raise", cascade="all, delete-orphan"
    )
    observations: Mapped[list[AdvertisementObservation]] = relationship(
        back_populates="advertisement", lazy="raise", cascade="all, delete-orphan"
    )
    sources: Mapped[list[AdvertisementSource]] = relationship(
        back_populates="advertisement", lazy="raise", cascade="all, delete-orphan"
    )
    domains: Mapped[list[Domain]] = relationship(
        secondary=advertisement_domains,
        back_populates="advertisements",
        lazy="raise",
    )

    @validates("title", "body", "description")
    def sync_normalized_text_field(
        self, key: str, value: str | None
    ) -> str | None:
        setattr(self, f"{key}_normalized", normalize_optional_search_text(value))
        return value

    @validates("landing_url")
    def sanitize_landing_url(self, key: str, value: str | None) -> str | None:
        del key
        return public_url_for_storage(value)


@event.listens_for(Advertisement, "before_insert")
@event.listens_for(Advertisement, "before_update")
def _populate_advertisement_normalized_fields(
    mapper: object, connection: object, target: Advertisement
) -> None:
    del mapper, connection
    target.title_normalized = normalize_optional_search_text(target.title)
    target.body_normalized = normalize_optional_search_text(target.body)
    target.description_normalized = normalize_optional_search_text(target.description)
