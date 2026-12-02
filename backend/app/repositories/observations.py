from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AdvertisementObservation
from backend.app.repositories.base import BaseRepository, page_bounds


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
