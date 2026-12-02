"""Authenticated ADS Media Downloader API routes (TASK 04.4 / TASK 15)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_actor_entitlements,
    get_benchmark_registry,
    get_current_actor,
    get_media_download_service,
    get_source_policy_registry,
)
from backend.app.core.exceptions import NotFoundError
from backend.app.db.session import session_transaction
from backend.app.repositories.history_favorites import FavoriteAdHydrationRepository
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.scoring.schemas import ScoringAlgorithmConfig
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.media.downloads import (
    AdDownloadCapabilities,
    AdMediaDownloadService,
    MediaDownloadRequest,
    MediaDownloadResolution,
)
from backend.app.services.search.local import row_to_local_search_ad
from backend.app.services.search.local_schemas import LocalSearchAd, LocalSearchQuery

router = APIRouter(prefix="/media", tags=["media"])


class StoredAdDownloadTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str = Field(default="meta", min_length=1, max_length=32)
    library_id: str = Field(min_length=1, max_length=255)


class ResolveStoredAdDownloadRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str = Field(default="meta", min_length=1, max_length=32)
    library_id: str = Field(min_length=1, max_length=255)
    request: MediaDownloadRequest


class ClientCompletionResponse(BaseModel):
    recorded: bool


async def _load_authorized_stored_ad(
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


@router.post("/ads/inspect", response_model=AdDownloadCapabilities)
async def inspect_stored_ad_downloads(
    payload: StoredAdDownloadTarget,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_benchmark_registry)],
    downloader: Annotated[AdMediaDownloadService, Depends(get_media_download_service)],
) -> AdDownloadCapabilities:
    ad = await _load_authorized_stored_ad(
        platform=payload.platform,
        library_id=payload.library_id,
        policies=policies,
        benchmarks=benchmarks,
    )
    return downloader.inspect_ad_capabilities(
        ad,
        actor=actor.to_media_download_actor(entitlements.media_download),
        country_code=ad.country_code,
    )


@router.post("/ads/resolve", response_model=MediaDownloadResolution)
async def resolve_stored_ad_download(
    payload: ResolveStoredAdDownloadRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    policies: Annotated[SourcePolicyRegistry, Depends(get_source_policy_registry)],
    benchmarks: Annotated[BenchmarkRegistry, Depends(get_benchmark_registry)],
    downloader: Annotated[AdMediaDownloadService, Depends(get_media_download_service)],
) -> MediaDownloadResolution:
    ad = await _load_authorized_stored_ad(
        platform=payload.platform,
        library_id=payload.library_id,
        policies=policies,
        benchmarks=benchmarks,
    )
    return await downloader.resolve_download(
        ad,
        payload.request,
        actor=actor.to_media_download_actor(entitlements.media_download),
        country_code=ad.country_code,
        live_refresh_permitted=False,
    )


@router.post("/ads/{request_id}/complete", response_model=ClientCompletionResponse)
async def report_download_completion(
    request_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    downloader: Annotated[AdMediaDownloadService, Depends(get_media_download_service)],
) -> ClientCompletionResponse:
    recorded = await downloader.ledger.mark_client_completed(
        request_id=request_id, tenant_id=actor.tenant_id, user_id=actor.user_id
    )
    return ClientCompletionResponse(recorded=recorded)
