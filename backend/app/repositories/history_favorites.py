"""Authorized O(1) advertisement hydration & offline history/favorites stores (TASK 14)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.repositories.ad_search import (
    AdSearchRepository,
    LocalAdSearchCriteria,
    LocalAdSearchRow,
)
from backend.app.schemas.history_favorites import (
    FavoriteAdvertisementRecord,
    FavoriteCollectionRecord,
    FavoritesRepositoryProtocol,
    SearchHistoryRecord,
    SearchHistoryRepositoryProtocol,
)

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
