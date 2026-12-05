"""Authenticated ADS Intelligence, Domain/Fanpage, Growth & Related Ads routes (TASK 15)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_active_benchmark_registry,
    get_actor_entitlements,
    get_app_settings,
    get_current_actor,
    get_domain_analyzer_service,
    get_fanpage_analyzer_service,
    get_growth_history_service,
    get_related_ads_service,
    get_source_policy_registry,
    load_authorized_stored_ad,
)
from backend.app.core.config import Settings
from backend.app.core.exceptions import PermissionDeniedError
from backend.app.schemas.analytics import (
    AdAnalytics,
    DeliveryAssumptions,
    PredictivePerformance,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.analytics.domain import DomainAnalyzerService
from backend.app.services.analytics.domain.schemas import (
    DomainAnalysisResult,
    DomainSearchPage,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.predictive import project_delivery
from backend.app.services.analytics.estimation.simulator import (
    AdSimulationRequest,
    simulate_ad_analytics,
)
from backend.app.services.analytics.fanpage import FanpageAnalyzerService
from backend.app.services.analytics.fanpage.schemas import (
    FanpageAnalysisResult,
    FanpageSearchPage,
)
from backend.app.services.analytics.history import AdGrowthHistoryService
from backend.app.services.analytics.history.schemas import (
    AdvertisementHistory,
    CreativeGroupHistory,
    DomainHistory,
    FanpageHistory,
    GrowthOverview,
    HistoryWindowPreset,
)
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.schemas import RelatedAdsPage
from backend.app.services.collector.policy import SourcePolicyRegistry

router = APIRouter(prefix="/analytics", tags=["analytics"])


class DomainAnalyzeRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    domain_or_url: str = Field(min_length=1, max_length=2048)
    scope: Literal["registrable", "hostname"] = "registrable"


class FanpageAnalyzeRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(min_length=1, max_length=512)
    platform: str = "meta"


class RelatedAdsRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    by: Literal["fanpage", "domain", "creative_group"]
    page_id: str | None = None
    domain: str | None = None
    creative_group_id: UUID | None = None
    platform: str = "meta"
    exclude_advertisement_id: UUID | None = None
    page_size: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None


def _require_competitor_analytics(entitlements: ActorEntitlementBundle) -> None:
    if not entitlements.can_use_competitor_analytics:
        raise PermissionDeniedError()


@router.post("/ads/{library_id}/simulate", response_model=AdAnalytics)
async def simulate_stored_ad(
    library_id: str, payload: AdSimulationRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    platform: str = "meta",
) -> AdAnalytics:
    """Use the same authorized stored record as the detail view. No upstream I/O."""
    ad = await load_authorized_stored_ad(platform=platform, library_id=library_id, policies=policies, benchmarks=benchmarks, settings=settings)
    return simulate_ad_analytics(simulation=payload, context=ad.analytics.comparison_context,
                                 benchmarks=benchmarks, calculated_at=datetime.now(UTC),
                                 publisher_platform=ad.publisher_platforms[0] if len(ad.publisher_platforms) == 1 else None)


@router.post("/ads/{library_id}/delivery-scenario", response_model=PredictivePerformance)
async def calculate_delivery_scenario(
    library_id: str, payload: DeliveryAssumptions,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    platform: str = "meta",
) -> PredictivePerformance:
    ad = await load_authorized_stored_ad(platform=platform, library_id=library_id, policies=policies, benchmarks=benchmarks, settings=settings)
    return project_delivery(
        ad, ad.analytics, benchmarks, datetime.now(UTC), overrides=payload,
        status_freshness_seconds=settings.local_search_freshness_seconds,
    )


@router.get("/ads/{advertisement_id}/history", response_model=AdvertisementHistory)
async def get_advertisement_history(
    advertisement_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    window: HistoryWindowPreset = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
) -> AdvertisementHistory:
    _ = actor
    return await service.get_advertisement_history(
        advertisement_id=advertisement_id,
        window=window,
        start_date=start_date,
        end_date=end_date,
    )


@router.get("/creative-groups/{group_id}/history", response_model=CreativeGroupHistory)
async def get_creative_group_history(
    group_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    window: HistoryWindowPreset = "7d",
) -> CreativeGroupHistory:
    _ = actor
    return await service.get_creative_group_history(group_id=group_id, window=window)


@router.post("/domains/analyze", response_model=DomainAnalysisResult)
async def analyze_domain(
    payload: DomainAnalyzeRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[DomainAnalyzerService, Depends(get_domain_analyzer_service)],
) -> DomainAnalysisResult:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.analyze_domain(payload.domain_or_url, scope=payload.scope)


@router.get("/domains/search", response_model=DomainSearchPage)
async def search_domains(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[DomainAnalyzerService, Depends(get_domain_analyzer_service)],
    query: str | None = None,
    match_mode: Literal["exact", "fuzzy"] = "fuzzy",
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> DomainSearchPage:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.search_domains(
        query, match_mode=match_mode, page_size=page_size, cursor=cursor
    )


@router.post("/domains/history", response_model=DomainHistory)
async def get_domain_history(
    payload: DomainAnalyzeRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    window: HistoryWindowPreset = "7d",
) -> DomainHistory:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.get_domain_history(
        domain_or_url=payload.domain_or_url, scope=payload.scope, window=window
    )


@router.post("/fanpages/analyze", response_model=FanpageAnalysisResult)
async def analyze_fanpage(
    payload: FanpageAnalyzeRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FanpageAnalyzerService, Depends(get_fanpage_analyzer_service)],
) -> FanpageAnalysisResult:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.analyze_fanpage(payload.query, platform=payload.platform)


@router.get("/fanpages/search", response_model=FanpageSearchPage)
async def search_fanpages(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[FanpageAnalyzerService, Depends(get_fanpage_analyzer_service)],
    query: str | None = None,
    platform: str = "meta",
    page_size: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> FanpageSearchPage:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.search_fanpages(
        query, platform=platform, page_size=page_size, cursor=cursor
    )


@router.post("/fanpages/history", response_model=FanpageHistory)
async def get_fanpage_history(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    page_id: str,
    platform: str = "meta",
    window: HistoryWindowPreset = "7d",
) -> FanpageHistory:
    _ = actor
    _require_competitor_analytics(entitlements)
    return await service.get_fanpage_history(
        page_id=page_id, platform=platform, window=window
    )


@router.post("/related", response_model=RelatedAdsPage)
async def get_related_ads(
    payload: RelatedAdsRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[RelatedAdsService, Depends(get_related_ads_service)],
) -> RelatedAdsPage:
    _ = actor
    if payload.by == "fanpage":
        return await service.related_by_fanpage(
            page_id=payload.page_id,
            platform=payload.platform,
            exclude_advertisement_id=payload.exclude_advertisement_id,
            page_size=payload.page_size,
            cursor=payload.cursor,
        )
    if payload.by == "domain":
        return await service.related_by_domain(
            domain=payload.domain,
            exclude_advertisement_id=payload.exclude_advertisement_id,
            page_size=payload.page_size,
            cursor=payload.cursor,
        )
    return await service.related_by_creative_group(
        creative_group_id=payload.creative_group_id,
        exclude_advertisement_id=payload.exclude_advertisement_id,
        page_size=payload.page_size,
        cursor=payload.cursor,
    )


@router.get("/growth-overview", response_model=GrowthOverview)
async def get_growth_overview(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    window: HistoryWindowPreset = "7d",
    platform: str | None = None,
    country: str | None = None,
) -> GrowthOverview:
    _ = actor
    return await service.get_growth_overview(
        window=window, platform=platform, country=country
    )
