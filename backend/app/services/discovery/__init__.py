"""Local-only ADS Library discovery and repository statistics domain."""

from backend.app.services.discovery.feed import DiscoveryFeedService
from backend.app.services.discovery.library import (
    NEW_ADS_WINDOW_DAYS,
    AdsLibraryService,
)
from backend.app.services.discovery.schemas import (
    DiscoveryFeedQuery,
    DiscoveryFeedResponse,
    LibraryQuery,
    LibraryResponse,
    LibraryStatistics,
    LibraryTab,
    ProviderStatistic,
    StatisticsRequest,
)
from backend.app.services.discovery.statistics import AdsLibraryStatisticsService
from backend.app.services.discovery.winning import (
    WINNING_PRODUCT_ALGORITHM_VERSION,
    WinningProduct,
    WinningProductPage,
    WinningProductService,
    product_group_key,
)

__all__ = [
    "NEW_ADS_WINDOW_DAYS",
    "WINNING_PRODUCT_ALGORITHM_VERSION",
    "AdsLibraryService",
    "AdsLibraryStatisticsService",
    "DiscoveryFeedQuery",
    "DiscoveryFeedResponse",
    "DiscoveryFeedService",
    "LibraryQuery",
    "LibraryResponse",
    "LibraryStatistics",
    "LibraryTab",
    "ProviderStatistic",
    "StatisticsRequest",
    "WinningProduct",
    "WinningProductPage",
    "WinningProductService",
    "product_group_key",
]
