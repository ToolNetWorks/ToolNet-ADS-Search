"""Analytics domain services: Duplicate Detection, Fanpage Analyzer, Domain Analyzer & Related Ads."""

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
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.schemas import (
    ObservedAdStatistics,
    RelatedAdItem,
    RelatedAdsPage,
    RelationReason,
)

__all__ = [
    "AmbiguousFanpageError",
    "DomainAnalysisError",
    "DomainAnalysisResult",
    "DomainAnalyzerService",
    "DomainFanpageLink",
    "DomainNotFoundError",
    "DomainSearchPage",
    "DomainSummary",
    "DuplicateAnalysisBatchResult",
    "DuplicateDetectionConfig",
    "DuplicateDetectionError",
    "DuplicateDetectionService",
    "DuplicateGroupNotFoundError",
    "DuplicateInputError",
    "ExcludedDomainError",
    "FanpageAnalysisError",
    "FanpageAnalysisResult",
    "FanpageAnalyzerService",
    "FanpageNotFoundError",
    "FanpageSearchPage",
    "FanpageSummary",
    "InvalidDomainInputError",
    "InvalidFanpageQueryError",
    "ObservedAdStatistics",
    "ParsedFanpageInput",
    "RelatedAdItem",
    "RelatedAdsPage",
    "RelatedAdsService",
    "RelationReason",
    "parse_fanpage_lookup_input",
]
