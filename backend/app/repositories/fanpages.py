from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Fanpage
from backend.app.repositories.base import BaseRepository


class FanpageRepository(BaseRepository[Fanpage]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Fanpage)

    async def get_by_page_id(
        self, page_id: str, *, platform: str = "meta"
    ) -> Fanpage | None:
        statement = select(Fanpage).where(
            Fanpage.platform == platform, Fanpage.page_id == page_id
        )
        return await self.session.scalar(statement)
