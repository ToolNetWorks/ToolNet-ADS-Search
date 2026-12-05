"""Meta Marketing Insights API client and calibration services."""

from backend.app.services.marketing.client import (
    MarketingAPIClient,
    MarketingAPIError,
    InsightMetric,
    InsightBreakdown,
    DatePreset,
    TimeIncrement,
    MarketingCalibrationService,
)
from backend.app.services.marketing.calibration import (
    CalibrationRequest,
    CalibrationResult,
    ObservedCampaignPerformance,
    build_metric_benchmarks_from_calibration,
    BenchmarkCalibrationInput,
    calibrate_with_campaign_engine,
    convert_marketing_to_campaign_observations,
)
from backend.app.services.marketing.schemas import (
    AdAccountInsightsRequest,
    AdAccountInsightsResponse,
    InsightDataPoint,
    CampaignPerformanceSummary,
    CalibrationRequest as SchemaCalibrationRequest,
    CalibrationResult as SchemaCalibrationResult,
)

__all__ = [
    "MarketingAPIClient",
    "MarketingAPIError",
    "InsightMetric",
    "InsightBreakdown",
    "DatePreset",
    "TimeIncrement",
    "MarketingCalibrationService",
    "CalibrationRequest",
    "CalibrationResult",
    "ObservedCampaignPerformance",
    "AdAccountInsightsRequest",
    "AdAccountInsightsResponse",
    "InsightDataPoint",
    "CampaignPerformanceSummary",
    "build_metric_benchmarks_from_calibration",
    "BenchmarkCalibrationInput",
    "calibrate_with_campaign_engine",
    "convert_marketing_to_campaign_observations",
]