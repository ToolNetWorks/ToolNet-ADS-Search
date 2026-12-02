from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import CollectorJob, IngestionBatch
from backend.app.repositories.base import BaseRepository


class CollectorJobRepository(BaseRepository[CollectorJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, CollectorJob)

    async def get_by_idempotency_key(self, key: str) -> CollectorJob | None:
        return await self.session.scalar(
            select(CollectorJob).where(CollectorJob.idempotency_key == key)
        )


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
