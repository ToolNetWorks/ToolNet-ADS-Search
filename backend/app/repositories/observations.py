from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AdvertisementObservation
from backend.app.models._types import (
    OBSERVATION_METADATA_KEYS,
    require_provider,
    require_sha256,
    safe_source_metadata,
)
from backend.app.repositories.base import BaseRepository, page_bounds


@dataclass(frozen=True)
class ObservationInsert:
    """Validated observation snapshot payload for idempotent bulk inserts."""

    advertisement_id: UUID
    provider: str
    observed_at: datetime
    source_updated_at: datetime | None
    status: str | None
    start_date: date | None
    end_date: date | None
    impressions_min: int | None
    impressions_max: int | None
    source_metadata: dict[str, Any] | None
    observation_fingerprint: str
    is_verified_observation: bool = True
    creative_count: int | None = None


class AdvertisementObservationRepository(BaseRepository[AdvertisementObservation]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AdvertisementObservation)

    async def paginate_for_advertisement(
        self,
        advertisement_id: UUID,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> list[AdvertisementObservation]:
        offset, limit = page_bounds(page, page_size)
        statement = (
            select(AdvertisementObservation)
            .where(AdvertisementObservation.advertisement_id == advertisement_id)
            .order_by(
                AdvertisementObservation.observed_at.desc(),
                AdvertisementObservation.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def insert_many_ignore_conflicts(
        self, records: Sequence[ObservationInsert]
    ) -> int:
        """Insert observation history idempotently using `(ad_id, provider, fp)`."""

        if not records:
            return 0

        ordered = sorted(
            records,
            key=lambda item: (
                item.advertisement_id,
                item.provider,
                item.observation_fingerprint,
            ),
        )
        values = [
            {
                "id": uuid4(),
                "advertisement_id": item.advertisement_id,
                "provider": require_provider(item.provider),
                "observed_at": item.observed_at,
                "last_confirmed_at": item.observed_at,
                "confirmation_count": 1,
                "is_verified_observation": item.is_verified_observation,
                "creative_count": item.creative_count,
                "source_updated_at": item.source_updated_at,
                "status": item.status,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "impressions_min": item.impressions_min,
                "impressions_max": item.impressions_max,
                "source_metadata": safe_source_metadata(
                    item.source_metadata,
                    allowed_keys=OBSERVATION_METADATA_KEYS,
                ),
                "observation_fingerprint": require_sha256(
                    item.observation_fingerprint
                ),
            }
            for item in ordered
        ]
        statement = (
            pg_insert(AdvertisementObservation)
            .values(values)
            .on_conflict_do_nothing(
                index_elements=[
                    "advertisement_id",
                    "provider",
                    "observation_fingerprint",
                ]
            )
            .returning(AdvertisementObservation.id)
        )
        rows = (await self.session.scalars(statement)).all()
        await self.session.flush()
        return len(rows)
