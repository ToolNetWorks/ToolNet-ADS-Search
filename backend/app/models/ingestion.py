from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.db.base import Base, TimestampMixin, UTCDateTime, UUIDPrimaryKey
from backend.app.models._types import require_provider, require_sha256

if TYPE_CHECKING:
    from backend.app.models.advertisement_source import AdvertisementSource


class CollectorJob(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "collector_jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="idempotency_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint("records_received >= 0", name="records_received_nonnegative"),
        CheckConstraint("records_inserted >= 0", name="records_inserted_nonnegative"),
        CheckConstraint("records_updated >= 0", name="records_updated_nonnegative"),
        CheckConstraint("records_skipped >= 0", name="records_skipped_nonnegative"),
        CheckConstraint(
            "(status IN ('queued', 'running') AND completed_at IS NULL) OR "
            "(status IN ('succeeded', 'partial', 'failed', 'cancelled') AND completed_at IS NOT NULL)",
            name="completion_matches_status",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at",
            name="completion_after_start",
        ),
        CheckConstraint("page_budget >= 0", name="page_budget_nonnegative"),
        CheckConstraint(
            "lease_expires_at IS NULL OR heartbeat_at IS NULL "
            "OR lease_expires_at >= heartbeat_at",
            name="lease_after_heartbeat",
        ),
        Index("ix_collector_jobs_status_started_at", "status", "started_at"),
        Index("ix_collector_jobs_provider", "provider"),
        Index(
            "ix_collector_jobs_running_lease",
            "status",
            "lease_expires_at",
            postgresql_where=text("((status)::text = 'running'::text)"),
        ),
        Index(
            "ix_collector_jobs_completed_at",
            "completed_at",
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
    )

    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    query_fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    started_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    records_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cursor_context: Mapped[str | None] = mapped_column(Text)
    page_budget: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    batches: Mapped[list[IngestionBatch]] = relationship(
        back_populates="job", lazy="raise", cascade="all, delete-orphan"
    )

    @validates("provider")
    def validate_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("query_fingerprint")
    def validate_query_fingerprint(self, key: str, value: str | None) -> str | None:
        del key
        return require_sha256(value)


class IngestionBatch(UUIDPrimaryKey, Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = (
        UniqueConstraint(
            "collector_job_id", "idempotency_key", name="job_idempotency_key"
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'partial', 'failed')",
            name="valid_status",
        ),
        CheckConstraint("records_received >= 0", name="records_received_nonnegative"),
        CheckConstraint("records_inserted >= 0", name="records_inserted_nonnegative"),
        CheckConstraint("records_updated >= 0", name="records_updated_nonnegative"),
        CheckConstraint("records_skipped >= 0", name="records_skipped_nonnegative"),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at",
            name="completion_after_start",
        ),
        Index("ix_ingestion_batches_provider_status", "provider", "status"),
    )

    collector_job_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "collector_jobs.id",
            name="fk_batches_collector_job_id_jobs",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    query_fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    records_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)

    job: Mapped[CollectorJob] = relationship(back_populates="batches", lazy="raise")
    advertisement_sources: Mapped[list[AdvertisementSource]] = relationship(
        back_populates="ingestion_batch", lazy="raise"
    )

    @validates("provider")
    def validate_provider(self, key: str, value: str) -> str:
        del key
        return require_provider(value)

    @validates("query_fingerprint")
    def validate_query_fingerprint(self, key: str, value: str | None) -> str | None:
        del key
        return require_sha256(value)
