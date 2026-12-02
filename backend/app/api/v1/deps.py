"""FastAPI dependency wiring for /api/v1 routers without startup I/O (TASK 15)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import AuthenticationError, NotFoundError
from backend.app.db.session import session_transaction
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.campaign import PostgresCampaignDraftStore
from backend.app.repositories.history_favorites import (
    FavoriteAdHydrationRepository,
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
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.scoring.schemas import ScoringAlgorithmConfig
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
    WinningProductService,
)
from backend.app.services.history_favorites import (
    FavoritesService,
    SearchHistoryService,
)
from backend.app.services.matching import ProductMatchingService
from backend.app.services.media.downloads import AdMediaDownloadService
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.sources import VideoSearchPipelineService
from backend.app.services.search.customer import CustomerSearchService
from backend.app.services.search.local import LocalSearchService, row_to_local_search_ad
from backend.app.services.search.local_schemas import LocalSearchAd, LocalSearchQuery
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.service import SearchService
from backend.app.services.subscriptions import PaymentService, SubscriptionService
from backend.app.services.vision import ProductRecognitionService

_BEARER = HTTPBearer(auto_error=False)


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
    return await load_active_benchmark_registry(session_factory=session_transaction)


def get_subscription_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SubscriptionService:
    return SubscriptionService(settings=settings, session_factory=session_transaction)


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
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthenticatedActor:
    if credentials is None or credentials.scheme.casefold() != "bearer":
        raise AuthenticationError()
    return await auth_service.authenticate_access_token(credentials.credentials)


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
) -> LocalSearchService:
    return LocalSearchService(
        settings=settings,
        policy_registry=policies,
        session_factory=session_transaction,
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
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    local_search: Annotated[LocalSearchService, Depends(get_local_search_service)],
    subscriptions: Annotated[SubscriptionService, Depends(get_subscription_service)],
) -> CustomerSearchService:
    search = SearchService(GatewayClient(settings))
    return CustomerSearchService(
        LocalFirstSearchOrchestrator(
            settings=settings,
            local_service=local_search,
            search_service=search,
            collector_service=CollectorService(settings=settings, policy_registry=policies),
        ),
        subscriptions,
        PostgresRateLimiter(session_factory=session_transaction),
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


def get_media_download_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
) -> AdMediaDownloadService:
    return AdMediaDownloadService(
        settings=settings,
        policy_registry=policies,
        ledger=PostgresMediaDownloadLedger(session_factory=session_transaction),
    )


def get_favorites_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    growth_history: Annotated[AdGrowthHistoryService, Depends(get_growth_history_service)],
    related_ads: Annotated[RelatedAdsService, Depends(get_related_ads_service)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
    downloader: Annotated[AdMediaDownloadService, Depends(get_media_download_service)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_benchmark_registry)],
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
    platform: str,
    library_id: str,
    policies: SourcePolicyRegistry,
    benchmarks: BenchmarkRegistry,
) -> LocalSearchAd:
    permitted = policies.storable_providers()
    if not permitted:
        raise NotFoundError()
    now = datetime.now(UTC)
    scoring = ScoringAlgorithmConfig()
    async with session_transaction() as session:
        rows = await FavoriteAdHydrationRepository(session).hydrate_authorized_ads(
            platform_library_pairs=[(platform, library_id)],
            permitted_providers=permitted,
            provider_allowed_countries=policies.allowed_countries_by_provider(),
            evaluated_at=now,
            analytics_benchmark_fingerprint=benchmarks.fingerprint,
            scoring_algorithm_version=scoring.algorithm_version,
            scoring_config_version=scoring.config_version,
        )
    if not rows:
        raise NotFoundError()
    return row_to_local_search_ad(
        rows[0], policy_registry=policies, query=LocalSearchQuery(page_size=1)
    )


def extract_client_meta(request: Request) -> tuple[str | None, str | None]:
    user_agent = request.headers.get("user-agent")
    client_ip = request.client.host if request.client is not None else None
    return user_agent, client_ip
