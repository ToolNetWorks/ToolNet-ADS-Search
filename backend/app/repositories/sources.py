from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AdvertisementSource
from backend.app.repositories.base import BaseRepository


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
