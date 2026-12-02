"""Atomic job lifecycle, lightweight lease, and crash recovery service."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.models import CollectorJob
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.services.collector.schemas import CollectorJobStatus, IngestionCounts

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class JobDescriptor(BaseModel):
    """Serializable snapshot of a persisted collector/sync job."""

    model_config = ConfigDict(frozen=True)

    job_id: UUID
    provider: str
    operation: str
    query_fingerprint: str | None = None
    idempotency_key: str
    status: CollectorJobStatus
    worker_id: str | None = None
    cursor_context: str | None = None
    page_budget: int = Field(ge=0)
    started_at: datetime
    completed_at: datetime | None = None
    heartbeat_at: datetime | None = None
    lease_expires_at: datetime | None = None
    deadline_at: datetime | None = None
    counts: IngestionCounts
    error_code: str | None = None


class InterruptedJobsReport(BaseModel):
    """Summary of stale running jobs transitioned safely to failed."""

    model_config = ConfigDict(frozen=True)

    detected_at: datetime
    stale_before: datetime
    recovered_count: int = Field(ge=0)
    job_ids: list[UUID] = Field(default_factory=list)


def to_job_descriptor(job: CollectorJob) -> JobDescriptor:
    """Convert ORM `CollectorJob` into an immutable Pydantic descriptor."""

    return JobDescriptor(
        job_id=job.id,
        provider=job.provider,
        operation=job.operation,
        query_fingerprint=job.query_fingerprint,
        idempotency_key=job.idempotency_key,
        status=cast(CollectorJobStatus, job.status),
        worker_id=job.worker_id,
        cursor_context=job.cursor_context,
        page_budget=job.page_budget,
        started_at=job.started_at,
        completed_at=job.completed_at,
        heartbeat_at=job.heartbeat_at,
        lease_expires_at=job.lease_expires_at,
        deadline_at=job.deadline_at,
        counts=IngestionCounts(
            records_received=job.records_received,
            records_inserted=job.records_inserted,
            records_updated=job.records_updated,
            records_skipped=job.records_skipped,
        ),
        error_code=job.error_code,
    )


class JobLifecycleService:
    """Manage queued/running job claims, leases, and interrupted job detection."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now

    async def enqueue_job(
        self,
        *,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None = None,
        deadline_at: datetime | None = None,
        cursor_context: str | None = None,
        page_budget: int = 1,
    ) -> tuple[JobDescriptor, bool]:
        """Atomically create a queued job or return the existing job."""

        now = self._clock().astimezone(UTC)
        try:
            async with self._session_factory() as session:
                job, created = await CollectorJobRepository(session).enqueue_or_get(
                    provider=provider,
                    operation=operation,
                    idempotency_key=idempotency_key,
                    query_fingerprint=query_fingerprint,
                    created_at=now,
                    deadline_at=deadline_at,
                    cursor_context=cursor_context,
                    page_budget=page_budget,
                )
        except SQLAlchemyError:
            raise DatabaseError() from None
        return to_job_descriptor(job), created

    async def claim_queued_job(
        self,
        *,
        worker_id: str,
        lease_seconds: float = 180.0,
        job_id: UUID | None = None,
        operations: Sequence[str] | None = None,
    ) -> JobDescriptor | None:
        """Atomically transition one queued job to running with an owner lease."""

        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive.")
        now = self._clock().astimezone(UTC)
        lease_expires_at = now + timedelta(seconds=lease_seconds)
        try:
            async with self._session_factory() as session:
                repo = CollectorJobRepository(session)
                if job_id is not None:
                    job = await repo.claim_queued_by_id(
                        job_id,
                        worker_id=worker_id,
                        started_at=now,
                        lease_expires_at=lease_expires_at,
                    )
                else:
                    job = await repo.claim_next_queued(
                        worker_id=worker_id,
                        started_at=now,
                        lease_expires_at=lease_expires_at,
                        operations=operations,
                    )
        except SQLAlchemyError:
            raise DatabaseError() from None
        return to_job_descriptor(job) if job is not None else None

    async def renew_lease(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        lease_seconds: float = 180.0,
    ) -> bool:
        """Extend the lease at a real phase boundary for an owned running job."""

        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive.")
        now = self._clock().astimezone(UTC)
        lease_expires_at = now + timedelta(seconds=lease_seconds)
        try:
            async with self._session_factory() as session:
                updated = await CollectorJobRepository(session).renew_lease(
                    job_id,
                    worker_id=worker_id,
                    heartbeat_at=now,
                    lease_expires_at=lease_expires_at,
                )
        except SQLAlchemyError:
            raise DatabaseError() from None
        return updated is not None

    async def detect_and_mark_interrupted_jobs(
        self,
        *,
        stale_after_seconds: float = 300.0,
        limit: int = 100,
    ) -> InterruptedJobsReport:
        """Mark stale running jobs as failed without resetting idempotency or retrying."""

        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive.")
        now = self._clock().astimezone(UTC)
        stale_before = now - timedelta(seconds=stale_after_seconds)
        try:
            async with self._session_factory() as session:
                recovered = await CollectorJobRepository(
                    session
                ).mark_interrupted_stale_jobs(
                    now=now,
                    stale_before=stale_before,
                    limit=limit,
                )
        except SQLAlchemyError:
            raise DatabaseError() from None
        return InterruptedJobsReport(
            detected_at=now,
            stale_before=stale_before,
            recovered_count=len(recovered),
            job_ids=[job.id for job in recovered],
        )

    async def get_job(self, job_id: UUID) -> JobDescriptor | None:
        try:
            async with self._session_factory() as session:
                job = await CollectorJobRepository(session).get_by_id(job_id)
        except SQLAlchemyError:
            raise DatabaseError() from None
        return to_job_descriptor(job) if job is not None else None

    async def get_by_idempotency_key(self, key: str) -> JobDescriptor | None:
        try:
            async with self._session_factory() as session:
                job = await CollectorJobRepository(session).get_by_idempotency_key(key)
        except SQLAlchemyError:
            raise DatabaseError() from None
        return to_job_descriptor(job) if job is not None else None
