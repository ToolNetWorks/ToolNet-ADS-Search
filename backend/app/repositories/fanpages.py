from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Fanpage
from backend.app.repositories.base import BaseRepository
from backend.app.utils.text_normalization import normalize_optional_search_text
from backend.app.utils.url_safety import public_url_for_storage


@dataclass(frozen=True)
class FanpageUpsert:
    """Validated fanpage payload for atomic bulk repository upserts."""

    platform: str
    page_id: str
    page_name: str
    has_source_page_name: bool
    page_url: str | None
    avatar_url: str | None
    followers: int | None
    likes: int | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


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

    async def upsert_many(
        self, records: Sequence[FanpageUpsert]
    ) -> dict[tuple[str, str], Fanpage]:
        """Atomically upsert fanpages in deterministic key order."""

        if not records:
            return {}

        result: dict[tuple[str, str], Fanpage] = {}
        groups = (
            (True, True),
            (True, False),
            (False, True),
            (False, False),
        )
        for has_name, allow_advance in groups:
            subset = [
                item
                for item in records
                if item.has_source_page_name is has_name
                and item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue

            ordered = sorted(
                subset, key=lambda item: (item.platform.strip().casefold(), item.page_id)
            )
            values = [
                {
                    "id": uuid4(),
                    "platform": item.platform.strip().casefold(),
                    "page_id": item.page_id,
                    "page_name": item.page_name,
                    "page_name_normalized": normalize_optional_search_text(
                        item.page_name
                    ),
                    "page_url": public_url_for_storage(item.page_url),
                    "avatar_url": public_url_for_storage(item.avatar_url),
                    "followers": item.followers,
                    "likes": item.likes,
                    "first_seen_at": item.observed_at,
                    "last_seen_at": item.observed_at,
                }
                for item in ordered
            ]
            insert_stmt = pg_insert(Fanpage).values(values)
            excluded = insert_stmt.excluded
            if allow_advance:
                is_not_older = excluded.last_seen_at >= Fanpage.last_seen_at
                set_clause: dict[str, Any] = {
                    "page_name": (
                        case(
                            (is_not_older, excluded.page_name),
                            else_=Fanpage.page_name,
                        )
                        if has_name
                        else Fanpage.page_name
                    ),
                    "page_name_normalized": (
                        case(
                            (is_not_older, excluded.page_name_normalized),
                            else_=Fanpage.page_name_normalized,
                        )
                        if has_name
                        else Fanpage.page_name_normalized
                    ),
                    "page_url": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.page_url, Fanpage.page_url),
                        ),
                        else_=Fanpage.page_url,
                    ),
                    "avatar_url": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.avatar_url, Fanpage.avatar_url),
                        ),
                        else_=Fanpage.avatar_url,
                    ),
                    "followers": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.followers, Fanpage.followers),
                        ),
                        else_=Fanpage.followers,
                    ),
                    "likes": case(
                        (is_not_older, func.coalesce(excluded.likes, Fanpage.likes)),
                        else_=Fanpage.likes,
                    ),
                    "first_seen_at": Fanpage.first_seen_at,
                    "last_seen_at": func.greatest(
                        Fanpage.last_seen_at, excluded.last_seen_at
                    ),
                    "updated_at": case(
                        (is_not_older, func.now()), else_=Fanpage.updated_at
                    ),
                }
            else:
                set_clause = {
                    "page_name": Fanpage.page_name,
                    "page_name_normalized": Fanpage.page_name_normalized,
                    "page_url": func.coalesce(Fanpage.page_url, excluded.page_url),
                    "avatar_url": func.coalesce(
                        Fanpage.avatar_url, excluded.avatar_url
                    ),
                    "followers": func.coalesce(Fanpage.followers, excluded.followers),
                    "likes": func.coalesce(Fanpage.likes, excluded.likes),
                    "first_seen_at": Fanpage.first_seen_at,
                    "last_seen_at": Fanpage.last_seen_at,
                    "updated_at": Fanpage.updated_at,
                }

            statement: Any = insert_stmt.on_conflict_do_update(
                index_elements=["platform", "page_id"],
                set_=set_clause,
            ).returning(Fanpage)
            rows = (await self.session.scalars(statement)).all()
            for row in rows:
                result[(row.platform, row.page_id)] = row

        await self.session.flush()
        return result
