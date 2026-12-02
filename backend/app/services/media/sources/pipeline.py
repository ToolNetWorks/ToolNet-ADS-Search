"""Bounded pipeline: URL -> Source Resolver -> Download -> FFmpeg (<=3 frames) -> Vision -> Matching -> ADS Search."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.config import Settings, get_settings
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.matching import (
    MatchingResults,
    ProductMatchingService,
    ProductProfile,
)
from backend.app.services.matching.text import normalize_label
from backend.app.services.media.exceptions import VideoValidationError
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.media.sources.registry import VideoSourceRegistry
from backend.app.services.media.sources.schemas import VideoURLRecognitionResult
from backend.app.services.media.sources.service import VideoURLRecognitionService
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchQuery,
    SearchExecutionMode,
    UpstreamAccessContext,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.schemas import SearchResponse
from backend.app.services.search.service import SearchService

MAX_PIPELINE_FRAMES = 3


def _profile_from_url_result(result: VideoURLRecognitionResult) -> ProductProfile:
    recognition = result.recognition
    if normalize_label(recognition.product_name) is None:
        return ProductProfile(
            origin="video_recognition",
            recognition_confidence=recognition.confidence,
            uncertainties=tuple(recognition.uncertainties),
        )
    return ProductProfile(
        origin="video_recognition",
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


def _extract_ads(response: SearchResponse | LocalFirstSearchResponse) -> list[NormalizedAd]:
    if isinstance(response, SearchResponse):
        return list(response.data.items)
    return list(response.items)


class VideoSearchPipelineResult(BaseModel):
    """End-to-end URL recognition, product matching, and bounded ADS Search result."""

    model_config = ConfigDict(frozen=True)

    url_recognition: VideoURLRecognitionResult
    product_profile: ProductProfile
    executed_query: SearchQuery | None = None
    search_source: Literal["none", "search_service", "local_search", "local_first"] = (
        "none"
    )
    search_items: list[NormalizedAd] = Field(default_factory=list)
    matching: MatchingResults


class VideoSearchPipelineService:
    """Coordinate URL resolution, <=3-frame Vision recognition, ADS Search, and Matching."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        url_recognizer: VideoURLRecognitionService | None = None,
        matching_service: ProductMatchingService | None = None,
    ) -> None:
        base_settings = settings or get_settings()
        if url_recognizer is None:
            bounded_settings = base_settings.model_copy(
                update={
                    "video_selected_frames": min(
                        base_settings.video_selected_frames, MAX_PIPELINE_FRAMES
                    )
                }
            )
            self.settings = bounded_settings
            self.url_recognizer = VideoURLRecognitionService(settings=bounded_settings)
        else:
            if url_recognizer.settings.video_selected_frames > MAX_PIPELINE_FRAMES:
                raise VideoValidationError()
            self.settings = url_recognizer.settings
            self.url_recognizer = url_recognizer
        self.matching_service = matching_service or ProductMatchingService()

    @classmethod
    def with_components(
        cls,
        *,
        settings: Settings,
        registry: VideoSourceRegistry,
        downloader: VideoDownloadService | None = None,
        recognizer: VideoProductRecognitionService | None = None,
        matching_service: ProductMatchingService | None = None,
    ) -> VideoSearchPipelineService:
        """Build pipeline enforcing the <=3 frame budget when FFmpeg extracts frames."""
        bounded_settings = settings.model_copy(
            update={
                "video_selected_frames": min(
                    settings.video_selected_frames, MAX_PIPELINE_FRAMES
                )
            }
        )
        url_recognizer = VideoURLRecognitionService(
            settings=bounded_settings,
            registry=registry,
            downloader=downloader,
            recognizer=recognizer,
        )
        return cls(
            settings=bounded_settings,
            url_recognizer=url_recognizer,
            matching_service=matching_service,
        )

    def preflight_url(
        self,
        url: str,
        *,
        country: str | None = None,
        query_index: int = 0,
    ) -> None:
        """Validate URL pipeline prerequisites offline before reserving quota."""
        if query_index < 0:
            raise VideoValidationError()
        self.url_recognizer.preflight(url, country=country)

    async def search_by_url(
        self,
        url: str,
        *,
        country: str | None = None,
        search_service: SearchService | None = None,
        local_search_service: LocalSearchService | None = None,
        local_first_orchestrator: LocalFirstSearchOrchestrator | None = None,
        execution_mode: SearchExecutionMode | None = None,
        upstream_access: UpstreamAccessContext | None = None,
        idempotency_key: str | None = None,
        query_index: int = 0,
        ad_evidence: Mapping[tuple[str, str], ProductProfile] | None = None,
    ) -> VideoSearchPipelineResult:
        """Run one bounded URL -> Vision (<=3 frames) -> Matching -> ADS Search flow."""
        configured_executors = sum(
            service is not None
            for service in (
                search_service,
                local_search_service,
                local_first_orchestrator,
            )
        )
        if configured_executors != 1 or query_index < 0:
            raise VideoValidationError()

        url_result = await self.url_recognizer.recognize(url, country=country)
        profile = _profile_from_url_result(url_result)

        if not url_result.search_queries or profile.name is None:
            empty_matches = self.matching_service.match(profile, ())
            return VideoSearchPipelineResult(
                url_recognition=url_result,
                product_profile=profile,
                executed_query=None,
                search_source="none",
                search_items=[],
                matching=empty_matches,
            )

        if query_index >= len(url_result.search_queries):
            raise VideoValidationError()
        selected_query = url_result.search_queries[query_index]

        ads: Sequence[NormalizedAd]
        source_kind: Literal["search_service", "local_search", "local_first"]
        if search_service is not None:
            gateway_response = await search_service.search(selected_query)
            ads = _extract_ads(gateway_response)
            source_kind = "search_service"
        elif local_search_service is not None:
            local_query = LocalSearchQuery.from_search_query(selected_query)
            local_response = await local_search_service.search(
                local_query, execution_mode=execution_mode or "local_only"
            )
            ads = _extract_ads(local_response)
            source_kind = "local_search"
        else:
            assert local_first_orchestrator is not None
            local_query = LocalSearchQuery.from_search_query(selected_query)
            request = LocalFirstSearchRequest(
                query=local_query,
                execution_mode=execution_mode,
                upstream_access=upstream_access or UpstreamAccessContext(),
                idempotency_key=idempotency_key,
            )
            orchestrated_response = await local_first_orchestrator.search(request)
            ads = _extract_ads(orchestrated_response)
            source_kind = "local_first"

        matches = self.matching_service.match_ads(
            profile, ads, evidence=ad_evidence
        )
        return VideoSearchPipelineResult(
            url_recognition=url_result,
            product_profile=profile,
            executed_query=selected_query,
            search_source=source_kind,
            search_items=list(ads),
            matching=matches,
        )
