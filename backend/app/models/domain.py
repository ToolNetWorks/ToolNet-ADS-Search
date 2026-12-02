from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey

if TYPE_CHECKING:
    from backend.app.models.advertisement import Advertisement

DOMAIN_EXCLUSIONS = frozenset(
    {
        "facebook.com",
        "fb.com",
        "fb.me",
        "instagram.com",
        "messenger.com",
        "threads.net",
        "l.facebook.com",
        "lm.facebook.com",
        "l.instagram.com",
        "bit.ly",
        "bitly.com",
        "t.co",
        "tinyurl.com",
        "linktr.ee",
        "lnkd.in",
    }
)


advertisement_domains = Table(
    "advertisement_domains",
    Base.metadata,
    Column("advertisement_id", Uuid(as_uuid=True), nullable=False),
    Column(
        "domain_id",
        Uuid(as_uuid=True),
        nullable=False,
    ),
    Column(
        "domain_verification_status", String(16), nullable=False, default="verified"
    ),
    ForeignKeyConstraint(
        ["advertisement_id"], ["advertisements.id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["domain_id", "domain_verification_status"],
        ["domains.id", "domains.verification_status"],
        ondelete="RESTRICT",
    ),
    UniqueConstraint("advertisement_id", "domain_id", name="advertisement_domain"),
    CheckConstraint(
        "domain_verification_status = 'verified'", name="verified_product_domain_only"
    ),
)

Index("ix_advertisement_domains_domain_id", advertisement_domains.c.domain_id)


class Domain(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "domains"
    __table_args__ = (
        UniqueConstraint("hostname", name="hostname"),
        UniqueConstraint("id", "verification_status", name="id_verification_status"),
        CheckConstraint("hostname = lower(hostname)", name="hostname_lowercase"),
        CheckConstraint(
            "hostname = registrable_domain OR hostname LIKE '%.' || registrable_domain",
            name="hostname_within_registrable_domain",
        ),
        CheckConstraint(
            "length(hostname) > 0 AND length(registrable_domain) > 0",
            name="hostnames_nonempty",
        ),
        CheckConstraint(
            "registrable_domain = lower(registrable_domain)",
            name="registrable_lowercase",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified')",
            name="valid_verification_status",
        ),
        CheckConstraint(
            "verification_status != 'verified' OR "
            "(verification_provider IS NOT NULL AND verification_reference IS NOT NULL)",
            name="verification_evidence_required",
        ),
        CheckConstraint("first_seen_at <= last_seen_at", name="seen_order"),
        Index(
            "ix_domains_verified_registrable_domain",
            "registrable_domain",
            "verification_status",
        ),
        Index(
            "ix_domains_verified_registrable_trgm",
            "registrable_domain",
            postgresql_using="gin",
            postgresql_ops={"registrable_domain": "gin_trgm_ops"},
            postgresql_where=text("((verification_status)::text = 'verified'::text)"),
        ).ddl_if(dialect="postgresql"),
    )

    hostname: Mapped[str] = mapped_column(String(253), nullable=False)
    registrable_domain: Mapped[str] = mapped_column(String(253), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unverified"
    )
    verification_provider: Mapped[str | None] = mapped_column(String(64))
    verification_reference: Mapped[str | None] = mapped_column(String(255))
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    advertisements: Mapped[list[Advertisement]] = relationship(
        secondary=advertisement_domains,
        back_populates="domains",
        lazy="raise",
    )

    @validates("hostname", "registrable_domain")
    def normalize_product_domain(self, key: str, value: str) -> str:
        del key
        if not value or value != value.strip() or "://" in value or "/" in value:
            raise ValueError("Supply a verified hostname, not a URL or redirect.")

        try:
            hostname = value.rstrip(".").encode("idna").decode("ascii").casefold()
        except UnicodeError:
            raise ValueError("Hostname is invalid.") from None

        if (
            not hostname
            or len(hostname) > 253
            or "." not in hostname
            or hostname in DOMAIN_EXCLUSIONS
            or any(hostname.endswith(f".{blocked}") for blocked in DOMAIN_EXCLUSIONS)
        ):
            raise ValueError("Platform and tracking domains are not product domains.")

        return hostname
