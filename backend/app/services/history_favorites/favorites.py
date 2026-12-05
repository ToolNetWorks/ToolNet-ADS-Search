"""Favorites, Collections, Saved ADS Intelligence, and Download integration (TASK 14)."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.repositories.ad_search import LocalAdSearchRow
from backend.app.repositories.history_favorites import (
    MAX_HYDRATE_BATCH,
    FavoriteAdHydrationRepository,
    InMemoryFavoritesRepository,
)
from backend.app.schemas.history_favorites import (
    FavoriteAdvertisementRecord,
    FavoriteCollectionRecord,
    FavoritesRepositoryProtocol,
    UserWorkspaceContext,
)
from backend.app.schemas.media_download import MediaDownloadActorContext
from backend.app.schemas.metrics import MetricComparisonContext
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.history.schemas import (
    AdvertisementHistory,
    HistoryWindowPreset,
)
from backend.app.services.analytics.history.service import AdGrowthHistoryService
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.schemas import RelatedAdsPage
from backend.app.services.analytics.scoring.schemas import ScoringAlgorithmConfig
from backend.app.services.campaign.schemas import (
    BudgetPlanGoalMetric,
    CampaignPlan,
    CampaignPlanInput,
)
from backend.app.services.campaign.service import CampaignBuilderService
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.history_favorites.exceptions import (
    FavoriteCollectionConflictError,
    FavoriteCollectionNotFoundError,
    FavoriteEntitlementError,
    FavoriteInvalidInputError,
    FavoriteNotFoundError,
    SavedAdSourceUnavailableError,
)
from backend.app.services.history_favorites.schemas import (
    FavoriteCollectionCreate,
    FavoriteCollectionPage,
    FavoriteCollectionSummary,
    FavoriteCollectionUpdate,
    FavoriteSortField,
    FavoritesPage,
    FavoritesQuery,
    HydratedFavoriteItem,
    SaveFavoriteInput,
    SaveFavoriteResult,
    SortDirection,
    decode_favorite_cursor,
    decode_keyset_cursor,
    encode_keyset_cursor,
    stable_fingerprint,
)
from backend.app.services.media.downloads.schemas import (
    AdDownloadCapabilities,
    MediaDownloadRequest,
    MediaDownloadResolution,
)
from backend.app.services.media.downloads.service import AdMediaDownloadService
from backend.app.services.search.local import row_to_local_search_ad
from backend.app.services.search.local_schemas import (
    LocalSearchAd,
    LocalSearchFilters,
    LocalSearchQuery,
)
from backend.app.utils.text_normalization import normalize_search_text

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _collection_summary(
    record: FavoriteCollectionRecord, *, item_count: int
) -> FavoriteCollectionSummary:
    return FavoriteCollectionSummary(
        collection_id=record.collection_id,
        name=record.name,
        kind=record.kind,
        description=record.description,
        item_count=item_count,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _favorites_fingerprint(actor: UserWorkspaceContext, query: FavoritesQuery) -> str:
    return stable_fingerprint(
        {
            "tenant_id": str(actor.tenant_id),
            "user_id": str(actor.user_id),
            "keyword": normalize_search_text(query.keyword),
            "collection_id": str(query.collection_id) if query.collection_id else None,
            "platform": query.platform.strip().casefold() if query.platform else None,
            "publisher_platforms": sorted(
                {p.strip().casefold() for p in query.publisher_platforms if p.strip()}
            ),
            "media_type": query.media_type,
            "status": query.status,
            "country_code": query.country_code,
            "has_note": query.has_note,
            "include_revoked": query.include_revoked,
            "sort_by": query.sort_by,
            "sort_direction": query.sort_direction,
        }
    )


def _numeric_sort_value(
    item: HydratedFavoriteItem, sort_by: FavoriteSortField
) -> int | float | Decimal | None:
    if sort_by == "saved_at":
        return item.created_at.timestamp()
    ad = item.ad
    if ad is None:
        return None
    if sort_by == "last_seen_at":
        return ad.last_seen_at.timestamp()
    if sort_by == "start_date":
        if ad.start_date is None:
            return None
        parsed = datetime.fromisoformat(ad.start_date)
        return (parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)).timestamp()
    if sort_by == "running_days":
        return ad.running_days
    if sort_by == "burst_index":
        return ad.burst_index
    if sort_by == "scaling_score":
        return ad.scaling_score
    if sort_by == "estimated_spend":
        return ad.estimated_spend_min
    if sort_by == "estimated_reach":
        return ad.estimated_reach_min
    return ad.duplicate_count


def _favorite_sort_key(
    item: HydratedFavoriteItem,
    *,
    sort_by: FavoriteSortField,
    sort_direction: SortDirection,
) -> tuple[bool, int | float | Decimal, str]:
    raw_value = _numeric_sort_value(item, sort_by)
    if raw_value is None:
        return (True, 0, str(item.favorite_id))
    ordered_val = -raw_value if sort_direction == "desc" else raw_value
    tie = str(item.favorite_id)
    # Invert tie-breaker cleanly in desc by preserving lexicographic order after value
    return (False, ordered_val, tie)


def _matches_query(item: HydratedFavoriteItem, query: FavoritesQuery) -> bool:
    if query.collection_id is not None and query.collection_id not in item.collection_ids:
        return False
    if query.has_note is True and not item.note:
        return False
    if query.has_note is False and item.note:
        return False
    if query.platform is not None and item.platform != query.platform.strip().casefold():
        return False
    if item.is_revoked_or_expired or item.ad is None:
        if not query.include_revoked:
            return False
        if (
            query.publisher_platforms
            or query.media_type != "all"
            or query.status != "all"
            or query.country_code is not None
        ):
            return False
        norm_kw = normalize_search_text(query.keyword)
        if not norm_kw:
            return True
        haystack = normalize_search_text(f"{item.library_id} {item.note or ''}")
        return norm_kw in haystack

    ad = item.ad
    if query.publisher_platforms:
        target_plats = {p.strip().casefold() for p in query.publisher_platforms if p.strip()}
        if not (target_plats & {p.casefold() for p in ad.publisher_platforms}):
            return False
    if query.media_type in {"image", "video"} and query.media_type not in ad.creative_media_types:
        return False
    if query.status != "all" and ad.status != query.status:
        return False
    if query.country_code is not None and query.country_code != "ALL" and ad.country_code != query.country_code:
        return False

    norm_kw = normalize_search_text(query.keyword)
    if norm_kw:
        haystack = normalize_search_text(
            " ".join(
                [
                    item.library_id,
                    item.note or "",
                    ad.title or "",
                    ad.body or "",
                    ad.description or "",
                    ad.page_name or "",
                    " ".join(ad.verified_domains),
                ]
            )
        )
        if norm_kw not in haystack:
            return False
    return True


class FavoritesService:
    """Tenant & owner isolated Saved Ads, Collections, Intelligence & CDN/302 Downloads."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        repository: FavoritesRepositoryProtocol | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        ad_catalog: Mapping[tuple[str, str], LocalSearchAd] | None = None,
        catalog_retention_expires_at: Mapping[tuple[str, str], datetime] | None = None,
        growth_history_service: AdGrowthHistoryService | None = None,
        related_ads_service: RelatedAdsService | None = None,
        campaign_builder_service: CampaignBuilderService | None = None,
        media_download_service: AdMediaDownloadService | None = None,
        benchmarks: BenchmarkRegistry | None = None,
        scoring_config: ScoringAlgorithmConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._repository: FavoritesRepositoryProtocol = (
            repository or InMemoryFavoritesRepository()
        )
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory | None = session_factory
        self._ad_catalog = (
            {(p.strip().casefold(), lid.strip()): ad for (p, lid), ad in ad_catalog.items()}
            if ad_catalog is not None
            else None
        )
        self._catalog_retention = (
            {
                (p.strip().casefold(), lid.strip()): dt
                for (p, lid), dt in catalog_retention_expires_at.items()
            }
            if catalog_retention_expires_at is not None
            else {}
        )
        self.benchmarks = benchmarks or BenchmarkRegistry()
        self.scoring_config = scoring_config or ScoringAlgorithmConfig()
        self._clock = clock or _utc_now
        self.growth_history_service = growth_history_service
        self.related_ads_service = related_ads_service
        self.campaign_builder_service = campaign_builder_service
        self.media_download_service = media_download_service or AdMediaDownloadService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            clock=self._clock,
        )

    # -------------------- Collections --------------------

    async def create_collection(
        self, actor: UserWorkspaceContext, data: FavoriteCollectionCreate
    ) -> FavoriteCollectionSummary:
        if not actor.entitlements.can_manage_collections:
            raise FavoriteEntitlementError()
        max_cols = actor.entitlements.max_collections
        if max_cols is not None:
            current = await self._repository.count_collections_by_owner(
                tenant_id=actor.tenant_id, owner_user_id=actor.user_id
            )
            if current >= max_cols:
                raise FavoriteEntitlementError()

        normalized = normalize_search_text(data.name)
        if not normalized:
            raise FavoriteInvalidInputError()
        now = self._clock().astimezone(UTC)
        record = FavoriteCollectionRecord(
            collection_id=uuid4(),
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            name=data.name.strip(),
            normalized_name=normalized,
            kind=data.kind,
            description=data.description.strip() if data.description else None,
            created_at=now,
            updated_at=now,
        )
        try:
            created = await self._repository.create_collection(record)
        except ValueError:
            raise FavoriteCollectionConflictError() from None
        return _collection_summary(created, item_count=0)

    async def update_collection(
        self,
        actor: UserWorkspaceContext,
        collection_id: UUID,
        data: FavoriteCollectionUpdate,
    ) -> FavoriteCollectionSummary:
        if not actor.entitlements.can_manage_collections:
            raise FavoriteEntitlementError()
        existing = await self._repository.get_collection_for_owner(
            collection_id=collection_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )
        if existing is None:
            raise FavoriteCollectionNotFoundError()

        new_name = data.name.strip() if data.name is not None else existing.name
        new_norm = normalize_search_text(new_name)
        if not new_norm:
            raise FavoriteInvalidInputError()
        now = self._clock().astimezone(UTC)
        updated_record = existing.model_copy(
            update={
                "name": new_name,
                "normalized_name": new_norm,
                "kind": data.kind if data.kind is not None else existing.kind,
                "description": (
                    data.description.strip()
                    if data.description is not None
                    else existing.description
                ),
                "updated_at": now,
            }
        )
        try:
            saved = await self._repository.update_collection_for_owner(updated_record)
        except ValueError:
            raise FavoriteCollectionConflictError() from None
        except KeyError:
            raise FavoriteCollectionNotFoundError() from None

        favorites = await self._repository.list_favorites_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        count = sum(1 for fav in favorites if collection_id in fav.collection_ids)
        return _collection_summary(saved, item_count=count)

    async def delete_collection(
        self, actor: UserWorkspaceContext, collection_id: UUID
    ) -> bool:
        if not actor.entitlements.can_manage_collections:
            raise FavoriteEntitlementError()
        return await self._repository.delete_collection_for_owner(
            collection_id=collection_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )

    async def list_collections(
        self,
        actor: UserWorkspaceContext,
        *,
        limit: int = 50,
        cursor: str | None = None,
    ) -> FavoriteCollectionPage:
        if not 1 <= limit <= 100:
            raise FavoriteInvalidInputError()
        fp = stable_fingerprint(
            {"tenant_id": str(actor.tenant_id), "user_id": str(actor.user_id)}
        )
        cursor_id: str | None = None
        if cursor is not None:
            payload = decode_keyset_cursor(
                cursor,
                prefix="favcol.v1.",
                expected_fingerprint=fp,
                error_cls=FavoriteInvalidInputError,
            )
            cursor_id = str(payload["id"])

        cols = list(
            await self._repository.list_collections_for_owner(
                tenant_id=actor.tenant_id, owner_user_id=actor.user_id
            )
        )
        favorites = await self._repository.list_favorites_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        counts: Counter[UUID] = Counter()
        for fav in favorites:
            for cid in fav.collection_ids:
                counts[cid] += 1

        cols.sort(key=lambda c: (c.normalized_name, str(c.collection_id)))
        if cursor_id is not None:
            cutoff_pair: tuple[str, str] | None = None
            for c in cols:
                if str(c.collection_id) == cursor_id:
                    cutoff_pair = (c.normalized_name, str(c.collection_id))
                    break
            if cutoff_pair is not None:
                cols = [c for c in cols if (c.normalized_name, str(c.collection_id)) > cutoff_pair]

        has_more = len(cols) > limit
        page_cols = cols[:limit]
        next_cursor = None
        if has_more and page_cols:
            next_cursor = encode_keyset_cursor(
                "favcol.v1.", {"fp": fp, "id": str(page_cols[-1].collection_id)}
            )
        return FavoriteCollectionPage(
            items=tuple(
                _collection_summary(c, item_count=counts.get(c.collection_id, 0))
                for c in page_cols
            ),
            returned_count=len(page_cols),
            has_more=has_more,
            next_cursor=next_cursor,
        )

    # -------------------- Favorites CRUD --------------------

    async def save_favorite(
        self, actor: UserWorkspaceContext, data: SaveFavoriteInput
    ) -> SaveFavoriteResult:
        """Save an advertisement idempotently using canonical `(platform, library_id)`."""
        if not actor.entitlements.can_save_favorites:
            raise FavoriteEntitlementError()
        await self._verify_owned_collections(actor, data.collection_ids)

        existing = await self._repository.get_favorite_by_identity(
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            platform=data.platform,
            library_id=data.library_id,
        )
        now = self._clock().astimezone(UTC)
        if existing is not None:
            merged_collections = tuple(
                dict.fromkeys([*existing.collection_ids, *data.collection_ids])
            )
            cleaned_note = data.note.strip() if data.note and data.note.strip() else None
            if merged_collections != existing.collection_ids or (
                cleaned_note is not None and cleaned_note != existing.note
            ):
                updated = existing.model_copy(
                    update={
                        "collection_ids": merged_collections,
                        "note": cleaned_note if cleaned_note is not None else existing.note,
                        "updated_at": now,
                    }
                )
                existing = await self._repository.update_favorite_for_owner(updated)
            hydrated = await self._hydrate_records([existing])
            return SaveFavoriteResult(item=hydrated[0], created=False)

        max_favs = actor.entitlements.max_saved_favorites
        if max_favs is not None:
            count = await self._repository.count_favorites_by_owner(
                tenant_id=actor.tenant_id, owner_user_id=actor.user_id
            )
            if count >= max_favs:
                raise FavoriteEntitlementError()

        record = FavoriteAdvertisementRecord(
            favorite_id=uuid4(),
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            advertisement_id=data.advertisement_id,
            platform=data.platform,
            library_id=data.library_id,
            collection_ids=data.collection_ids,
            note=data.note.strip() if data.note and data.note.strip() else None,
            created_at=now,
            updated_at=now,
        )
        saved, created = await self._repository.save_favorite(record)
        hydrated = await self._hydrate_records([saved])
        return SaveFavoriteResult(item=hydrated[0], created=created)

    async def remove_favorite(
        self, actor: UserWorkspaceContext, favorite_id: UUID
    ) -> bool:
        return await self._repository.delete_favorite_for_owner(
            favorite_id=favorite_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )

    async def remove_by_identity(
        self,
        actor: UserWorkspaceContext,
        *,
        platform: str = "meta",
        library_id: str,
    ) -> bool:
        if not library_id or not library_id.strip():
            raise FavoriteInvalidInputError()
        return await self._repository.delete_favorite_by_identity(
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            platform=platform,
            library_id=library_id,
        )

    async def update_note(
        self, actor: UserWorkspaceContext, favorite_id: UUID, note: str | None
    ) -> HydratedFavoriteItem:
        if not actor.entitlements.can_save_favorites:
            raise FavoriteEntitlementError()
        existing = await self._repository.get_favorite_for_owner(
            favorite_id=favorite_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )
        if existing is None:
            raise FavoriteNotFoundError()
        cleaned = note.strip() if note and note.strip() else None
        if cleaned is not None and len(cleaned) > 2000:
            raise FavoriteInvalidInputError()
        updated = existing.model_copy(
            update={"note": cleaned, "updated_at": self._clock().astimezone(UTC)}
        )
        saved = await self._repository.update_favorite_for_owner(updated)
        return (await self._hydrate_records([saved]))[0]

    async def set_collections(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        collection_ids: Sequence[UUID],
    ) -> HydratedFavoriteItem:
        if not actor.entitlements.can_manage_collections:
            raise FavoriteEntitlementError()
        await self._verify_owned_collections(actor, collection_ids)
        existing = await self._repository.get_favorite_for_owner(
            favorite_id=favorite_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )
        if existing is None:
            raise FavoriteNotFoundError()
        updated = existing.model_copy(
            update={
                "collection_ids": tuple(dict.fromkeys(collection_ids)),
                "updated_at": self._clock().astimezone(UTC),
            }
        )
        saved = await self._repository.update_favorite_for_owner(updated)
        return (await self._hydrate_records([saved]))[0]

    # -------------------- Search, Filter, Sort & Keyset Pagination --------------------

    async def list_favorites(
        self,
        actor: UserWorkspaceContext,
        query: FavoritesQuery | None = None,
        *,
        estimation_context: MetricComparisonContext | None = None,
        download_actor: MediaDownloadActorContext | None = None,
    ) -> FavoritesPage:
        """List, search, filter, sort, and keyset-paginate Favorites with O(1) hydration."""
        effective = query or FavoritesQuery()
        fp = _favorites_fingerprint(actor, effective)
        cursor_tuple: tuple[bool, int | float | Decimal, str] | None = None
        if effective.cursor is not None:
            payload = decode_favorite_cursor(effective.cursor, fp)
            try:
                is_null = bool(payload["n"])
                raw_val = payload.get("v")
                val_type = payload.get("vt")
                parsed_val: int | float | Decimal
                if is_null or raw_val is None:
                    parsed_val = 0
                elif val_type == "decimal":
                    parsed_val = Decimal(str(raw_val))
                elif val_type == "float":
                    parsed_val = float(raw_val)
                else:
                    parsed_val = int(raw_val)
                cursor_tuple = (is_null, parsed_val, str(payload["id"]))
            except (KeyError, ValueError, TypeError):
                raise FavoriteInvalidInputError() from None

        records = list(
            await self._repository.list_favorites_for_owner(
                tenant_id=actor.tenant_id, owner_user_id=actor.user_id
            )
        )
        if effective.collection_id is not None:
            records = [r for r in records if effective.collection_id in r.collection_ids]
        if not records:
            return FavoritesPage(items=(), returned_count=0, has_more=False)

        hydrated = await self._hydrate_records(
            records,
            estimation_context=estimation_context,
            download_actor=download_actor,
        )
        matching = [item for item in hydrated if _matches_query(item, effective)]
        matching.sort(
            key=lambda item: _favorite_sort_key(
                item,
                sort_by=effective.sort_by,
                sort_direction=effective.sort_direction,
            )
        )
        if cursor_tuple is not None:
            matching = [
                item
                for item in matching
                if _favorite_sort_key(
                    item,
                    sort_by=effective.sort_by,
                    sort_direction=effective.sort_direction,
                )
                > cursor_tuple
            ]

        has_more = len(matching) > effective.page_size
        page_items = matching[: effective.page_size]
        next_cursor = None
        if has_more and page_items:
            last = page_items[-1]
            is_null, key_val, key_id = _favorite_sort_key(
                last,
                sort_by=effective.sort_by,
                sort_direction=effective.sort_direction,
            )
            if isinstance(key_val, Decimal):
                val_type, serialized_val = "decimal", str(key_val)
            elif isinstance(key_val, float):
                val_type, serialized_val = "float", repr(key_val)
            else:
                val_type, serialized_val = "int", str(key_val)
            next_cursor = encode_keyset_cursor(
                "fav.v1.",
                {"fp": fp, "n": is_null, "vt": val_type, "v": serialized_val, "id": key_id},
            )
        return FavoritesPage(
            items=tuple(page_items),
            returned_count=len(page_items),
            has_more=has_more,
            next_cursor=next_cursor,
        )

    # -------------------- Saved ADS Intelligence & Download --------------------

    async def get_saved_ad_detail(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        estimation_context: MetricComparisonContext | None = None,
        download_actor: MediaDownloadActorContext | None = None,
    ) -> HydratedFavoriteItem:
        item = await self._require_active_favorite(
            actor,
            favorite_id,
            estimation_context=estimation_context,
            download_actor=download_actor,
        )
        return item

    async def get_saved_ad_growth_history(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        window: HistoryWindowPreset = "30d",
    ) -> AdvertisementHistory:
        if self.growth_history_service is None:
            raise FavoriteInvalidInputError()
        item = await self._require_active_favorite(actor, favorite_id)
        return await self.growth_history_service.get_advertisement_history(
            advertisement_id=item.advertisement_id,
            platform=item.platform,
            library_id=item.library_id,
            window=window,
        )

    async def get_saved_ad_related(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        by: Literal["fanpage", "domain", "creative_group"] = "fanpage",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> RelatedAdsPage:
        if self.related_ads_service is None:
            raise FavoriteInvalidInputError()
        item = await self._require_active_favorite(actor, favorite_id)
        assert item.ad is not None
        if by == "fanpage":
            return await self.related_ads_service.related_by_fanpage(
                page_id=item.ad.page_id,
                platform=item.platform,
                advertisement_id=item.advertisement_id,
                page_size=page_size,
                cursor=cursor,
            )
        if by == "domain":
            if not item.ad.verified_domains:
                raise FavoriteInvalidInputError()
            return await self.related_ads_service.related_by_domain(
                domain=item.ad.verified_domains[0],
                exclude_advertisement_id=item.advertisement_id,
                page_size=page_size,
                cursor=cursor,
            )
        if item.ad.creative_group_id is None:
            raise FavoriteInvalidInputError()
        return await self.related_ads_service.related_by_creative_group(
            creative_group_id=item.ad.creative_group_id,
            exclude_advertisement_id=item.advertisement_id,
            page_size=page_size,
            cursor=cursor,
        )

    async def build_campaign_from_favorite(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        plan_input: CampaignPlanInput | None = None,
        objective: Literal["reach", "traffic", "messages"] = "traffic",
        target_metric: BudgetPlanGoalMetric | None = None,
        target_results: int | None = None,
        total_budget: Decimal | None = None,
        currency: str = "USD",
        country_code: str = "VN",
        duration_days: int = 14,
    ) -> CampaignPlan:
        if self.campaign_builder_service is None:
            raise FavoriteInvalidInputError()
        item = await self._require_active_favorite(actor, favorite_id)
        assert item.ad is not None
        if plan_input is None:
            budget_mode: Literal["results_to_budget", "budget_to_results"] = (
                "budget_to_results"
                if total_budget is not None and target_results is None
                else "results_to_budget"
            )
            effective_input = CampaignPlanInput(
                objective=objective,
                budget_mode=budget_mode,
                target_metric=target_metric,
                target_results=target_results,
                total_budget=total_budget,
                currency=currency,
                country_code=country_code,
                campaign_duration_days=duration_days,
            )
        else:
            effective_input = plan_input
        if item.advertisement_id is not None and self._session_factory is not None:
            return await self.campaign_builder_service.build_from_advertisement_id(
                advertisement_id=item.advertisement_id,
                platform=item.platform,
                library_id=item.library_id,
                plan_input=effective_input,
            )
        return self.campaign_builder_service.build_from_ad(
            ad=item.ad, plan_input=effective_input
        )

    async def inspect_saved_ad_downloads(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        download_actor: MediaDownloadActorContext | None = None,
    ) -> AdDownloadCapabilities:
        item = await self._require_active_favorite(actor, favorite_id)
        assert item.ad is not None
        return self.media_download_service.inspect_ad_capabilities(
            item.ad,
            actor=download_actor,
            country_code=item.ad.country_code,
        )

    async def resolve_saved_ad_download(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        request: MediaDownloadRequest,
        download_actor: MediaDownloadActorContext,
        live_refresh_permitted: bool = False,
    ) -> MediaDownloadResolution:
        """Resolve DIRECT_CDN_DOWNLOAD or HTTP_302_REDIRECT from Saved Ads via TASK 04.4."""
        if request.delivery_method not in {"DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"}:
            raise FavoriteInvalidInputError()
        item = await self._require_active_favorite(actor, favorite_id)
        assert item.ad is not None
        favorites_request = request.model_copy(update={"source_surface": "favorites"})
        return await self.media_download_service.resolve_download(
            item.ad,
            favorites_request,
            actor=download_actor,
            country_code=item.ad.country_code,
            live_refresh_permitted=live_refresh_permitted,
        )

    # -------------------- Internal Helpers --------------------

    async def _verify_owned_collections(
        self, actor: UserWorkspaceContext, collection_ids: Sequence[UUID]
    ) -> None:
        if not collection_ids:
            return
        for cid in dict.fromkeys(collection_ids):
            col = await self._repository.get_collection_for_owner(
                collection_id=cid,
                tenant_id=actor.tenant_id,
                owner_user_id=actor.user_id,
            )
            if col is None:
                raise FavoriteCollectionNotFoundError()

    async def _require_active_favorite(
        self,
        actor: UserWorkspaceContext,
        favorite_id: UUID,
        *,
        estimation_context: MetricComparisonContext | None = None,
        download_actor: MediaDownloadActorContext | None = None,
    ) -> HydratedFavoriteItem:
        record = await self._repository.get_favorite_for_owner(
            favorite_id=favorite_id,
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
        )
        if record is None:
            raise FavoriteNotFoundError()
        hydrated = (
            await self._hydrate_records(
                [record],
                estimation_context=estimation_context,
                download_actor=download_actor,
            )
        )[0]
        if hydrated.is_revoked_or_expired or hydrated.ad is None:
            raise SavedAdSourceUnavailableError()
        return hydrated

    async def _hydrate_records(
        self,
        records: Sequence[FavoriteAdvertisementRecord],
        *,
        estimation_context: MetricComparisonContext | None = None,
        download_actor: MediaDownloadActorContext | None = None,
    ) -> list[HydratedFavoriteItem]:
        now = self._clock().astimezone(UTC)
        if self._session_factory is not None:
            return await self._hydrate_from_postgres(
                records,
                now=now,
                estimation_context=estimation_context,
                download_actor=download_actor,
            )
        return self._hydrate_from_catalog(
            records,
            now=now,
            download_actor=download_actor,
        )

    async def _hydrate_from_postgres(
        self,
        records: Sequence[FavoriteAdvertisementRecord],
        *,
        now: datetime,
        estimation_context: MetricComparisonContext | None,
        download_actor: MediaDownloadActorContext | None,
    ) -> list[HydratedFavoriteItem]:
        assert self._session_factory is not None
        permitted = self.policy_registry.storable_providers()
        allowed_countries = self.policy_registry.allowed_countries_by_provider()
        query = LocalSearchQuery(
            filters=LocalSearchFilters(estimation_context=estimation_context)
        )
        by_id: dict[UUID, LocalAdSearchRow] = {}
        by_pair: dict[tuple[str, str], LocalAdSearchRow] = {}

        if permitted:
            try:
                async with asyncio.timeout(self.settings.search_db_query_timeout + 1):
                    async with self._session_factory() as session:
                        repo = FavoriteAdHydrationRepository(session)
                        for idx in range(0, len(records), MAX_HYDRATE_BATCH):
                            chunk = records[idx : idx + MAX_HYDRATE_BATCH]
                            ad_ids = [
                                rec.advertisement_id
                                for rec in chunk
                                if rec.advertisement_id is not None
                            ]
                            pairs = [
                                (rec.platform, rec.library_id)
                                for rec in chunk
                                if rec.advertisement_id is None
                            ]
                            rows = await repo.hydrate_authorized_ads(
                                advertisement_ids=ad_ids,
                                platform_library_pairs=pairs,
                                permitted_providers=permitted,
                                provider_allowed_countries=allowed_countries,
                                evaluated_at=now,
                                analytics_benchmark_fingerprint=self.benchmarks.fingerprint,
                                scoring_algorithm_version=self.scoring_config.algorithm_version,
                                scoring_config_version=self.scoring_config.config_version,
                                running_days_freshness_seconds=self.settings.local_search_freshness_seconds,
                                query_timeout_ms=self.settings.search_db_query_timeout * 1000,
                            )
                            for row in rows:
                                by_id[row.id] = row
                                by_pair[(row.platform, row.library_id)] = row
            except TimeoutError:
                raise DatabaseError() from None
            except SQLAlchemyError:
                raise DatabaseError() from None

        hydrated: list[HydratedFavoriteItem] = []
        for rec in records:
            matched_row: LocalAdSearchRow | None = None
            if rec.advertisement_id is not None:
                matched_row = by_id.get(rec.advertisement_id)
            if matched_row is None:
                matched_row = by_pair.get((rec.platform, rec.library_id))
            if matched_row is None:
                hydrated.append(self._revoked_item(rec))
                continue
            local_ad = row_to_local_search_ad(
                matched_row,
                policy_registry=self.policy_registry,
                query=query,
                benchmarks=self.benchmarks,
                status_freshness_seconds=self.settings.local_search_freshness_seconds,
            )
            dl_caps = self.media_download_service.inspect_ad_capabilities(
                local_ad, actor=download_actor, country_code=local_ad.country_code
            )
            hydrated.append(
                HydratedFavoriteItem(
                    favorite_id=rec.favorite_id,
                    advertisement_id=matched_row.id,
                    platform=rec.platform,
                    library_id=rec.library_id,
                    collection_ids=rec.collection_ids,
                    note=rec.note,
                    created_at=rec.created_at,
                    updated_at=rec.updated_at,
                    is_revoked_or_expired=False,
                    ad=local_ad,
                    download_capabilities=dl_caps,
                )
            )
        return hydrated

    def _hydrate_from_catalog(
        self,
        records: Sequence[FavoriteAdvertisementRecord],
        *,
        now: datetime,
        download_actor: MediaDownloadActorContext | None,
    ) -> list[HydratedFavoriteItem]:
        catalog = self._ad_catalog or {}
        hydrated: list[HydratedFavoriteItem] = []
        for rec in records:
            ad = catalog.get((rec.platform, rec.library_id))
            if ad is None or not self._is_catalog_ad_authorized(ad, now=now):
                hydrated.append(self._revoked_item(rec))
                continue
            dl_caps = self.media_download_service.inspect_ad_capabilities(
                ad, actor=download_actor, country_code=ad.country_code
            )
            hydrated.append(
                HydratedFavoriteItem(
                    favorite_id=rec.favorite_id,
                    advertisement_id=rec.advertisement_id,
                    platform=rec.platform,
                    library_id=rec.library_id,
                    collection_ids=rec.collection_ids,
                    note=rec.note,
                    created_at=rec.created_at,
                    updated_at=rec.updated_at,
                    is_revoked_or_expired=False,
                    ad=ad,
                    download_capabilities=dl_caps,
                )
            )
        return hydrated

    def _is_catalog_ad_authorized(self, ad: LocalSearchAd, *, now: datetime) -> bool:
        providers = ad.providers or [ad.provider]
        if not providers:
            return False
        for provider in providers:
            policy = self.policy_registry.get(provider)
            if policy.storage_right != "storable":
                return False
            if (
                ad.country_code is not None
                and policy.allowed_countries is not None
                and ad.country_code.upper() not in policy.allowed_countries
            ):
                return False
        expires_at = self._catalog_retention.get((ad.platform.casefold(), ad.library_id))
        return not (expires_at is not None and expires_at.astimezone(UTC) <= now)

    @staticmethod
    def _revoked_item(rec: FavoriteAdvertisementRecord) -> HydratedFavoriteItem:
        return HydratedFavoriteItem(
            favorite_id=rec.favorite_id,
            advertisement_id=rec.advertisement_id,
            platform=rec.platform,
            library_id=rec.library_id,
            collection_ids=rec.collection_ids,
            note=rec.note,
            created_at=rec.created_at,
            updated_at=rec.updated_at,
            is_revoked_or_expired=True,
            redaction_reason="source_revoked_or_expired",
            ad=None,
            download_capabilities=None,
        )
