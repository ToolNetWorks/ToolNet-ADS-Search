from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import CollectorJob, IngestionBatch
from backend.app.models._types import require_provider, require_sha256
from backend.app.repositories.base import BaseRepository


class CollectorJobRepository(BaseRepository[CollectorJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, CollectorJob)

    async def get_by_idempotency_key(self, key: str) -> CollectorJob | None:
        return await self.session.scalar(
            select(CollectorJob).where(CollectorJob.idempotency_key == key)
        )

    async def claim_or_get(
        self,
        *,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None,
        started_at: datetime,
    ) -> tuple[CollectorJob, bool]:
        """Atomically claim a collector job key or return the existing row."""

        validated_provider = require_provider(provider)
        validated_fingerprint = require_sha256(query_fingerprint)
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
    ) -> CollectorJob | None:
        statement = (
            update(CollectorJob)
            .where(CollectorJob.id == job_id)
            .values(
                status=status,
                completed_at=func.greatest(completed_at, CollectorJob.started_at),
                records_received=records_received,
                records_inserted=records_inserted,
                records_updated=records_updated,
                records_skipped=records_skipped,
                error_code=error_code,
            )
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
