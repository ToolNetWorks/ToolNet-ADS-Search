"""Authenticated Local Search, Discovery, and Winning Product API routes (TASK 15)."""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_active_benchmark_registry,
    get_actor_entitlements,
    get_app_settings,
    get_current_actor,
    get_customer_search_service,
    get_discovery_feed_service,
    get_library_service,
    get_local_search_service,
    get_product_matching_service,
    get_product_recognition_service,
    get_source_policy_registry,
    get_statistics_service,
    get_subscription_service,
    get_video_pipeline_service,
    get_video_recognition_service,
    get_winning_product_service,
    load_authorized_stored_ad,
)
from backend.app.core.config import Settings
from backend.app.core.exceptions import PermissionDeniedError
from backend.app.schemas.ads import META_PUBLISHER_PLATFORMS, NormalizedAd
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery import (
    AdsLibraryService,
    AdsLibraryStatisticsService,
    DiscoveryFeedQuery,
    DiscoveryFeedResponse,
    DiscoveryFeedService,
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
from backend.app.services.matching import (
    MatchingResults,
    ProductMatchingService,
    ProductProfile,
)
from backend.app.services.matching.text import normalize_label
from backend.app.services.media.exceptions import (
    VideoTooLargeError,
    VideoValidationError,
)
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.recognition_schemas import VideoProductRecognitionResult
from backend.app.services.media.sources import (
    VideoSearchPipelineResult,
    VideoSearchPipelineService,
)
from backend.app.services.search.customer import (
    CustomerSearchService,
    search_submission_identity,
)
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    AdDetailEnrichmentRequest,
    AdDetailEnrichmentResponse,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    LocalSortDirection,
    LocalSortField,
)
from backend.app.services.subscriptions import (
    DuplicateIdempotencyKeyError,
    SubscriptionService,
)
from backend.app.services.vision import (
    ProductRecognition,
    ProductRecognitionResult,
    ProductRecognitionService,
)
from backend.app.services.vision.exceptions import VisionImageTooLargeError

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


class ImageSearchResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    recognition: ProductRecognitionResult
    local_search: LocalFirstSearchResponse | None = None
    matching: MatchingResults | None = None


class VideoUploadSearchResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    recognition: VideoProductRecognitionResult
    local_search: LocalFirstSearchResponse | None = None
    matching: MatchingResults | None = None


class UrlSearchRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str = Field(min_length=8, max_length=2048)
    country: str = Field(default="VN", pattern=r"^(?:[A-Z]{2}|ALL)$")
    query_index: int = Field(default=0, ge=0, le=10)


def _profile_from_recognition(
    recognition: ProductRecognition, *, origin: str
) -> ProductProfile:
    if normalize_label(recognition.product_name) is None:
        return ProductProfile(
            origin=origin,  # type: ignore[arg-type]
            recognition_confidence=recognition.confidence,
            uncertainties=tuple(recognition.uncertainties),
        )
    return ProductProfile(
        origin=origin,  # type: ignore[arg-type]
        name=recognition.product_name,
        brand=recognition.brand,
        model=recognition.model_name,
        category=recognition.product_category,
        subcategory=recognition.product_subcategory,
        colors=tuple(recognition.colors),
        materials=tuple(recognition.materials),
        features=tuple(recognition.distinguishing_features),
        recognition_confidence=recognition.confidence,
        uncertainties=tuple(recognition.uncertainties),
    )


async def _run_primary_query_and_match(
    *,
    queries: list[SearchQuery],
    profile: ProductProfile,
    local_search: LocalSearchService,
    matcher: ProductMatchingService,
    customer_search: CustomerSearchService | None = None,
    actor: AuthenticatedActor | None = None,
    idempotency_key: str | None = None,
) -> tuple[LocalFirstSearchResponse | None, MatchingResults]:
    if not queries or profile.name is None:
        return None, matcher.match(profile, ())
    local_query = LocalSearchQuery.from_search_query(queries[0])
    local_resp = await local_search.search(
        local_query,
        execution_mode="local_only",
    )
    if (
        isinstance(local_search, LocalSearchService)
        and customer_search is not None
        and actor is not None
        and idempotency_key is not None
        and customer_search.orchestrator.settings.ads_live_requests_enabled
        and customer_search.orchestrator.settings.collector_enabled
    ):
        local_resp = await customer_search.supplement_after_recognition(
            actor,
            query=local_query,
            local_response=local_resp,
            idempotency_key=idempotency_key,
        )
    normalized_ads: list[NormalizedAd] = list(local_resp.items)
    matching = matcher.match_ads(profile, normalized_ads)
    return local_resp, matching


@search_router.get("/platforms", response_model=tuple[str, ...])
async def list_supported_platforms(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
) -> tuple[str, ...]:
    """Return canonical Meta distribution platform identifiers (All-platforms vocabulary)."""
    _ = actor
    return META_PUBLISHER_PLATFORMS


@search_router.get("/ads/detail", response_model=LocalSearchAd)
async def get_authorized_ad_detail(
    library_id: str,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
    platform: str = "meta",
) -> LocalSearchAd:
    """Load one authorized stored ad with full unified 15-metric AdAnalytics contract."""
    _ = actor
    return await load_authorized_stored_ad(
        platform=platform,
        library_id=library_id,
        policies=policies,
        benchmarks=benchmarks,
    )


@search_router.post("/ads/detail/enrich", response_model=AdDetailEnrichmentResponse)
async def enrich_authorized_ad_detail(
    payload: AdDetailEnrichmentRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[CustomerSearchService, Depends(get_customer_search_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> AdDetailEnrichmentResponse:
    """Bounded on-demand Gateway Details/Page enrichment persisted into Neon."""
    return await service.enrich_ad_detail(
        actor,
        library_id=payload.library_id,
        platform=payload.platform,
        source=payload.source,
        idempotency_key=_resolve_idempotency_key(idempotency_key),
    )


def _resolve_idempotency_key(idempotency_key: str | None) -> str:
    cleaned = (idempotency_key or "").strip()
    return cleaned or uuid4().hex


async def _reserve_ai_quota(
    subscriptions: SubscriptionService,
    actor: AuthenticatedActor,
    *,
    operation_kind: Literal["image_recognition", "video_recognition"],
    idempotency_key: str,
) -> None:
    quota_result = await subscriptions.consume_customer_quota(
        actor,
        operation_kind=operation_kind,
        idempotency_key=idempotency_key,
        ai_requests_made=1,
        reject_duplicate=True,
    )
    if getattr(quota_result, "duplicate_replayed", False):
        raise DuplicateIdempotencyKeyError()


@search_router.post("/local", response_model=LocalFirstSearchResponse)
async def execute_local_search(
    query: LocalSearchQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> LocalFirstSearchResponse:
    """Execute strict local-only PostgreSQL search with atomic idempotent quota metering."""
    _enforce_advanced_filter_entitlement(query, entitlements)
    _, submission_key = search_submission_identity(actor, query, _resolve_idempotency_key(idempotency_key))
    reservation = await subscriptions.consume_customer_quota(
        actor,
        reserve_search=True,
        operation_kind="search",
        idempotency_key=f"local:{submission_key}",
        upstream_requests_made=0,
        ai_requests_made=0,
    )
    success = False
    try:
        result = await local_search.search(query, execution_mode="local_only")
        success = True
        return result
    finally:
        if token := getattr(reservation, "reservation_id", None):
            await subscriptions.finish_search(token, success=success)


@search_router.post("/ads", response_model=LocalFirstSearchResponse)
async def execute_customer_search(
    query: LocalSearchQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CustomerSearchService, Depends(get_customer_search_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> LocalFirstSearchResponse:
    """Submit local-first search; Gateway supplementation and ingestion are quota gated."""
    _enforce_advanced_filter_entitlement(query, entitlements)
    return await service.search(
        actor, query, idempotency_key=_resolve_idempotency_key(idempotency_key)
    )


@search_router.post("/image", response_model=ImageSearchResponse)
async def search_by_product_image(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    recognition_service: Annotated[
        ProductRecognitionService, Depends(get_product_recognition_service)
    ],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    customer_search: Annotated[
        CustomerSearchService, Depends(get_customer_search_service)
    ],
    matcher: Annotated[ProductMatchingService, Depends(get_product_matching_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
    file: Annotated[UploadFile, File(...)],
    country: Annotated[str, Form()] = "VN",
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ImageSearchResponse:
    """Bounded image product recognition (TASK 03) + local search + matching (TASK 05)."""
    max_bytes = settings.vision_max_image_bytes
    raw = await file.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise VisionImageTooLargeError()
    resolved_key = _resolve_idempotency_key(idempotency_key)
    if isinstance(recognition_service, ProductRecognitionService):
        prepared = recognition_service.preflight(raw, country=country)
        await _reserve_ai_quota(
            subscriptions,
            actor,
            operation_kind="image_recognition",
            idempotency_key=resolved_key,
        )
        result = await recognition_service.recognize_prepared(prepared, country=country)
    else:
        await _reserve_ai_quota(
            subscriptions,
            actor,
            operation_kind="image_recognition",
            idempotency_key=resolved_key,
        )
        result = await recognition_service.recognize(raw, country=country)
    profile = _profile_from_recognition(result.recognition, origin="image_recognition")
    local_resp, matching = await _run_primary_query_and_match(
        queries=result.search_queries,
        profile=profile,
        local_search=local_search,
        matcher=matcher,
        customer_search=customer_search,
        actor=actor,
        idempotency_key=resolved_key,
    )
    return ImageSearchResponse(
        recognition=result, local_search=local_resp, matching=matching
    )


@search_router.post("/video", response_model=VideoUploadSearchResponse)
async def search_by_product_video(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    video_service: Annotated[
        VideoProductRecognitionService, Depends(get_video_recognition_service)
    ],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    customer_search: Annotated[
        CustomerSearchService, Depends(get_customer_search_service)
    ],
    matcher: Annotated[ProductMatchingService, Depends(get_product_matching_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
    file: Annotated[UploadFile, File(...)],
    country: Annotated[str, Form()] = "VN",
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> VideoUploadSearchResponse:
    """Bounded video upload recognition (TASK 04.1/04.2) + local search + matching."""
    if isinstance(video_service, VideoProductRecognitionService):
        video_service.preflight(country=country)
    max_bytes = settings.video_max_bytes
    temp_path: Path | None = None
    suffix = Path(file.filename or "upload.mp4").suffix.casefold()
    if suffix not in {".mp4", ".mov", ".webm"}:
        suffix = ".mp4"
    resolved_key = _resolve_idempotency_key(idempotency_key)
    try:
        total = 0
        with NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            temp_path = Path(handle.name)
            while True:
                chunk = await file.read(65_536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise VideoTooLargeError()
                handle.write(chunk)
        if total == 0:
            raise VideoValidationError()
        await _reserve_ai_quota(
            subscriptions,
            actor,
            operation_kind="video_recognition",
            idempotency_key=resolved_key,
        )
        result = await video_service.recognize(temp_path, country=country)
    finally:
        await file.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    profile = _profile_from_recognition(result.recognition, origin="video_recognition")
    local_resp, matching = await _run_primary_query_and_match(
        queries=result.search_queries,
        profile=profile,
        local_search=local_search,
        matcher=matcher,
        customer_search=customer_search,
        actor=actor,
        idempotency_key=resolved_key,
    )
    return VideoUploadSearchResponse(
        recognition=result, local_search=local_resp, matching=matching
    )


@search_router.post("/url", response_model=VideoSearchPipelineResult)
async def search_by_video_url(
    payload: UrlSearchRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    pipeline: Annotated[
        VideoSearchPipelineService, Depends(get_video_pipeline_service)
    ],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    customer_search: Annotated[
        CustomerSearchService, Depends(get_customer_search_service)
    ],
    matcher: Annotated[ProductMatchingService, Depends(get_product_matching_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> VideoSearchPipelineResult:
    """Bounded social/video URL pipeline (TASK 04.3) honoring fail-closed flags."""
    if isinstance(pipeline, VideoSearchPipelineService):
        pipeline.preflight_url(
            payload.url, country=payload.country, query_index=payload.query_index
        )
    resolved_key = _resolve_idempotency_key(idempotency_key)
    await _reserve_ai_quota(
        subscriptions,
        actor,
        operation_kind="video_recognition",
        idempotency_key=resolved_key,
    )
    pipeline_result = await pipeline.search_by_url(
        payload.url,
        country=payload.country,
        local_search_service=local_search,
        query_index=payload.query_index,
    )
    if (
        isinstance(local_search, LocalSearchService)
        and pipeline_result.executed_query is not None
        and customer_search.orchestrator.settings.ads_live_requests_enabled
        and customer_search.orchestrator.settings.collector_enabled
        and len(pipeline_result.search_items)
        < customer_search.orchestrator.settings.local_search_min_results
    ):
        derived_query = LocalSearchQuery.from_search_query(pipeline_result.executed_query)
        baseline_resp = await local_search.search(derived_query, execution_mode="local_only")
        enriched = await customer_search.supplement_after_recognition(
            actor,
            query=derived_query,
            local_response=baseline_resp,
            idempotency_key=resolved_key,
        )
        if enriched.upstream_attempted and enriched.items:
            refreshed_matches = matcher.match_ads(
                pipeline_result.product_profile, enriched.items
            )
            return pipeline_result.model_copy(
                update={
                    "search_source": "local_first",
                    "search_items": list(enriched.items),
                    "matching": refreshed_matches,
                }
            )
    return pipeline_result


@discovery_router.get("/feed", response_model=DiscoveryFeedResponse)
async def get_discovery_feed(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[DiscoveryFeedService, Depends(get_discovery_feed_service)],
    tab: LibraryTab = "all",
    seed: str | None = None,
    page_size: int | None = Query(default=None, ge=1, le=50),
    cursor: str | None = None,
) -> DiscoveryFeedResponse:
    _ = (actor, entitlements)
    return await service.get_feed(
        DiscoveryFeedQuery(
            tab=tab,
            seed=seed,
            page_size=page_size,
            cursor=cursor,
        )
    )


@discovery_router.post("/feed", response_model=DiscoveryFeedResponse)
async def post_discovery_feed(
    request: DiscoveryFeedQuery,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[DiscoveryFeedService, Depends(get_discovery_feed_service)],
) -> DiscoveryFeedResponse:
    _ = actor
    if not entitlements.can_use_advanced_filters:
        for field_name in _ADVANCED_FILTER_FIELDS:
            if getattr(request.filters, field_name) is not None:
                raise PermissionDeniedError()
    return await service.get_feed(request)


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
