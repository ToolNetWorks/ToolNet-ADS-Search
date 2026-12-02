"""Authenticated Local Search, Discovery, and Winning Product API routes (TASK 15)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_actor_entitlements,
    get_current_actor,
    get_library_service,
    get_local_search_service,
    get_statistics_service,
    get_winning_product_service,
)
from backend.app.core.exceptions import PermissionDeniedError
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.discovery import (
    AdsLibraryService,
    AdsLibraryStatisticsService,
    WinningProductPage,
    WinningProductService,
)
from backend.app.services.discovery.schemas import (
    LibraryQuery,
    LibraryResponse,
    LibraryStatistics,
    LibraryTab,
    StatisticsRequest,
)
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalFirstSearchResponse,
    LocalSearchQuery,
    LocalSortDirection,
    LocalSortField,
)

search_router = APIRouter(prefix="/search", tags=["search"])
discovery_router = APIRouter(prefix="/discovery", tags=["discovery"])

_ADVANCED_FILTER_FIELDS = (
    "burst_index_min",
    "scaling_score_min",
    "estimated_spend_min",
    "estimated_spend_max",
    "estimated_reach_min",
    "estimated_reach_max",
    "duplicate_count_min",
    "similar_creative_count_min",
    "creative_group_id",
)


def _enforce_advanced_filter_entitlement(
    query: LocalSearchQuery, entitlements: ActorEntitlementBundle
) -> None:
    if entitlements.can_use_advanced_filters:
        return
    for field_name in _ADVANCED_FILTER_FIELDS:
        if getattr(query.filters, field_name) is not None:
            raise PermissionDeniedError()


@search_router.post("/local", response_model=LocalFirstSearchResponse)
async def execute_local_search(
    query: LocalSearchQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> LocalFirstSearchResponse:
    """Execute strict local-only PostgreSQL search with zero Gateway or AI calls."""
    _ = actor
    _enforce_advanced_filter_entitlement(query, entitlements)
    return await service.search(query, execution_mode="local_only")


@discovery_router.get("/library", response_model=LibraryResponse)
async def browse_ads_library(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[AdsLibraryService, Depends(get_library_service)],
    tab: LibraryTab = "all",
    keyword: str | None = None,
    sort_by: LocalSortField | None = None,
    sort_direction: LocalSortDirection = "desc",
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> LibraryResponse:
    _ = (actor, entitlements)
    request = LibraryQuery(
        tab=tab,
        keyword=keyword,
        sort_by=sort_by,
        sort_direction=sort_direction,
        page_size=page_size,
        cursor=cursor,
    )
    return await service.browse(request)


@discovery_router.post("/library", response_model=LibraryResponse)
async def browse_ads_library_filtered(
    request: LibraryQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[AdsLibraryService, Depends(get_library_service)],
) -> LibraryResponse:
    _ = actor
    if not entitlements.can_use_advanced_filters:
        for field_name in _ADVANCED_FILTER_FIELDS:
            if getattr(request.filters, field_name) is not None:
                raise PermissionDeniedError()
    return await service.browse(request)


@discovery_router.get("/statistics", response_model=LibraryStatistics)
async def get_library_statistics(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[AdsLibraryStatisticsService, Depends(get_statistics_service)],
) -> LibraryStatistics:
    _ = actor
    return await service.get_statistics(StatisticsRequest())


@discovery_router.post("/winning-products", response_model=WinningProductPage)
async def discover_winning_products(
    query: LocalSearchQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[WinningProductService, Depends(get_winning_product_service)],
    limit: int = Query(default=50, ge=1, le=100),
) -> WinningProductPage:
    _ = actor
    _enforce_advanced_filter_entitlement(query, entitlements)
    return await service.discover(query, limit=limit)
