from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Creative
from backend.app.repositories.base import BaseRepository


class CreativeRepository(BaseRepository[Creative]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Creative)

    async def get_by_sha256(self, sha256: str) -> list[Creative]:
        return list(
            await self.session.scalars(
                select(Creative)
                .where(Creative.sha256 == sha256)
                .order_by(Creative.id)
                .limit(100)
            )
        )
