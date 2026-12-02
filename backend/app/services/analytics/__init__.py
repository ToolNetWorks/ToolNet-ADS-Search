"""Analytics domain services: Duplicate Detection, Fanpage Analyzer, Domain Analyzer & Related Ads.

Public names are exported lazily so importing a leaf analytics module (for example
``analytics.estimation.benchmarks`` from Local Search) never eagerly loads the
Domain/Fanpage/Related services that depend back on Local Search.
"""

# ruff: noqa: F401 — TYPE_CHECKING re-exports keep static type information.
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.app.services.analytics.domain import (
        DomainAnalysisError,
        DomainAnalysisResult,
        DomainAnalyzerService,
        DomainFanpageLink,
        DomainNotFoundError,
        DomainSearchPage,
        DomainSummary,
        ExcludedDomainError,
        InvalidDomainInputError,
    )
    from backend.app.services.analytics.duplicate import (
        DuplicateAnalysisBatchResult,
        DuplicateDetectionConfig,
        DuplicateDetectionError,
        DuplicateDetectionService,
        DuplicateGroupNotFoundError,
        DuplicateInputError,
    )
    from backend.app.services.analytics.fanpage import (
        AmbiguousFanpageError,
        FanpageAnalysisError,
        FanpageAnalysisResult,
        FanpageAnalyzerService,
        FanpageNotFoundError,
        FanpageSearchPage,
        FanpageSummary,
        InvalidFanpageQueryError,
        ParsedFanpageInput,
        parse_fanpage_lookup_input,
    )
    from backend.app.services.analytics.history import (
        AdGrowthHistoryService,
        AdSnapshotEvent,
        AdvertisementHistory,
        ComparisonScopeSpec,
        CreativeGroupHistory,
        DailyTimelinePoint,
        DataCoverage,
        DomainHistory,
        FanpageHistory,
        FanpageMetadataPoint,
        GrowthOverview,
        GrowthSummaryMetrics,
        HistoryError,
        HistoryProvenanceMetadata,
        HistoryTargetNotFoundError,
        InvalidHistoryQueryError,
        MetricDelta,
        PeriodComparison,
        RunningDurationAssessment,
    )
    from backend.app.services.analytics.related import RelatedAdsService
    from backend.app.services.analytics.schemas import (
        ObservedAdStatistics,
        RelatedAdItem,
        RelatedAdsPage,
        RelationReason,
    )
    from backend.app.services.analytics.scoring import (
        AdScoringResult,
        AdScoringService,
        BatchScoringResult,
        BurstIndexWeights,
        EntityScoringSummary,
        InvalidScoringQueryError,
        ScalingScoreWeights,
        ScoreComponent,
        ScoringAlgorithmConfig,
        ScoringDataCoverage,
        ScoringError,
        ScoringStatus,
        ScoringTargetNotFoundError,
        TabEligibilityAssessment,
    )

_LAZY_EXPORTS: dict[str, str] = {
    "DomainAnalysisError": "backend.app.services.analytics.domain",
    "DomainAnalysisResult": "backend.app.services.analytics.domain",
    "DomainAnalyzerService": "backend.app.services.analytics.domain",
    "DomainFanpageLink": "backend.app.services.analytics.domain",
    "DomainNotFoundError": "backend.app.services.analytics.domain",
    "DomainSearchPage": "backend.app.services.analytics.domain",
    "DomainSummary": "backend.app.services.analytics.domain",
    "ExcludedDomainError": "backend.app.services.analytics.domain",
    "InvalidDomainInputError": "backend.app.services.analytics.domain",
    "DuplicateAnalysisBatchResult": "backend.app.services.analytics.duplicate",
    "DuplicateDetectionConfig": "backend.app.services.analytics.duplicate",
    "DuplicateDetectionError": "backend.app.services.analytics.duplicate",
    "DuplicateDetectionService": "backend.app.services.analytics.duplicate",
    "DuplicateGroupNotFoundError": "backend.app.services.analytics.duplicate",
    "DuplicateInputError": "backend.app.services.analytics.duplicate",
    "AmbiguousFanpageError": "backend.app.services.analytics.fanpage",
    "FanpageAnalysisError": "backend.app.services.analytics.fanpage",
    "FanpageAnalysisResult": "backend.app.services.analytics.fanpage",
    "FanpageAnalyzerService": "backend.app.services.analytics.fanpage",
    "FanpageNotFoundError": "backend.app.services.analytics.fanpage",
    "FanpageSearchPage": "backend.app.services.analytics.fanpage",
    "FanpageSummary": "backend.app.services.analytics.fanpage",
    "InvalidFanpageQueryError": "backend.app.services.analytics.fanpage",
    "ParsedFanpageInput": "backend.app.services.analytics.fanpage",
    "parse_fanpage_lookup_input": "backend.app.services.analytics.fanpage",
    "AdGrowthHistoryService": "backend.app.services.analytics.history",
    "AdSnapshotEvent": "backend.app.services.analytics.history",
    "AdvertisementHistory": "backend.app.services.analytics.history",
    "ComparisonScopeSpec": "backend.app.services.analytics.history",
    "CreativeGroupHistory": "backend.app.services.analytics.history",
    "DailyTimelinePoint": "backend.app.services.analytics.history",
    "DataCoverage": "backend.app.services.analytics.history",
    "DomainHistory": "backend.app.services.analytics.history",
    "FanpageHistory": "backend.app.services.analytics.history",
    "FanpageMetadataPoint": "backend.app.services.analytics.history",
    "GrowthOverview": "backend.app.services.analytics.history",
    "GrowthSummaryMetrics": "backend.app.services.analytics.history",
    "HistoryError": "backend.app.services.analytics.history",
    "HistoryProvenanceMetadata": "backend.app.services.analytics.history",
    "HistoryTargetNotFoundError": "backend.app.services.analytics.history",
    "InvalidHistoryQueryError": "backend.app.services.analytics.history",
    "MetricDelta": "backend.app.services.analytics.history",
    "PeriodComparison": "backend.app.services.analytics.history",
    "RunningDurationAssessment": "backend.app.services.analytics.history",
    "RelatedAdsService": "backend.app.services.analytics.related",
    "ObservedAdStatistics": "backend.app.services.analytics.schemas",
    "RelatedAdItem": "backend.app.services.analytics.schemas",
    "RelatedAdsPage": "backend.app.services.analytics.schemas",
    "RelationReason": "backend.app.services.analytics.schemas",
    "AdScoringResult": "backend.app.services.analytics.scoring",
    "AdScoringService": "backend.app.services.analytics.scoring",
    "BatchScoringResult": "backend.app.services.analytics.scoring",
    "BurstIndexWeights": "backend.app.services.analytics.scoring",
    "EntityScoringSummary": "backend.app.services.analytics.scoring",
    "InvalidScoringQueryError": "backend.app.services.analytics.scoring",
    "ScalingScoreWeights": "backend.app.services.analytics.scoring",
    "ScoreComponent": "backend.app.services.analytics.scoring",
    "ScoringAlgorithmConfig": "backend.app.services.analytics.scoring",
    "ScoringDataCoverage": "backend.app.services.analytics.scoring",
    "ScoringError": "backend.app.services.analytics.scoring",
    "ScoringStatus": "backend.app.services.analytics.scoring",
    "ScoringTargetNotFoundError": "backend.app.services.analytics.scoring",
    "TabEligibilityAssessment": "backend.app.services.analytics.scoring",
}

__all__ = sorted(_LAZY_EXPORTS)  # noqa: PLE0605 — derived from the explicit lazy-export map.


def __getattr__(name: str) -> Any:
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)
