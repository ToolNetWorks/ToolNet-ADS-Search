from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import CollectorJob, IngestionBatch
from backend.app.models._types import require_provider, require_sha256
from backend.app.repositories.base import BaseRepository

_TERMINAL_JOB_STATUSES: tuple[str, ...] = ("succeeded", "partial", "failed", "cancelled")


class CollectorJobRepository(BaseRepository[CollectorJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, CollectorJob)

    async def get_by_idempotency_key(self, key: str) -> CollectorJob | None:
        return await self.session.scalar(
            select(CollectorJob).where(CollectorJob.idempotency_key == key)
        )

    async def enqueue_or_get(
        self,
        *,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None,
        created_at: datetime,
        deadline_at: datetime | None = None,
        cursor_context: str | None = None,
        page_budget: int = 1,
    ) -> tuple[CollectorJob, bool]:
        """Atomically insert a queued collector job or return the existing row."""

        if page_budget < 0:
            raise ValueError("page_budget must be nonnegative.")
        validated_provider = require_provider(provider)
        validated_fingerprint = require_sha256(query_fingerprint)
        statement = (
            pg_insert(CollectorJob)
            .values(
                id=uuid4(),
                provider=validated_provider,
                operation=operation,
                query_fingerprint=validated_fingerprint,
                status="queued",
                started_at=created_at,
                completed_at=None,
                records_received=0,
                records_inserted=0,
                records_updated=0,
                records_skipped=0,
                error_code=None,
                idempotency_key=idempotency_key,
                worker_id=None,
                heartbeat_at=None,
                lease_expires_at=None,
                deadline_at=deadline_at,
                cursor_context=cursor_context,
                page_budget=page_budget,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(CollectorJob)
        )
        enqueued = await self.session.scalar(statement)
        if enqueued is not None:
            await self.session.flush()
            return enqueued, True

        existing = await self.get_by_idempotency_key(idempotency_key)
        if existing is None:
            raise RuntimeError("Collector job conflict occurred without existing row.")
        return existing, False

    async def claim_or_get(
        self,
        *,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None,
        started_at: datetime,
        worker_id: str | None = None,
        lease_expires_at: datetime | None = None,
        deadline_at: datetime | None = None,
        cursor_context: str | None = None,
        page_budget: int = 1,
    ) -> tuple[CollectorJob, bool]:
        """Atomically claim a collector job key or return the existing row."""

        if page_budget < 0:
            raise ValueError("page_budget must be nonnegative.")
        validated_provider = require_provider(provider)
        validated_fingerprint = require_sha256(query_fingerprint)
        heartbeat_at = started_at if lease_expires_at is not None else None
        statement = (
            pg_insert(CollectorJob)
            .values(
                id=uuid4(),
                provider=validated_provider,
                operation=operation,
                query_fingerprint=validated_fingerprint,
                status="running",
                started_at=started_at,
                completed_at=None,
                records_received=0,
                records_inserted=0,
                records_updated=0,
                records_skipped=0,
                error_code=None,
                idempotency_key=idempotency_key,
                worker_id=worker_id,
                heartbeat_at=heartbeat_at,
                lease_expires_at=lease_expires_at,
                deadline_at=deadline_at,
                cursor_context=cursor_context,
                page_budget=page_budget,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(CollectorJob)
        )
        claimed = await self.session.scalar(statement)
        if claimed is not None:
            await self.session.flush()
            return claimed, True

        existing = await self.get_by_idempotency_key(idempotency_key)
        if existing is None:
            raise RuntimeError("Collector job conflict occurred without existing row.")
        return existing, False

    async def claim_queued_by_id(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        started_at: datetime,
        lease_expires_at: datetime,
    ) -> CollectorJob | None:
        """Atomically transition one queued job to running with an owner lease."""

        statement = (
            update(CollectorJob)
            .where(
                CollectorJob.id == job_id,
                CollectorJob.status == "queued",
            )
            .values(
                status="running",
                worker_id=worker_id,
                started_at=started_at,
                heartbeat_at=started_at,
                lease_expires_at=lease_expires_at,
                updated_at=func.now(),
            )
            .returning(CollectorJob)
        )
        job = await self.session.scalar(statement)
        await self.session.flush()
        return job

    async def claim_next_queued(
        self,
        *,
        worker_id: str,
        started_at: datetime,
        lease_expires_at: datetime,
        operations: Sequence[str] | None = None,
    ) -> CollectorJob | None:
        """Atomically claim the oldest queued job using FOR UPDATE SKIP LOCKED."""

        candidate_stmt = select(CollectorJob.id).where(CollectorJob.status == "queued")
        if operations:
            candidate_stmt = candidate_stmt.where(
                CollectorJob.operation.in_(list(operations))
            )
        candidate_subquery = (
            candidate_stmt.order_by(CollectorJob.started_at.asc(), CollectorJob.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        statement = (
            update(CollectorJob)
            .where(
                CollectorJob.id == candidate_subquery,
                CollectorJob.status == "queued",
            )
            .values(
                status="running",
                worker_id=worker_id,
                started_at=started_at,
                heartbeat_at=started_at,
                lease_expires_at=lease_expires_at,
                updated_at=func.now(),
            )
            .returning(CollectorJob)
        )
        job = await self.session.scalar(statement)
        await self.session.flush()
        return job

    async def consume_claimed_job(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        expected_heartbeat_at: datetime,
        started_at: datetime,
        lease_expires_at: datetime,
        deadline_at: datetime | None = None,
    ) -> CollectorJob | None:
        """Atomically consume a pre-claimed running job once for actual execution."""

        next_heartbeat = (
            started_at
            if started_at > expected_heartbeat_at
            else expected_heartbeat_at + timedelta(microseconds=1)
        )
        effective_lease = max(lease_expires_at, next_heartbeat)
        statement = (
            update(CollectorJob)
            .where(
                CollectorJob.id == job_id,
                CollectorJob.status == "running",
                CollectorJob.worker_id == worker_id,
                CollectorJob.heartbeat_at == expected_heartbeat_at,
                CollectorJob.lease_expires_at.is_not(None),
                CollectorJob.lease_expires_at >= started_at,
                ~exists().where(IngestionBatch.collector_job_id == CollectorJob.id),
            )
            .values(
                heartbeat_at=next_heartbeat,
                lease_expires_at=effective_lease,
                deadline_at=func.coalesce(CollectorJob.deadline_at, deadline_at),
                updated_at=func.now(),
            )
            .returning(CollectorJob)
        )
        job = await self.session.scalar(statement)
        await self.session.flush()
        return job

    async def renew_lease(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        heartbeat_at: datetime,
        lease_expires_at: datetime,
    ) -> CollectorJob | None:
        """Renew the lightweight lease at phase boundaries while owned and running."""

        statement = (
            update(CollectorJob)
            .where(
                CollectorJob.id == job_id,
                CollectorJob.status == "running",
                CollectorJob.worker_id == worker_id,
            )
            .values(
                heartbeat_at=heartbeat_at,
                lease_expires_at=lease_expires_at,
                updated_at=func.now(),
            )
            .returning(CollectorJob)
        )
        job = await self.session.scalar(statement)
        await self.session.flush()
        return job

    async def mark_interrupted_stale_jobs(
        self,
        *,
        now: datetime,
        stale_before: datetime,
        limit: int = 100,
    ) -> list[CollectorJob]:
        """Transition expired-lease or past-deadline running jobs to failed."""

        if limit < 1:
            raise ValueError("limit must be positive.")
        stale_condition = or_(
            and_(
                CollectorJob.lease_expires_at.is_not(None),
                CollectorJob.lease_expires_at <= now,
            ),
            and_(
                CollectorJob.lease_expires_at.is_(None),
                CollectorJob.updated_at <= stale_before,
            ),
            and_(
                CollectorJob.deadline_at.is_not(None),
                CollectorJob.deadline_at <= now,
            ),
        )
        candidate_ids = list(
            (
                await self.session.scalars(
                    select(CollectorJob.id)
                    .where(CollectorJob.status == "running", stale_condition)
                    .order_by(CollectorJob.started_at.asc(), CollectorJob.id.asc())
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        if not candidate_ids:
            return []

        jobs = list(
            (
                await self.session.scalars(
                    update(CollectorJob)
                    .where(
                        CollectorJob.id.in_(candidate_ids),
                        CollectorJob.status == "running",
                    )
                    .values(
                        status="failed",
                        completed_at=func.greatest(now, CollectorJob.started_at),
                        error_code="JOB_INTERRUPTED_STALE_LEASE",
                        lease_expires_at=None,
                        updated_at=func.now(),
                    )
                    .returning(CollectorJob)
                )
            ).all()
        )
        await self.session.execute(
            update(IngestionBatch)
            .where(
                IngestionBatch.collector_job_id.in_(candidate_ids),
                IngestionBatch.status == "running",
            )
            .values(
                status="failed",
                completed_at=func.greatest(now, IngestionBatch.started_at),
            )
        )
        await self.session.flush()
        return jobs

    async def delete_expired_completed_jobs(
        self,
        *,
        completed_before: datetime,
        limit: int = 100,
        dry_run: bool = True,
    ) -> int:
        """Count or delete bounded terminal collector jobs older than retention."""

        if limit < 1:
            raise ValueError("limit must be positive.")
        candidate_ids = list(
            (
                await self.session.scalars(
                    select(CollectorJob.id)
                    .where(
                        CollectorJob.status.in_(_TERMINAL_JOB_STATUSES),
                        CollectorJob.completed_at.is_not(None),
                        CollectorJob.completed_at <= completed_before,
                    )
                    .order_by(CollectorJob.completed_at.asc(), CollectorJob.id.asc())
                    .limit(limit)
                )
            ).all()
        )
        if dry_run or not candidate_ids:
            return len(candidate_ids)

        deleted = (
            await self.session.execute(
                delete(CollectorJob)
                .where(CollectorJob.id.in_(candidate_ids))
                .returning(CollectorJob.id)
            )
        ).all()
        await self.session.flush()
        return len(deleted)

    async def finalize(
        self,
        job_id: UUID,
        *,
        status: str,
        completed_at: datetime,
        records_received: int,
        records_inserted: int,
        records_updated: int,
        records_skipped: int,
        error_code: str | None = None,
        cursor_context: str | None = None,
    ) -> CollectorJob | None:
        values: dict[str, object] = {
            "status": status,
            "completed_at": func.greatest(completed_at, CollectorJob.started_at),
            "records_received": records_received,
            "records_inserted": records_inserted,
            "records_updated": records_updated,
            "records_skipped": records_skipped,
            "error_code": error_code,
            "lease_expires_at": None,
            "updated_at": func.now(),
        }
        if cursor_context is not None:
            values["cursor_context"] = cursor_context

        statement = (
            update(CollectorJob)
            .where(CollectorJob.id == job_id)
            .values(**values)
            .returning(CollectorJob)
        )
        job = await self.session.scalar(statement)
        await self.session.flush()
        return job


class IngestionBatchRepository(BaseRepository[IngestionBatch]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, IngestionBatch)

    async def get_by_job_and_idempotency_key(
        self, collector_job_id: UUID, key: str
    ) -> IngestionBatch | None:
        return await self.session.scalar(
            select(IngestionBatch).where(
                IngestionBatch.collector_job_id == collector_job_id,
                IngestionBatch.idempotency_key == key,
            )
        )

    async def claim_or_get(
        self,
        *,
        collector_job_id: UUID,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None,
        started_at: datetime,
    ) -> tuple[IngestionBatch, bool]:
        """Atomically claim one batch under a job or return the existing batch."""

        validated_provider = require_provider(provider)
        validated_fingerprint = require_sha256(query_fingerprint)
        statement = (
            pg_insert(IngestionBatch)
            .values(
                id=uuid4(),
                collector_job_id=collector_job_id,
                provider=validated_provider,
                operation=operation,
                query_fingerprint=validated_fingerprint,
                status="running",
                started_at=started_at,
                completed_at=None,
                records_received=0,
                records_inserted=0,
                records_updated=0,
                records_skipped=0,
                idempotency_key=idempotency_key,
            )
            .on_conflict_do_nothing(
                index_elements=["collector_job_id", "idempotency_key"]
            )
            .returning(IngestionBatch)
        )
        claimed = await self.session.scalar(statement)
        if claimed is not None:
            await self.session.flush()
            return claimed, True

        existing = await self.get_by_job_and_idempotency_key(
            collector_job_id, idempotency_key
        )
        if existing is None:
            raise RuntimeError(
                "Ingestion batch conflict occurred without existing row."
            )
        return existing, False

    async def finalize(
        self,
        batch_id: UUID,
        *,
        status: str,
        completed_at: datetime,
        records_received: int,
        records_inserted: int,
        records_updated: int,
        records_skipped: int,
    ) -> IngestionBatch | None:
        statement = (
            update(IngestionBatch)
            .where(IngestionBatch.id == batch_id)
            .values(
                status=status,
                completed_at=func.greatest(completed_at, IngestionBatch.started_at),
                records_received=records_received,
                records_inserted=records_inserted,
                records_updated=records_updated,
                records_skipped=records_skipped,
            )
            .returning(IngestionBatch)
        )
        batch = await self.session.scalar(statement)
        await self.session.flush()
        return batch
