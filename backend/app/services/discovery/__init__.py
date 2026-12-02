"""Local-only ADS Library discovery and repository statistics domain."""

from backend.app.services.discovery.library import (
    NEW_ADS_WINDOW_DAYS,
    AdsLibraryService,
)
from backend.app.services.discovery.schemas import (
    LibraryQuery,
    LibraryResponse,
    LibraryStatistics,
    LibraryTab,
    ProviderStatistic,
    StatisticsRequest,
)
from backend.app.services.discovery.statistics import AdsLibraryStatisticsService

__all__ = [
    "NEW_ADS_WINDOW_DAYS",
    "AdsLibraryService",
    "AdsLibraryStatisticsService",
    "LibraryQuery",
    "LibraryResponse",
    "LibraryStatistics",
    "LibraryTab",
    "ProviderStatistic",
    "StatisticsRequest",
]
