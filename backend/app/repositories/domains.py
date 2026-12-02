from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Domain
from backend.app.repositories.base import BaseRepository


class DomainRepository(BaseRepository[Domain]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Domain)

    async def get_by_hostname(self, hostname: str) -> Domain | None:
        statement = select(Domain).where(
            Domain.hostname == hostname.casefold().rstrip(".")
        )
        return await self.session.scalar(statement)
