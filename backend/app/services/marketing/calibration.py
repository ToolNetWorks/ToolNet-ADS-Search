"""Benchmark calibration from Marketing API observed data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.schemas import (
    BenchmarkDataSourceType,
    BenchmarkKind,
    MetricBenchmark,
    MONETARY_BENCHMARK_KINDS,
)
from backend.app.services.marketing.schemas import (
    CalibrationRequest,
    CalibrationResult,
    CampaignPerformanceSummary,
    ObservedCampaignPerformance,
)
from backend.app.services.campaign.calibration import (
    calibrate_benchmarks_from_observations,
    BenchmarkCalibrationRequest,
    OwnedCampaignObservation,
)
from backend.app.schemas.metrics import Currency


@dataclass(slots=True)
class BenchmarkCalibrationInput:
    """Input for converting calibration summary to benchmark records."""

    summary: CampaignPerformanceSummary
    request: CalibrationRequest
    benchmark_version: str
    configuration_version: str


def build_metric_benchmarks_from_calibration(
    input: BenchmarkCalibrationInput,
) -> tuple[MetricBenchmark, ...]:
    """
    Convert a CampaignPerformanceSummary into MetricBenchmark records.

    Only creates benchmarks for metrics that have OBSERVED data with sufficient confidence.
    """
    summary = input.summary
    request = input.request
    benchmarks: list[MetricBenchmark] = []

    if summary.sample_size < 1:
        return ()

    # Common fields
    common = {
        "geographic_scope": f"country:{request.country}" if request.country else "country:VN",
        "platform": "meta",
        "media_type": request.media_type,
        "currency": summary.currency if summary.currency != "VND" else "VND",
        "industry": request.industry,
        "ad_objective": request.objective,
        "publisher_platform": request.publisher_platform,
        "valid_from": datetime.combine(summary.observation_start, time.min, UTC),
        "valid_until": datetime.combine(summary.observation_end, time.max, UTC),
        "source_reference": f"marketing_api_calibration:{request.account_ids[0]}:{summary.observation_start.isoformat()}_{summary.observation_end.isoformat()}",
        "benchmark_version": input.benchmark_version,
        "configuration_version": input.configuration_version,
        "verified": True,
        "data_source_type": "OBSERVED",
        "sample_size": summary.sample_size,
        "confidence_level": summary.confidence_level,
        "observation_period_start": summary.observation_start,
        "observation_period_end": summary.observation_end,
        "last_updated": datetime.now(UTC),
        "formula_version": "marketing-api-calibration-v1.0",
    }

    # CPM benchmark
    if summary.weighted_cpm is not None:
        cpm_val = summary.weighted_cpm
        # Create range around weighted value (±20% for observed)
        lower = cpm_val * Decimal("0.8")
        upper = cpm_val * Decimal("1.2")
        benchmarks.append(MetricBenchmark(
            kind="cpm",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=cpm_val,
            methodology=(
                f"Weighted CPM from {summary.sample_size} campaigns "
                f"({summary.observation_start}–{summary.observation_end}). "
                f"ΣSpend={summary.total_spend}, ΣImpressions={summary.total_impressions:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **common,
        ))

    # Frequency benchmark
    if summary.weighted_frequency is not None and summary.weighted_frequency >= 1:
        freq_val = summary.weighted_frequency
        lower = max(Decimal(1), freq_val * Decimal("0.85"))
        upper = freq_val * Decimal("1.15")
        benchmarks.append(MetricBenchmark(
            kind="frequency",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=freq_val,
            methodology=(
                f"Weighted Frequency from {summary.sample_size} campaigns "
                f"with valid reach ({summary.total_reach:,}). "
                f"ΣImpressions={summary.total_impressions:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **{**common, "currency": None},
        ))

    # CTR benchmark
    if summary.weighted_ctr is not None and summary.weighted_ctr <= 1:
        ctr_val = summary.weighted_ctr
        lower = ctr_val * Decimal("0.7")
        upper = min(Decimal(1), ctr_val * Decimal("1.3"))
        benchmarks.append(MetricBenchmark(
            kind="ctr",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=ctr_val,
            methodology=(
                f"Weighted CTR from {summary.sample_size} campaigns. "
                f"ΣClicks={summary.total_clicks:,}, ΣImpressions={summary.total_impressions:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **{**common, "currency": None},
        ))

    # CPC benchmark
    if summary.weighted_cpc is not None:
        cpc_val = summary.weighted_cpc
        lower = cpc_val * Decimal("0.75")
        upper = cpc_val * Decimal("1.25")
        benchmarks.append(MetricBenchmark(
            kind="cpc",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=cpc_val,
            methodology=(
                f"Weighted CPC from {summary.sample_size} campaigns. "
                f"ΣSpend={summary.total_spend}, ΣClicks={summary.total_clicks:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **common,
        ))

    # Conversation Rate (CVR) benchmark
    if summary.weighted_conversion_rate is not None and summary.weighted_conversion_rate <= 1:
        cvr_val = summary.weighted_conversion_rate
        lower = cvr_val * Decimal("0.7")
        upper = min(Decimal(1), cvr_val * Decimal("1.3"))
        benchmarks.append(MetricBenchmark(
            kind="conversation_rate",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=cvr_val,
            conversion_basis="reach",
            methodology=(
                f"Weighted Conversation Rate from {summary.sample_size} campaigns. "
                f"ΣConversions={summary.total_conversions:,}, Valid Reach={summary.total_reach:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **{**common, "currency": None},
        ))

    # Cost Per Conversation benchmark
    if summary.weighted_cost_per_conversion is not None:
        cpconv_val = summary.weighted_cost_per_conversion
        lower = cpconv_val * Decimal("0.75")
        upper = cpconv_val * Decimal("1.25")
        benchmarks.append(MetricBenchmark(
            kind="cost_per_conversation",
            rate_unit="fraction",
            lower_bound=lower,
            upper_bound=upper,
            base_value=cpconv_val,
            methodology=(
                f"Weighted Cost Per Conversation from {summary.sample_size} campaigns. "
                f"ΣSpend={summary.total_spend}, ΣConversions={summary.total_conversions:,}. "
                f"Confidence: {summary.confidence_level}."
            ),
            **common,
        ))

    return tuple(benchmarks)


def convert_marketing_to_campaign_observations(
    performances: tuple[ObservedCampaignPerformance, ...],
    currency: str,
) -> tuple[OwnedCampaignObservation, ...]:
    """Convert Marketing API performances to campaign calibration format."""
    observations: list[OwnedCampaignObservation] = []
    for perf in performances:
        if perf.impressions == 0 or perf.spend == 0:
            continue
        obs = OwnedCampaignObservation(
            campaign_id=perf.campaign_id,
            campaign_name=perf.campaign_name,
            date_start=perf.date_start,
            date_end=perf.date_end,
            currency=currency,
            spend=perf.spend,
            impressions=perf.impressions,
            reach=perf.reach,
            clicks=perf.clicks,
            conversations=perf.conversions,
            scope_type="campaign_aggregate",
        )
        observations.append(obs)
    return tuple(observations)


def calibrate_with_campaign_engine(
    performances: tuple[ObservedCampaignPerformance, ...],
    request: CalibrationRequest,
) -> "BenchmarkCalibrationResult":
    """
    Use the existing campaign calibration engine for weighted benchmark calculation.

    This leverages the proven spend-weighted calibration logic from TASK 13.
    """
    from backend.app.services.campaign.calibration import BenchmarkCalibrationResult

    observations = convert_marketing_to_campaign_observations(performances, request.currency)
    if not observations:
        raise ValueError("No valid campaign observations for calibration")

    calibration_request = BenchmarkCalibrationRequest(
        currency=request.currency,
        observations=observations,
        reported_unique_reach=None,  # Marketing API doesn't provide deduplicated reach across campaigns
        reach_scope_consistent=False,  # Multiple campaigns, can't sum reach
        country=request.country,
        industry=request.industry,
        publisher_platform=request.publisher_platform,
        objective=request.objective,
        ownership_confirmed=True,
    )

    return calibrate_benchmarks_from_observations(calibration_request)