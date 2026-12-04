from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AdvertisementSource
from backend.app.models._types import (
    PERMISSION_METADATA_KEYS,
    require_provider,
    require_sha256,
    safe_source_metadata,
)
from backend.app.repositories.base import BaseRepository


@dataclass(frozen=True)
class AdvertisementSourceUpsert:
    """Validated provider provenance record for bulk atomic upserts."""

    advertisement_id: UUID
    ingestion_batch_id: UUID | None
    provider: str
    provider_record_id: str | None
    operation: str
    query_fingerprint: str | None
    permission_status: str
    permission_metadata: dict[str, Any] | None
    retention_policy: str
    retention_expires_at: datetime | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


class AdvertisementSourceRepository(BaseRepository[AdvertisementSource]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AdvertisementSource)

    async def get_by_provider_and_advertisement(
        self, provider: str, advertisement_id: UUID
    ) -> AdvertisementSource | None:
        return await self.session.scalar(
            select(AdvertisementSource).where(
                AdvertisementSource.provider == provider,
                AdvertisementSource.advertisement_id == advertisement_id,
            )
        )

    async def upsert_many(self, records: Sequence[AdvertisementSourceUpsert]) -> int:
        """Atomically upsert provenance records keyed by `(advertisement_id, provider)`."""

        if not records:
            return 0

        total = 0
        for allow_advance in (True, False):
            subset = [
                item
                for item in records
                if item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue
            ordered = sorted(
                subset,
                key=lambda item: (item.advertisement_id, item.provider),
            )
            values = [
                {
                    "id": uuid4(),
                    "advertisement_id": item.advertisement_id,
                    "ingestion_batch_id": item.ingestion_batch_id,
                    "provider": require_provider(item.provider),
                    "provider_record_id": item.provider_record_id,
                    "operation": item.operation,
                    "query_fingerprint": require_sha256(item.query_fingerprint),
                    "permission_status": item.permission_status,
                    "permission_metadata": safe_source_metadata(
                        item.permission_metadata,
                        allowed_keys=PERMISSION_METADATA_KEYS,
                    ),
                    "retention_policy": item.retention_policy,
                    "retention_expires_at": item.retention_expires_at,
                    "first_seen_at": item.observed_at,
                    "last_seen_at": item.observed_at,
                }
                for item in ordered
            ]
            insert_stmt = pg_insert(AdvertisementSource).values(values)
            excluded = insert_stmt.excluded
            last_seen_expr = (
                func.greatest(
                    AdvertisementSource.last_seen_at, excluded.last_seen_at
                )
                if allow_advance
                else AdvertisementSource.last_seen_at
            )
            expiry_expr: Any = func.least(AdvertisementSource.retention_expires_at, excluded.retention_expires_at)
            if allow_advance:
                expiry_expr = case(
                    (excluded.last_seen_at > AdvertisementSource.last_seen_at, excluded.retention_expires_at),
                    else_=expiry_expr,
                )
            statement = insert_stmt.on_conflict_do_update(
                index_elements=["advertisement_id", "provider"],
                set_={
                    "ingestion_batch_id": excluded.ingestion_batch_id,
                    "provider_record_id": func.coalesce(
                        excluded.provider_record_id,
                        AdvertisementSource.provider_record_id,
                    ),
                    "operation": excluded.operation,
                    "query_fingerprint": func.coalesce(
                        excluded.query_fingerprint,
                        AdvertisementSource.query_fingerprint,
                    ),
                    "permission_status": excluded.permission_status,
                    "permission_metadata": func.coalesce(
                        excluded.permission_metadata,
                        AdvertisementSource.permission_metadata,
                    ),
                    "retention_policy": excluded.retention_policy,
                    # A replay of the same cache observation cannot renew retention.
                    "retention_expires_at": expiry_expr,
                    "first_seen_at": AdvertisementSource.first_seen_at,
                    "last_seen_at": last_seen_expr,
                },
            ).returning(AdvertisementSource.id)
            rows = (await self.session.scalars(statement)).all()
            total += len(rows)

        await self.session.flush()
        return total
