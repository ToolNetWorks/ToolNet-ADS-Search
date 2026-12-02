from __future__ import annotations

from typing import Any, Generic, TypeVar, cast
from uuid import UUID

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.engine import CursorResult, Result
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.base import Base

ModelType = TypeVar("ModelType", bound=Base)
MAX_PAGE_SIZE = 100
MAX_PAGE_OFFSET = 100_000


def affected_row_count(result: Result[Any]) -> int:
    """Extract affected row count safely across SQLAlchemy async DML results."""

    return int(cast(CursorResult[Any], result).rowcount or 0)


def page_bounds(page: int, page_size: int) -> tuple[int, int]:
    """Return a bounded SQL offset and limit without loading an entire table."""

    if type(page) is not int or page < 1:
        raise ValueError("Page must be a positive integer.")
    if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"Page size must be between 1 and {MAX_PAGE_SIZE}.")

    offset = (page - 1) * page_size
    if offset > MAX_PAGE_OFFSET:
        raise ValueError("Page exceeds the supported pagination range.")
    return offset, page_size


class BaseRepository(Generic[ModelType]):
    """Thin, flush-only repository; the caller owns commit and rollback."""

    model: type[ModelType]

    def __init__(self, session: AsyncSession, model: type[ModelType]) -> None:
        self.session = session
        self.model = model

    async def get_by_id(self, entity_id: UUID) -> ModelType | None:
        return await self.session.get(self.model, entity_id)

    async def insert(self, entity: ModelType) -> ModelType:
        if not isinstance(entity, self.model):
            raise TypeError("Repository cannot insert a different model type.")
        self.session.add(entity)
        await self.session.flush()
        return entity

    async def update(self, entity_id: UUID, values: dict[str, Any]) -> ModelType | None:
        if not values:
            return await self.get_by_id(entity_id)

        columns = {attribute.key for attribute in sa_inspect(self.model).column_attrs}
        forbidden = {"id", "created_at", "updated_at"}
        if any(key not in columns or key in forbidden for key in values):
            raise ValueError("Update contains an unknown or immutable field.")

        entity = await self.get_by_id(entity_id)
        if entity is None:
            return None

        for key, value in values.items():
            setattr(entity, key, value)

        await self.session.flush()
        return entity

    async def paginate(self, *, page: int = 1, page_size: int = 25) -> list[ModelType]:
        offset, limit = page_bounds(page, page_size)
        id_column = sa_inspect(self.model).primary_key[0]
        created_column = getattr(self.model, "created_at", id_column)
        statement = (
            select(self.model)
            .order_by(created_column.desc(), id_column.desc())
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.scalars(statement)
        return list(result.all())
