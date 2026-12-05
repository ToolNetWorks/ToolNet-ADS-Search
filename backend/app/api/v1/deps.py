"""FastAPI dependency wiring for /api/v1 routers without startup I/O (TASK 15)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from fastapi import BackgroundTasks, Depends, Request

from backend.app.api.v1.auth_cookies import auth_cookie_names, auth_surface
from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import AuthenticationError
from backend.app.db.session import session_transaction, single_statement_read
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.campaign import PostgresCampaignDraftStore
from backend.app.repositories.history_favorites import (
    PostgresFavoritesRepository,
    PostgresSearchHistoryRepository,
)
from backend.app.repositories.subscriptions import PostgresMediaDownloadLedger
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.campaign import CampaignEntitlementSpec
from backend.app.schemas.history_favorites import UserActivityEntitlementSpec
from backend.app.schemas.media_download import MediaDownloadEntitlementSpec
from backend.app.services.admin import AdminService, load_active_benchmark_registry
from backend.app.services.analytics.domain import DomainAnalyzerService
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.fanpage import FanpageAnalyzerService
from backend.app.services.analytics.history import AdGrowthHistoryService
from backend.app.services.analytics.history.tracking import TrackingRefreshService
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.auth import (
    AuthService,
    InsufficientRoleError,
    PostgresRateLimiter,
    UserManagementService,
)
from backend.app.services.campaign import CampaignBuilderService, CampaignDraftService
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    configured_source_policies,
)
from backend.app.services.collector.service import CollectorService
from backend.app.services.discovery import (
    AdsLibraryService,
    AdsLibraryStatisticsService,
    DiscoveryFeedService,
    WinningProductService,
)
from backend.app.services.history_favorites import (
    FavoritesService,
    SearchHistoryService,
)
from backend.app.services.matching import ProductMatchingService
from backend.app.services.media.downloads import AdMediaDownloadService, CdnHostGrant
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.sources import VideoSearchPipelineService
from backend.app.services.search.customer import CustomerSearchService
from backend.app.services.search.local import (
    LocalSearchService,
)
from backend.app.services.search.local import (
    load_authorized_stored_ad as _load_authorized_stored_ad,
)
from backend.app.services.search.local_schemas import LocalSearchAd
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.service import SearchService
from backend.app.services.subscriptions import PaymentService, SubscriptionService
from backend.app.services.vision import ProductRecognitionService
from backend.app.utils.url_safety import APPROVED_CDN_MEDIA_HOST_SUFFIXES


@dataclass(frozen=True)
class ActorEntitlementBundle:
    """Resolved server-side entitlements (overridden cleanly by TASK 16 Subscriptions)."""

    plan_code: str = "task15_default"
    can_use_advanced_filters: bool = True
    can_use_competitor_analytics: bool = True
    history_favorites: UserActivityEntitlementSpec = field(
        default_factory=lambda: UserActivityEntitlementSpec(plan_code="task15_default")
    )
    campaign: CampaignEntitlementSpec = field(
        default_factory=lambda: CampaignEntitlementSpec(plan_code="task15_default")
    )
    media_download: MediaDownloadEntitlementSpec = field(
        default_factory=lambda: MediaDownloadEntitlementSpec(plan_code="task15_default")
    )


def get_app_settings() -> Settings:
    return get_settings()


def get_source_policy_registry() -> SourcePolicyRegistry:
    return configured_source_policies()


def get_benchmark_registry() -> BenchmarkRegistry:
    return BenchmarkRegistry()


async def get_active_benchmark_registry(
    settings: Annotated[Settings, Depends(get_app_settings)],
    fallback: Annotated[BenchmarkRegistry, Depends(get_benchmark_registry)],
) -> BenchmarkRegistry:
    if fallback.benchmarks:
        return fallback
    if settings.search_database_url is None:
        return fallback
    return await load_active_benchmark_registry(session_factory=single_statement_read)


def get_subscription_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SubscriptionService:
    return SubscriptionService(settings=settings, session_factory=session_transaction, request_scoped=True)


def get_payment_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> PaymentService:
    return PaymentService(settings=settings, session_factory=session_transaction)


def get_auth_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    sub_service: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> AuthService:
    return AuthService(
        settings=settings,
        session_factory=session_transaction,
        rate_limiter=PostgresRateLimiter(session_factory=session_transaction),
        on_tenant_registered=sub_service.provision_default_free_subscription,
    )


def get_user_management_service() -> UserManagementService:
    return UserManagementService(session_factory=session_transaction)


async def get_current_actor(
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthenticatedActor:
    access_token = request.cookies.get(auth_cookie_names(auth_surface(request)).access)
    if not access_token:
        raise AuthenticationError()
    return await auth_service.authenticate_access_token(access_token)


async def require_admin_actor(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
) -> AuthenticatedActor:
    if actor.role != "admin":
        raise InsufficientRoleError()
    return actor


async def get_actor_entitlements(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    sub_service: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> ActorEntitlementBundle:
    snapshot = await sub_service.resolve_entitlements(actor.tenant_id)
    return ActorEntitlementBundle(
        plan_code=snapshot.plan_code,
        can_use_advanced_filters=snapshot.can_use_advanced_filters,
        can_use_competitor_analytics=snapshot.can_use_competitor_analytics,
        history_favorites=snapshot.history_favorites,
        campaign=snapshot.campaign,
        media_download=snapshot.media_download,
    )


def get_local_search_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
) -> LocalSearchService:
    return LocalSearchService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
        benchmarks=benchmarks,
    )


def get_tracking_refresh_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> TrackingRefreshService:
    return TrackingRefreshService(
        policies=policies,
        scoring=AdScoringService(
            settings=settings,
            policy_registry=policies,
            session_factory=session_transaction,
        ),
    )


def get_growth_history_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> AdGrowthHistoryService:
    return AdGrowthHistoryService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
    )


def get_customer_search_service(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
    tracking: Annotated[TrackingRefreshService, Depends(get_tracking_refresh_service)],
) -> CustomerSearchService:
    gateway_http = getattr(request.app.state, "gateway_http", None)
    search = SearchService(GatewayClient(settings, client=gateway_http),
                           routing=getattr(request.app.state, "ads_routing", None))

    # Create parallel search service with all providers
    parallel_search = None
    if gateway_http:
        from backend.app.providers.crawl_ads import CrawlAdsProvider
        from backend.app.providers.gateway.client import (
            GatewayClient as GatewayClientImpl,
        )
        from backend.app.providers.meta_official.client import MetaOfficialClient
        from backend.app.services.search.parallel import ParallelSearchService

        parallel_search = ParallelSearchService(
            settings=settings,
            local_service=local_search,
            crawl_provider=CrawlAdsProvider(settings, gateway_http) if settings.crawl_ads_enabled else None,
            meta_client=MetaOfficialClient(settings, gateway_http) if settings.meta_official_enabled else None,
            gateway_client=GatewayClientImpl(settings, client=gateway_http),
            policies=policies,
            policy=policies.get("meta_official"),
            http_client=gateway_http,
        )

    return CustomerSearchService(
        LocalFirstSearchOrchestrator(
            settings=settings,
            local_service=local_search,
            search_service=search,
            collector_service=CollectorService(settings=settings, policy_registry=policies, benchmarks=benchmarks),
            parallel_search=parallel_search,
            policy_registry=policies,
            source_policy=policies.get("meta_official"),
            http_client=gateway_http,
        ),
        subscriptions,
        PostgresRateLimiter(session_factory=session_transaction),
        tracking=tracking,
        defer_telemetry=background_tasks.add_task,
    )


def get_related_ads_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> RelatedAdsService:
    return RelatedAdsService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
        local_search_service=local_search,
    )


def get_domain_analyzer_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> DomainAnalyzerService:
    return DomainAnalyzerService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
        local_search_service=local_search,
    )


def get_fanpage_analyzer_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> FanpageAnalyzerService:
    return FanpageAnalyzerService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
        local_search_service=local_search,
    )


def get_library_service(
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> AdsLibraryService:
    return AdsLibraryService(local_search_service=local_search)


def get_discovery_feed_service(
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> DiscoveryFeedService:
    return DiscoveryFeedService(local_search_service=local_search)


def get_statistics_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> AdsLibraryStatisticsService:
    return AdsLibraryStatisticsService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
    )


def get_winning_product_service(
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
) -> WinningProductService:
    return WinningProductService(
        local_search_service=local_search,
        session_factory=session_transaction,
    )


def get_campaign_builder_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
) -> CampaignBuilderService:
    return CampaignBuilderService(
        settings=settings,
        policy_registry=policies,
        benchmarks=benchmarks,
        session_factory=session_transaction,
    )


def get_campaign_draft_service(
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignDraftService:
    return CampaignDraftService(
        builder=builder,
        draft_store=PostgresCampaignDraftStore(session_factory=session_transaction),
    )


def get_history_service() -> SearchHistoryService:
    return SearchHistoryService(
        repository=PostgresSearchHistoryRepository(session_factory=session_transaction),
    )


def _build_cdn_grants(policies: SourcePolicyRegistry) -> dict[str, CdnHostGrant]:
    grants: dict[str, CdnHostGrant] = {}
    for provider in policies.storable_providers():
        policy = policies.get(provider)
        if not policy.allow_creative_urls or not policy.allow_cdn_media_urls:
            continue
        grants[provider] = CdnHostGrant(
            provider=provider,
            allowed_media_hosts=frozenset(APPROVED_CDN_MEDIA_HOST_SUFFIXES),
            allows_media_download=True,
            supports_direct_cdn_download=True,
            supports_http_302_redirect=True,
            supports_url_refresh=False,
            contract_reference=policy.policy_reference or f"{provider}-cdn-direct-contract",
            permission_reference=policy.permission_reference or f"{provider}-cdn-media-permission",
        )
    return grants


def get_media_download_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> AdMediaDownloadService:
    return AdMediaDownloadService(
        settings=settings,
        policy_registry=policies,
        cdn_grants=_build_cdn_grants(policies),
        ledger=PostgresMediaDownloadLedger(session_factory=session_transaction),
    )


def get_favorites_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    growth_history: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    related_ads: Annotated[RelatedAdsService, Depends(get_related_ads_service)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
    downloader: Annotated[AdMediaDownloadService, Depends(get_media_download_service)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_active_benchmark_registry)],
) -> FavoritesService:
    return FavoritesService(
        settings=settings,
        policy_registry=policies,
        repository=PostgresFavoritesRepository(session_factory=session_transaction),
        session_factory=session_transaction,
        growth_history_service=growth_history,
        related_ads_service=related_ads,
        campaign_builder_service=builder,
        media_download_service=downloader,
        benchmarks=benchmarks,
    )


def get_product_recognition_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ProductRecognitionService:
    return ProductRecognitionService(settings=settings)


def get_video_recognition_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> VideoProductRecognitionService:
    return VideoProductRecognitionService(settings=settings)


def get_video_pipeline_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> VideoSearchPipelineService:
    return VideoSearchPipelineService(settings=settings)


def get_product_matching_service() -> ProductMatchingService:
    return ProductMatchingService()


def get_admin_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> AdminService:
    return AdminService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
    )


async def load_authorized_stored_ad(
    *,
    platform: str | None,
    library_id: str,
    policies: SourcePolicyRegistry,
    benchmarks: BenchmarkRegistry,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> LocalSearchAd:
    return await _load_authorized_stored_ad(
        platform=platform,
        library_id=library_id,
        policies=policies,
        benchmarks=benchmarks,
        session_factory=session_transaction,
        status_freshness_seconds=settings.local_search_freshness_seconds,
    )


def extract_client_meta(request: Request) -> tuple[str | None, str | None]:
    user_agent = request.headers.get("user-agent")
    client_ip = request.client.host if request.client is not None else None
    return user_agent, client_ip
