"""Authorized O(1) advertisement hydration & offline history/favorites stores (TASK 14)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.session import session_transaction
from backend.app.models.user_activity import (
    FavoriteAdvertisementRow,
    FavoriteCollectionItemRow,
    FavoriteCollectionRow,
    SearchHistoryRow,
)
from backend.app.repositories.ad_search import (
    AdSearchRepository,
    LocalAdSearchCriteria,
    LocalAdSearchRow,
)
from backend.app.repositories.base import affected_row_count
from backend.app.schemas.history_favorites import (
    FavoriteAdvertisementRecord,
    FavoriteCollectionRecord,
    FavoritesRepositoryProtocol,
    SearchHistoryRecord,
    SearchHistoryRepositoryProtocol,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

MAX_HYDRATE_BATCH = 200


class FavoriteAdHydrationRepository:
    """Read-only O(1) batch hydration reusing AdSearchRepository provenance & analytics."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def hydrate_authorized_ads(
        self,
        *,
        advertisement_ids: Sequence[UUID] = (),
        platform_library_pairs: Sequence[tuple[str, str]] = (),
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        analytics_benchmark_fingerprint: str,
        scoring_algorithm_version: str,
        scoring_config_version: str,
        running_days_freshness_seconds: int = 86_400,
        query_timeout_ms: int = 30_000,
    ) -> tuple[LocalAdSearchRow, ...]:
        """Hydrate up to 200 authorized stored advertisements in O(1) SQL queries."""
        unique_ids = tuple(dict.fromkeys(advertisement_ids))
        unique_pairs = tuple(
            dict.fromkeys(
                (platform.strip().casefold(), library_id.strip())
                for platform, library_id in platform_library_pairs
                if platform.strip() and library_id.strip()
            )
        )
        if not unique_ids and not unique_pairs:
            return ()
        total = len(unique_ids) + len(unique_pairs)
        if total > MAX_HYDRATE_BATCH:
            raise ValueError(f"Hydration batch must not exceed {MAX_HYDRATE_BATCH} identities.")
        if not permitted_providers:
            return ()

        criteria = LocalAdSearchCriteria(
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            running_days_freshness_seconds=running_days_freshness_seconds,
            include_advertisement_ids=unique_ids,
            include_platform_library_pairs=unique_pairs,
            analytics_benchmark_fingerprint=analytics_benchmark_fingerprint,
            scoring_algorithm_version=scoring_algorithm_version,
            scoring_config_version=scoring_config_version,
            sort_by="last_seen_at",
            sort_direction="desc",
            page_size=MAX_HYDRATE_BATCH,
            query_timeout_ms=query_timeout_ms,
        )
        page = await AdSearchRepository(self.session).search(criteria)
        return page.rows


class InMemorySearchHistoryRepository(SearchHistoryRepositoryProtocol):
    """Instance-scoped tenant-isolated search history store for offline verification."""

    def __init__(self) -> None:
        self._records: dict[UUID, SearchHistoryRecord] = {}

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        return sum(
            1
            for item in self._records.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def add(self, record: SearchHistoryRecord) -> SearchHistoryRecord:
        self._records[record.history_id] = record
        return record

    async def get_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> SearchHistoryRecord | None:
        item = self._records.get(history_id)
        if item is None or item.tenant_id != tenant_id or item.owner_user_id != owner_user_id:
            return None
        return item

    async def list_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[SearchHistoryRecord, ...]:
        return tuple(
            item
            for item in self._records.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def delete_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        existing = await self.get_for_owner(
            history_id=history_id, tenant_id=tenant_id, owner_user_id=owner_user_id
        )
        if existing is None:
            return False
        self._records.pop(history_id, None)
        return True

    async def clear_for_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        to_remove = [
            history_id
            for history_id, item in self._records.items()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        ]
        for history_id in to_remove:
            self._records.pop(history_id, None)
        return len(to_remove)

    async def purge_expired(self, *, evaluated_at: datetime) -> int:
        now = evaluated_at.astimezone(UTC)
        expired_ids = [
            history_id
            for history_id, item in self._records.items()
            if item.retention_expires_at is not None
            and item.retention_expires_at.astimezone(UTC) <= now
        ]
        for history_id in expired_ids:
            self._records.pop(history_id, None)
        return len(expired_ids)


class InMemoryFavoritesRepository(FavoritesRepositoryProtocol):
    """Instance-scoped tenant-isolated favorites & collections store for offline tests."""

    def __init__(self) -> None:
        self._favorites: dict[UUID, FavoriteAdvertisementRecord] = {}
        self._collections: dict[UUID, FavoriteCollectionRecord] = {}

    async def count_favorites_by_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> int:
        return sum(
            1
            for item in self._favorites.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def get_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteAdvertisementRecord | None:
        item = self._favorites.get(favorite_id)
        if item is None or item.tenant_id != tenant_id or item.owner_user_id != owner_user_id:
            return None
        return item

    async def get_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> FavoriteAdvertisementRecord | None:
        norm_platform = platform.strip().casefold()
        norm_lib = library_id.strip()
        for item in self._favorites.values():
            if (
                item.tenant_id == tenant_id
                and item.owner_user_id == owner_user_id
                and item.platform == norm_platform
                and item.library_id == norm_lib
            ):
                return item
        return None

    async def list_favorites_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteAdvertisementRecord, ...]:
        return tuple(
            item
            for item in self._favorites.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def save_favorite(
        self, record: FavoriteAdvertisementRecord
    ) -> tuple[FavoriteAdvertisementRecord, bool]:
        existing = await self.get_favorite_by_identity(
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
            platform=record.platform,
            library_id=record.library_id,
        )
        if existing is not None:
            return existing, False
        self._favorites[record.favorite_id] = record
        return record, True

    async def update_favorite_for_owner(
        self, record: FavoriteAdvertisementRecord
    ) -> FavoriteAdvertisementRecord:
        existing = await self.get_favorite_for_owner(
            favorite_id=record.favorite_id,
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
        )
        if existing is None:
            raise KeyError("Favorite not found for owner.")
        self._favorites[record.favorite_id] = record
        return record

    async def delete_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        existing = await self.get_favorite_for_owner(
            favorite_id=favorite_id, tenant_id=tenant_id, owner_user_id=owner_user_id
        )
        if existing is None:
            return False
        self._favorites.pop(favorite_id, None)
        return True

    async def delete_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> bool:
        existing = await self.get_favorite_by_identity(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            platform=platform,
            library_id=library_id,
        )
        if existing is None:
            return False
        self._favorites.pop(existing.favorite_id, None)
        return True

    async def count_collections_by_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> int:
        return sum(
            1
            for item in self._collections.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def get_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteCollectionRecord | None:
        item = self._collections.get(collection_id)
        if item is None or item.tenant_id != tenant_id or item.owner_user_id != owner_user_id:
            return None
        return item

    async def list_collections_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteCollectionRecord, ...]:
        return tuple(
            item
            for item in self._collections.values()
            if item.tenant_id == tenant_id and item.owner_user_id == owner_user_id
        )

    async def create_collection(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord:
        for existing in self._collections.values():
            if (
                existing.tenant_id == record.tenant_id
                and existing.owner_user_id == record.owner_user_id
                and existing.normalized_name == record.normalized_name
            ):
                raise ValueError("Duplicate collection name for owner.")
        self._collections[record.collection_id] = record
        return record

    async def update_collection_for_owner(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord:
        existing = await self.get_collection_for_owner(
            collection_id=record.collection_id,
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
        )
        if existing is None:
            raise KeyError("Collection not found for owner.")
        for other in self._collections.values():
            if (
                other.collection_id != record.collection_id
                and other.tenant_id == record.tenant_id
                and other.owner_user_id == record.owner_user_id
                and other.normalized_name == record.normalized_name
            ):
                raise ValueError("Duplicate collection name for owner.")
        self._collections[record.collection_id] = record
        return record

    async def delete_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        existing = await self.get_collection_for_owner(
            collection_id=collection_id,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
        if existing is None:
            return False
        self._collections.pop(collection_id, None)
        for fav_id, fav in list(self._favorites.items()):
            if (
                fav.tenant_id == tenant_id
                and fav.owner_user_id == owner_user_id
                and collection_id in fav.collection_ids
            ):
                self._favorites[fav_id] = fav.model_copy(
                    update={
                        "collection_ids": tuple(
                            cid for cid in fav.collection_ids if cid != collection_id
                        )
                    }
                )
        return True


def _history_row_to_record(row: SearchHistoryRow) -> SearchHistoryRecord:
    return SearchHistoryRecord(
        history_id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        search_type=row.search_type,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        returned_count=row.returned_count,
        searched_at=row.searched_at,
        retention_expires_at=row.retention_expires_at,
        keyword=row.keyword,
        image_sha256=row.image_sha256,
        video_sha256=row.video_sha256,
        source_platform=row.source_platform,
        source_video_id=row.source_video_id,
        normalized_source_url=row.normalized_source_url,
        country=row.country,
        mode=row.mode,  # type: ignore[arg-type]
        publisher_platforms=tuple(str(item) for item in (row.publisher_platforms or [])),
        selected_filters=dict(row.selected_filters or {}),
        replay_query=dict(row.replay_query) if row.replay_query is not None else None,
        searchable_text=row.searchable_text,
    )


def _collection_row_to_record(row: FavoriteCollectionRow) -> FavoriteCollectionRecord:
    return FavoriteCollectionRecord(
        collection_id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        name=row.name,
        normalized_name=row.normalized_name,
        kind=row.kind,  # type: ignore[arg-type]
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _favorite_row_to_record(
    row: FavoriteAdvertisementRow, collection_ids: Sequence[UUID]
) -> FavoriteAdvertisementRecord:
    return FavoriteAdvertisementRecord(
        favorite_id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        advertisement_id=row.advertisement_id,
        platform=row.platform,
        library_id=row.library_id,
        collection_ids=tuple(collection_ids),
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class PostgresSearchHistoryRepository(SearchHistoryRepositoryProtocol):
    """PostgreSQL tenant & owner isolated search history repository (TASK 15)."""

    def __init__(self, *, session_factory: SessionFactory | None = None) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        async with self._session_factory() as session:
            val = await session.scalar(
                select(func.count())
                .select_from(SearchHistoryRow)
                .where(
                    SearchHistoryRow.tenant_id == tenant_id,
                    SearchHistoryRow.owner_user_id == owner_user_id,
                )
            )
            return int(val or 0)

    async def add(self, record: SearchHistoryRecord) -> SearchHistoryRecord:
        async with self._session_factory() as session:
            row = SearchHistoryRow(
                id=record.history_id,
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                search_type=record.search_type,
                status=record.status,
                returned_count=record.returned_count,
                searched_at=record.searched_at.astimezone(UTC),
                retention_expires_at=(
                    record.retention_expires_at.astimezone(UTC)
                    if record.retention_expires_at is not None
                    else None
                ),
                keyword=record.keyword,
                image_sha256=record.image_sha256,
                video_sha256=record.video_sha256,
                source_platform=record.source_platform,
                source_video_id=record.source_video_id,
                normalized_source_url=record.normalized_source_url,
                country=record.country,
                mode=record.mode,
                publisher_platforms=list(record.publisher_platforms),
                selected_filters=dict(record.selected_filters),
                replay_query=dict(record.replay_query) if record.replay_query is not None else None,
                searchable_text=record.searchable_text,
                created_at=record.searched_at.astimezone(UTC),
            )
            session.add(row)
            await session.flush()
            return _history_row_to_record(row)

    async def get_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> SearchHistoryRecord | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SearchHistoryRow).where(
                    SearchHistoryRow.id == history_id,
                    SearchHistoryRow.tenant_id == tenant_id,
                    SearchHistoryRow.owner_user_id == owner_user_id,
                )
            )
            return _history_row_to_record(row) if row is not None else None

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
    ) -> tuple[SearchHistoryRecord, ...]:
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(SearchHistoryRow)
                .where(
                    SearchHistoryRow.tenant_id == tenant_id,
                    SearchHistoryRow.owner_user_id == owner_user_id,
                )
                .order_by(SearchHistoryRow.searched_at.desc(), SearchHistoryRow.id.desc())
                .limit(1000)
            )
            return tuple(_history_row_to_record(r) for r in rows.all())

    async def delete_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(SearchHistoryRow).where(
                    SearchHistoryRow.id == history_id,
                    SearchHistoryRow.tenant_id == tenant_id,
                    SearchHistoryRow.owner_user_id == owner_user_id,
                )
            )
            return affected_row_count(res) > 0

    async def clear_for_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(SearchHistoryRow).where(
                    SearchHistoryRow.tenant_id == tenant_id,
                    SearchHistoryRow.owner_user_id == owner_user_id,
                )
            )
            return affected_row_count(res)

    async def purge_expired(self, *, evaluated_at: datetime) -> int:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(SearchHistoryRow).where(
                    SearchHistoryRow.retention_expires_at.is_not(None),
                    SearchHistoryRow.retention_expires_at <= evaluated_at.astimezone(UTC),
                )
            )
            return affected_row_count(res)


class PostgresFavoritesRepository(FavoritesRepositoryProtocol):
    """PostgreSQL tenant & owner isolated Favorites & Collections repository (TASK 15)."""

    def __init__(self, *, session_factory: SessionFactory | None = None) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction

    async def _load_collections_for_favorites(
        self, session: AsyncSession, favorite_ids: Sequence[UUID]
    ) -> dict[UUID, list[UUID]]:
        if not favorite_ids:
            return {}
        rows = (
            await session.execute(
                select(
                    FavoriteCollectionItemRow.favorite_id,
                    FavoriteCollectionItemRow.collection_id,
                )
                .where(FavoriteCollectionItemRow.favorite_id.in_(list(favorite_ids)))
                .order_by(FavoriteCollectionItemRow.added_at.asc())
            )
        ).all()
        grouped: dict[UUID, list[UUID]] = defaultdict(list)
        for fav_id, col_id in rows:
            grouped[fav_id].append(col_id)
        return grouped

    async def _sync_collection_links(
        self,
        session: AsyncSession,
        *,
        favorite_id: UUID,
        collection_ids: Sequence[UUID],
        added_at: datetime,
    ) -> None:
        await session.execute(
            delete(FavoriteCollectionItemRow).where(
                FavoriteCollectionItemRow.favorite_id == favorite_id
            )
        )
        unique_cols = tuple(dict.fromkeys(collection_ids))
        if not unique_cols:
            return
        values = [
            {
                "collection_id": col_id,
                "favorite_id": favorite_id,
                "added_at": added_at.astimezone(UTC),
            }
            for col_id in unique_cols
        ]
        await session.execute(pg_insert(FavoriteCollectionItemRow).values(values))

    async def count_favorites_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        async with self._session_factory() as session:
            val = await session.scalar(
                select(func.count())
                .select_from(FavoriteAdvertisementRow)
                .where(
                    FavoriteAdvertisementRow.tenant_id == tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                )
            )
            return int(val or 0)

    async def get_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteAdvertisementRecord | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.id == favorite_id,
                    FavoriteAdvertisementRow.tenant_id == tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                )
            )
            if row is None:
                return None
            cols = await self._load_collections_for_favorites(session, [row.id])
            return _favorite_row_to_record(row, cols.get(row.id, ()))

    async def get_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> FavoriteAdvertisementRecord | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.tenant_id == tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                    FavoriteAdvertisementRow.platform == platform.strip().casefold(),
                    FavoriteAdvertisementRow.library_id == library_id.strip(),
                )
            )
            if row is None:
                return None
            cols = await self._load_collections_for_favorites(session, [row.id])
            return _favorite_row_to_record(row, cols.get(row.id, ()))

    async def list_favorites_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteAdvertisementRecord, ...]:
        async with self._session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(FavoriteAdvertisementRow)
                        .where(
                            FavoriteAdvertisementRow.tenant_id == tenant_id,
                            FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                        )
                        .order_by(
                            FavoriteAdvertisementRow.created_at.desc(),
                            FavoriteAdvertisementRow.id.desc(),
                        )
                        .limit(2000)
                    )
                ).all()
            )
            cols_by_fav = await self._load_collections_for_favorites(
                session, [r.id for r in rows]
            )
            return tuple(
                _favorite_row_to_record(r, cols_by_fav.get(r.id, ())) for r in rows
            )

    async def save_favorite(
        self, record: FavoriteAdvertisementRecord
    ) -> tuple[FavoriteAdvertisementRecord, bool]:
        async with self._session_factory() as session:
            norm_platform = record.platform.strip().casefold()
            norm_lib = record.library_id.strip()
            inserted_id = await session.scalar(
                pg_insert(FavoriteAdvertisementRow)
                .values(
                    id=record.favorite_id,
                    tenant_id=record.tenant_id,
                    owner_user_id=record.owner_user_id,
                    advertisement_id=record.advertisement_id,
                    platform=norm_platform,
                    library_id=norm_lib,
                    note=record.note,
                    created_at=record.created_at.astimezone(UTC),
                    updated_at=record.updated_at.astimezone(UTC),
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        FavoriteAdvertisementRow.tenant_id,
                        FavoriteAdvertisementRow.owner_user_id,
                        FavoriteAdvertisementRow.platform,
                        FavoriteAdvertisementRow.library_id,
                    ]
                )
                .returning(FavoriteAdvertisementRow.id)
            )
            created = inserted_id is not None
            if created and record.collection_ids:
                await self._sync_collection_links(
                    session,
                    favorite_id=record.favorite_id,
                    collection_ids=record.collection_ids,
                    added_at=record.created_at,
                )
            row = await session.scalar(
                select(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.tenant_id == record.tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == record.owner_user_id,
                    FavoriteAdvertisementRow.platform == norm_platform,
                    FavoriteAdvertisementRow.library_id == norm_lib,
                )
            )
            assert row is not None
            cols = await self._load_collections_for_favorites(session, [row.id])
            return _favorite_row_to_record(row, cols.get(row.id, ())), created

    async def update_favorite_for_owner(
        self, record: FavoriteAdvertisementRecord
    ) -> FavoriteAdvertisementRecord:
        async with self._session_factory() as session:
            res = await session.execute(
                update(FavoriteAdvertisementRow)
                .where(
                    FavoriteAdvertisementRow.id == record.favorite_id,
                    FavoriteAdvertisementRow.tenant_id == record.tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == record.owner_user_id,
                )
                .values(
                    note=record.note,
                    advertisement_id=record.advertisement_id,
                    updated_at=record.updated_at.astimezone(UTC),
                )
            )
            if not affected_row_count(res):
                raise KeyError("Favorite not found for owner.")
            await self._sync_collection_links(
                session,
                favorite_id=record.favorite_id,
                collection_ids=record.collection_ids,
                added_at=record.updated_at,
            )
            row = await session.scalar(
                select(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.id == record.favorite_id
                )
            )
            assert row is not None
            cols = await self._load_collections_for_favorites(session, [row.id])
            return _favorite_row_to_record(row, cols.get(row.id, ()))

    async def delete_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.id == favorite_id,
                    FavoriteAdvertisementRow.tenant_id == tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                )
            )
            return affected_row_count(res) > 0

    async def delete_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(FavoriteAdvertisementRow).where(
                    FavoriteAdvertisementRow.tenant_id == tenant_id,
                    FavoriteAdvertisementRow.owner_user_id == owner_user_id,
                    FavoriteAdvertisementRow.platform == platform.strip().casefold(),
                    FavoriteAdvertisementRow.library_id == library_id.strip(),
                )
            )
            return affected_row_count(res) > 0

    async def count_collections_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        async with self._session_factory() as session:
            val = await session.scalar(
                select(func.count())
                .select_from(FavoriteCollectionRow)
                .where(
                    FavoriteCollectionRow.tenant_id == tenant_id,
                    FavoriteCollectionRow.owner_user_id == owner_user_id,
                )
            )
            return int(val or 0)

    async def get_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteCollectionRecord | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(FavoriteCollectionRow).where(
                    FavoriteCollectionRow.id == collection_id,
                    FavoriteCollectionRow.tenant_id == tenant_id,
                    FavoriteCollectionRow.owner_user_id == owner_user_id,
                )
            )
            return _collection_row_to_record(row) if row is not None else None

    async def list_collections_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteCollectionRecord, ...]:
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(FavoriteCollectionRow)
                .where(
                    FavoriteCollectionRow.tenant_id == tenant_id,
                    FavoriteCollectionRow.owner_user_id == owner_user_id,
                )
                .order_by(FavoriteCollectionRow.normalized_name.asc(), FavoriteCollectionRow.id.asc())
                .limit(500)
            )
            return tuple(_collection_row_to_record(r) for r in rows.all())

    async def create_collection(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord:
        async with self._session_factory() as session:
            row = FavoriteCollectionRow(
                id=record.collection_id,
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                name=record.name,
                normalized_name=record.normalized_name,
                kind=record.kind,
                description=record.description,
                created_at=record.created_at.astimezone(UTC),
                updated_at=record.updated_at.astimezone(UTC),
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError:
                raise ValueError("Duplicate collection name for owner.") from None
            return _collection_row_to_record(row)

    async def update_collection_for_owner(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord:
        async with self._session_factory() as session:
            try:
                res = await session.execute(
                    update(FavoriteCollectionRow)
                    .where(
                        FavoriteCollectionRow.id == record.collection_id,
                        FavoriteCollectionRow.tenant_id == record.tenant_id,
                        FavoriteCollectionRow.owner_user_id == record.owner_user_id,
                    )
                    .values(
                        name=record.name,
                        normalized_name=record.normalized_name,
                        kind=record.kind,
                        description=record.description,
                        updated_at=record.updated_at.astimezone(UTC),
                    )
                )
                await session.flush()
            except IntegrityError:
                raise ValueError("Duplicate collection name for owner.") from None
            if not affected_row_count(res):
                raise KeyError("Collection not found for owner.")
            row = await session.scalar(
                select(FavoriteCollectionRow).where(
                    FavoriteCollectionRow.id == record.collection_id
                )
            )
            assert row is not None
            return _collection_row_to_record(row)

    async def delete_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(FavoriteCollectionRow).where(
                    FavoriteCollectionRow.id == collection_id,
                    FavoriteCollectionRow.tenant_id == tenant_id,
                    FavoriteCollectionRow.owner_user_id == owner_user_id,
                )
            )
            return affected_row_count(res) > 0
