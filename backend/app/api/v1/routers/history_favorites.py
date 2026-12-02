"""Authenticated Search History & Favorites routes (TASK 14/15)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_actor_entitlements,
    get_current_actor,
    get_favorites_service,
    get_history_service,
    get_local_search_service,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.history_favorites import (
    HistoryExecutionStatus,
    HistorySearchType,
)
from backend.app.services.analytics.history.schemas import (
    AdvertisementHistory,
    HistoryWindowPreset,
)
from backend.app.services.analytics.schemas import RelatedAdsPage
from backend.app.services.campaign.schemas import CampaignPlan, CampaignPlanInput
from backend.app.services.history_favorites import (
    FavoriteCollectionCreate,
    FavoriteCollectionPage,
    FavoriteCollectionSummary,
    FavoriteCollectionUpdate,
    FavoritesPage,
    FavoritesQuery,
    FavoritesService,
    HistoryRerunResult,
    HydratedFavoriteItem,
    RecordSearchHistoryInput,
    SaveFavoriteInput,
    SaveFavoriteResult,
    SearchHistoryItem,
    SearchHistoryPage,
    SearchHistoryQuery,
    SearchHistoryService,
)
from backend.app.services.media.downloads.schemas import (
    AdDownloadCapabilities,
    MediaDownloadRequest,
    MediaDownloadResolution,
)
from backend.app.services.search.local import LocalSearchService

history_router = APIRouter(prefix="/history", tags=["history"])
favorites_router = APIRouter(prefix="/favorites", tags=["favorites"])


class DeleteResultResponse(BaseModel):
    deleted: bool


class ClearHistoryResponse(BaseModel):
    deleted_count: int


class UpdateNoteRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    note: str | None = None


class SetCollectionsRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    collection_ids: tuple[UUID, ...] = ()


# -------------------- Search History --------------------


@history_router.get("", response_model=SearchHistoryPage)
async def list_search_history(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[SearchHistoryService, Depends(get_history_service)],
    keyword: str | None = None,
    search_type: HistorySearchType | None = None,
    status: HistoryExecutionStatus | None = None,
    publisher_platform: str | None = None,
    searched_from: datetime | None = None,
    searched_to: datetime | None = None,
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> SearchHistoryPage:
    query = SearchHistoryQuery(
        keyword=keyword,
        search_type=search_type,
        status=status,
        publisher_platform=publisher_platform,
        searched_from=searched_from,
        searched_to=searched_to,
        page_size=page_size,
        cursor=cursor,
    )
    return await service.list_history(
        actor.to_workspace_context(entitlements.history_favorites), query
    )


@history_router.post("", response_model=SearchHistoryItem, status_code=201)
async def record_search_history(
    payload: RecordSearchHistoryInput,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[SearchHistoryService, Depends(get_history_service)],
) -> SearchHistoryItem:
    return await service.record_search(
        actor.to_workspace_context(entitlements.history_favorites), payload
    )


@history_router.post("/{history_id}/rerun", response_model=HistoryRerunResult)
async def rerun_history_entry(
    history_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[SearchHistoryService, Depends(get_history_service)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> HistoryRerunResult:
    return await service.rerun_entry(
        actor.to_workspace_context(entitlements.history_favorites),
        history_id,
        local_search_service=local_search,
    )


@history_router.delete("/{history_id}", response_model=DeleteResultResponse)
async def delete_history_entry(
    history_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[SearchHistoryService, Depends(get_history_service)],
) -> DeleteResultResponse:
    return DeleteResultResponse(
        deleted=await service.delete_entry(
            actor.to_workspace_context(entitlements.history_favorites), history_id
        )
    )


@history_router.delete("", response_model=ClearHistoryResponse)
async def clear_search_history(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[SearchHistoryService, Depends(get_history_service)],
) -> ClearHistoryResponse:
    count = await service.clear_history(
        actor.to_workspace_context(entitlements.history_favorites)
    )
    return ClearHistoryResponse(deleted_count=count)


# -------------------- Favorites & Collections --------------------


@favorites_router.get("/collections", response_model=FavoriteCollectionPage)
async def list_collections(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
) -> FavoriteCollectionPage:
    return await service.list_collections(
        actor.to_workspace_context(entitlements.history_favorites),
        limit=limit,
        cursor=cursor,
    )


@favorites_router.post("/collections", response_model=FavoriteCollectionSummary, status_code=201)
async def create_collection(
    payload: FavoriteCollectionCreate,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> FavoriteCollectionSummary:
    return await service.create_collection(
        actor.to_workspace_context(entitlements.history_favorites), payload
    )


@favorites_router.patch("/collections/{collection_id}", response_model=FavoriteCollectionSummary)
async def update_collection(
    collection_id: UUID,
    payload: FavoriteCollectionUpdate,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> FavoriteCollectionSummary:
    return await service.update_collection(
        actor.to_workspace_context(entitlements.history_favorites), collection_id, payload
    )


@favorites_router.delete("/collections/{collection_id}", response_model=DeleteResultResponse)
async def delete_collection(
    collection_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> DeleteResultResponse:
    return DeleteResultResponse(
        deleted=await service.delete_collection(
            actor.to_workspace_context(entitlements.history_favorites), collection_id
        )
    )


@favorites_router.post("", response_model=SaveFavoriteResult)
async def save_favorite(
    payload: SaveFavoriteInput,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> SaveFavoriteResult:
    return await service.save_favorite(
        actor.to_workspace_context(entitlements.history_favorites), payload
    )


@favorites_router.post("/search", response_model=FavoritesPage)
async def list_favorites(
    query: FavoritesQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> FavoritesPage:
    return await service.list_favorites(
        actor.to_workspace_context(entitlements.history_favorites),
        query,
        download_actor=actor.to_media_download_actor(entitlements.media_download),
    )


@favorites_router.get("", response_model=FavoritesPage)
async def list_favorites_get(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    collection_id: UUID | None = None,
    keyword: str | None = None,
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> FavoritesPage:
    return await service.list_favorites(
        actor.to_workspace_context(entitlements.history_favorites),
        FavoritesQuery(
            collection_id=collection_id,
            keyword=keyword,
            page_size=page_size,
            cursor=cursor,
        ),
        download_actor=actor.to_media_download_actor(entitlements.media_download),
    )


@favorites_router.get("/{favorite_id}", response_model=HydratedFavoriteItem)
async def get_favorite_detail(
    favorite_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> HydratedFavoriteItem:
    return await service.get_saved_ad_detail(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        download_actor=actor.to_media_download_actor(entitlements.media_download),
    )


@favorites_router.patch("/{favorite_id}/note", response_model=HydratedFavoriteItem)
async def update_favorite_note(
    favorite_id: UUID,
    payload: UpdateNoteRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> HydratedFavoriteItem:
    return await service.update_note(
        actor.to_workspace_context(entitlements.history_favorites), favorite_id, payload.note
    )


@favorites_router.put("/{favorite_id}/collections", response_model=HydratedFavoriteItem)
async def set_favorite_collections(
    favorite_id: UUID,
    payload: SetCollectionsRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> HydratedFavoriteItem:
    return await service.set_collections(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        payload.collection_ids,
    )


@favorites_router.delete("/{favorite_id}", response_model=DeleteResultResponse)
async def remove_favorite(
    favorite_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> DeleteResultResponse:
    return DeleteResultResponse(
        deleted=await service.remove_favorite(
            actor.to_workspace_context(entitlements.history_favorites), favorite_id
        )
    )


@favorites_router.get("/{favorite_id}/history", response_model=AdvertisementHistory)
async def get_favorite_growth_history(
    favorite_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    window: HistoryWindowPreset = "30d",
) -> AdvertisementHistory:
    return await service.get_saved_ad_growth_history(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        window=window,
    )


@favorites_router.get("/{favorite_id}/related", response_model=RelatedAdsPage)
async def get_favorite_related_ads(
    favorite_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    by: Literal["fanpage", "domain", "creative_group"] = "fanpage",
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> RelatedAdsPage:
    return await service.get_saved_ad_related(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        by=by,
        page_size=page_size,
        cursor=cursor,
    )


@favorites_router.post("/{favorite_id}/campaign-plan", response_model=CampaignPlan)
async def build_campaign_from_favorite(
    favorite_id: UUID,
    payload: CampaignPlanInput,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> CampaignPlan:
    return await service.build_campaign_from_favorite(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        plan_input=payload,
    )


@favorites_router.get("/{favorite_id}/download-capabilities", response_model=AdDownloadCapabilities)
async def inspect_favorite_downloads(
    favorite_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> AdDownloadCapabilities:
    return await service.inspect_saved_ad_downloads(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        download_actor=actor.to_media_download_actor(entitlements.media_download),
    )


@favorites_router.post("/{favorite_id}/download", response_model=MediaDownloadResolution)
async def resolve_favorite_download(
    favorite_id: UUID,
    payload: MediaDownloadRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
) -> MediaDownloadResolution:
    return await service.resolve_saved_ad_download(
        actor.to_workspace_context(entitlements.history_favorites),
        favorite_id,
        request=payload,
        download_actor=actor.to_media_download_actor(entitlements.media_download),
        live_refresh_permitted=False,
    )
