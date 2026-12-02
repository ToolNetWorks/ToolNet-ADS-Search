from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Advertisement
from backend.app.repositories.base import BaseRepository


class AdvertisementRepository(BaseRepository[Advertisement]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Advertisement)

    async def get_by_library_id(
        self, library_id: str, *, platform: str = "meta"
    ) -> Advertisement | None:
        statement = select(Advertisement).where(
            Advertisement.platform == platform,
            Advertisement.library_id == library_id,
        )
        return await self.session.scalar(statement)
