"""Meta Marketing Insights API client and calibration services."""

from backend.app.services.marketing.calibration import (
    BenchmarkCalibrationInput,
    build_metric_benchmarks_from_calibration,
    calibrate_with_campaign_engine,
    convert_marketing_to_campaign_observations,
)
from backend.app.services.marketing.client import (
    MarketingAPIClient,
    MarketingAPIError,
    MarketingCalibrationService,
)
from backend.app.services.marketing.schemas import (
    AdAccountInsightsRequest,
    AdAccountInsightsResponse,
    CalibrationRequest,
    CalibrationResult,
    CampaignPerformanceSummary,
    DatePreset,
    InsightBreakdown,
    InsightDataPoint,
    InsightMetric,
    ObservedCampaignPerformance,
    TimeIncrement,
)

__all__ = [
    "AdAccountInsightsRequest",
    "AdAccountInsightsResponse",
    "BenchmarkCalibrationInput",
    "CalibrationRequest",
    "CalibrationResult",
    "CampaignPerformanceSummary",
    "DatePreset",
    "InsightBreakdown",
    "InsightDataPoint",
    "InsightMetric",
    "MarketingAPIClient",
    "MarketingAPIError",
    "MarketingCalibrationService",
    "ObservedCampaignPerformance",
    "TimeIncrement",
    "build_metric_benchmarks_from_calibration",
    "calibrate_with_campaign_engine",
    "convert_marketing_to_campaign_observations",
]