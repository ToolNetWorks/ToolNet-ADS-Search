"""Tenant, user account, session, and rate-limit models (TASK 15)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey


class Tenant(UUIDPrimaryKey, TimestampMixin, Base):
    """Customer workspace isolation boundary."""

    __tablename__ = "tenants"
    __table_args__ = (
        UniqueConstraint("slug", name="tenant_slug_unique"),
        CheckConstraint("length(trim(name)) > 0", name="tenant_name_nonempty"),
        CheckConstraint("length(trim(slug)) > 0", name="tenant_slug_nonempty"),
        CheckConstraint("status IN ('active', 'suspended')", name="valid_tenant_status"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="active")


class User(UUIDPrimaryKey, TimestampMixin, Base):
    """Authenticated customer or admin user account."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="user_email_unique"),
        CheckConstraint("length(trim(email)) >= 3", name="user_email_nonempty"),
        CheckConstraint("length(trim(full_name)) > 0", name="user_full_name_nonempty"),
        CheckConstraint("role IN ('customer', 'admin')", name="valid_user_role"),
        CheckConstraint("status IN ('active', 'suspended', 'deleted')", name="valid_user_status"),
        Index("ix_users_tenant_role", "tenant_id", "role", "status"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False, server_default="customer")
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class UserSession(UUIDPrimaryKey, TimestampMixin, Base):
    """Tracked login session and revocable SHA-256 hashed refresh token."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        UniqueConstraint("refresh_token_hash", name="session_refresh_hash_unique"),
        CheckConstraint("length(refresh_token_hash) = 64", name="session_refresh_hash_len"),
        Index("ix_user_sessions_user_active", "user_id", "revoked_at", "expires_at"),
        Index("ix_user_sessions_tenant_expires", "tenant_id", "expires_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revocation_reason: Mapped[str | None] = mapped_column(String(128))
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class ApiRateLimitBucket(UUIDPrimaryKey, Base):
    """Bounded per-window atomic request counter supporting PostgreSQL rate limits."""

    __tablename__ = "api_rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint(
            "scope_key",
            "window_seconds",
            "window_start",
            name="rate_limit_bucket_identity",
        ),
        CheckConstraint("window_seconds >= 1", name="rate_limit_window_positive"),
        CheckConstraint("request_count >= 0", name="rate_limit_count_nonneg"),
        Index(
            "ix_rate_limit_buckets_expires_at",
            "expires_at",
            postgresql_where=text("request_count > 0"),
        ),
    )

    scope_key: Mapped[str] = mapped_column(String(255), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
