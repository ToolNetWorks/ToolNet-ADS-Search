from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.providers.gateway.schemas import (
    AdIdentifier,
    Cursor,
    GatewayPageMetadata,
    GatewayRequest,
    GatewayResponse,
    PageRequest,
)
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.search import SearchMode, SearchQuery

__all__ = [
    "AdDetailsQuery",
    "AdDetailsResponse",
    "AnalyzedAd",
    "PageAdsQuery",
    "PaginationState",
    "RelevanceScore",
    "SearchAd",
    "SearchMode",
    "SearchQuery",
    "SearchResponse",
    "SearchResults",
]


class PageAdsQuery(PageRequest):
    media_type: Literal["all", "image", "video"] = "all"


class AdDetailsQuery(GatewayRequest):
    library_id: AdIdentifier
    page_id: AdIdentifier | None = None


class RelevanceScore(BaseModel):
    """Weighted text relevance, never an estimate of advertising performance."""

    model_config = ConfigDict(frozen=True)

    total: float = Field(ge=0, le=100)
    product_match: float = Field(ge=0, le=35)
    title_match: float = Field(ge=0, le=45)
    body_match: float = Field(ge=0, le=35)
    exact_phrase: float = Field(ge=0, le=20)


class AnalyzedAd(NormalizedAd):
    analytics: AdAnalytics = Field(default_factory=AdAnalytics)


class SearchAd(AnalyzedAd):
    relevance: RelevanceScore | None = None


class PaginationState(BaseModel):
    """Caller-owned continuation state; no database or background fetching."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    next_cursor: Cursor | None
    seen_library_ids: frozenset[str] = frozenset()


class SearchResults(GatewayPageMetadata):
    items: list[SearchAd]
    has_next_page: bool
    pagination: PaginationState


class SearchResponse(GatewayResponse):
    data: SearchResults


class AdDetailsResponse(GatewayResponse):
    data: AnalyzedAd
