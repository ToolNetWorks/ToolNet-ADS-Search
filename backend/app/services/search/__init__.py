from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from backend.app.services.search.exceptions import (
    AdNotFoundError,
    InvalidPaginationError,
    LocalSearchDisabledError,
    LocalSearchTimeoutError,
    NoNextPageError,
    PageContextRequiredError,
    UnsupportedFilterError,
    UnsupportedProviderError,
    UnsupportedSortError,
)
from backend.app.services.search.freshness import evaluate_freshness_and_coverage
from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    CoverageStatus,
    DataSource,
    FreshnessAssessment,
    FreshnessStatus,
    LocalActiveStatusFilter,
    LocalAdStatus,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSortDirection,
    LocalSortField,
    SearchExecutionMode,
    UpstreamAccessContext,
)
from backend.app.services.search.schemas import (
    AdDetailsQuery,
    AdDetailsResponse,
    PageAdsQuery,
    SearchQuery,
    SearchResponse,
)
from backend.app.services.search.service import SearchService

if TYPE_CHECKING:
    from backend.app.services.search.local import LocalSearchService
    from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
    from backend.app.services.search.strategy import (
        LocalFirstStrategy,
        StrategyDecision,
    )

# Lazy exports avoid an eager package import cycle with services.collector.
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "LocalFirstSearchOrchestrator": (
        "backend.app.services.search.orchestration",
        "LocalFirstSearchOrchestrator",
    ),
    "LocalFirstStrategy": (
        "backend.app.services.search.strategy",
        "LocalFirstStrategy",
    ),
    "LocalSearchService": (
        "backend.app.services.search.local",
        "LocalSearchService",
    ),
    "StrategyDecision": (
        "backend.app.services.search.strategy",
        "StrategyDecision",
    ),
}

__all__ = [
    "AdDetailsQuery",
    "AdDetailsResponse",
    "AdNotFoundError",
    "CoverageAssessment",
    "CoverageStatus",
    "DataSource",
    "FreshnessAssessment",
    "FreshnessStatus",
    "InvalidPaginationError",
    "LocalActiveStatusFilter",
    "LocalAdStatus",
    "LocalFirstSearchOrchestrator",
    "LocalFirstSearchRequest",
    "LocalFirstSearchResponse",
    "LocalFirstStrategy",
    "LocalSearchAd",
    "LocalSearchDisabledError",
    "LocalSearchFilters",
    "LocalSearchQuery",
    "LocalSearchService",
    "LocalSearchTimeoutError",
    "LocalSortDirection",
    "LocalSortField",
    "NoNextPageError",
    "PageAdsQuery",
    "PageContextRequiredError",
    "SearchExecutionMode",
    "SearchQuery",
    "SearchResponse",
    "SearchService",
    "StrategyDecision",
    "UnsupportedFilterError",
    "UnsupportedProviderError",
    "UnsupportedSortError",
    "UpstreamAccessContext",
    "evaluate_freshness_and_coverage",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)
