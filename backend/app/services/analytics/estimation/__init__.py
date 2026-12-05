"""Offline spend/reach estimation; benchmark registry is empty by default."""

from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.calculator import estimate_metric
from backend.app.services.analytics.estimation.intelligence import (
    estimate_intelligence,
    project_budget,
)
from backend.app.services.analytics.estimation.marketing_integration import (
    MarketingIntegrationService,
    distinguish_budget_from_daily_spend,
)
from backend.app.services.analytics.estimation.normalization import (
    MetaOfficialMetricPayload,
    normalize_metric_evidence,
)
from backend.app.services.analytics.estimation.schemas import (
    AdvertisementEstimationResult,
    BatchEstimationResult,
    MetricBenchmark,
    MetricEstimationResult,
)
from backend.app.services.analytics.estimation.service import AdEstimationService
from backend.app.services.analytics.estimation.signals import (
    ImpressionForecastInput,
    ImpressionForecastResult,
    PredictiveSignal,
    SignalValidationResult,
    forecast_impressions,
    validate_signal_against_ground_truth,
)

__all__ = [
    "AdEstimationService",
    "AdvertisementEstimationResult",
    "BatchEstimationResult",
    "BenchmarkRegistry",
    "ImpressionForecastInput",
    "ImpressionForecastResult",
    "MarketingIntegrationService",
    "MetaOfficialMetricPayload",
    "MetricBenchmark",
    "MetricEstimationResult",
    "PredictiveSignal",
    "SignalValidationResult",
    "distinguish_budget_from_daily_spend",
    "estimate_intelligence",
    "estimate_metric",
    "forecast_impressions",
    "normalize_metric_evidence",
    "project_budget",
    "validate_signal_against_ground_truth",
]
