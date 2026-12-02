from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def check_search_database(session: AsyncSession) -> bool:
    """Check a caller-supplied session; never initialize a connection at import."""

    await session.execute(text("SELECT 1"))
    return True
