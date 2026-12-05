"""
Integration layer connecting Marketing API calibration with estimation engine.

Provides calibrated benchmarks and validated impression forecasts for ads.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    from backend.app.repositories.metric_evidence import MetricEvidenceRepository
    from backend.app.schemas.metrics import MetricComparisonContext
    from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
    from backend.app.services.analytics.estimation.schemas import MetricBenchmark
    from backend.app.services.marketing.calibration import (
        build_metric_benchmarks_from_calibration,
        BenchmarkCalibrationInput,
    )
    from backend.app.services.marketing.client import MarketingCalibrationService
    from backend.app.services.marketing.schemas import CalibrationRequest, CalibrationResult

from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.signals import (
    ImpressionForecastInput,
    ImpressionForecastResult,
    forecast_impressions,
)


class MarketingIntegrationService:
    """
    Service to integrate Marketing API calibration into the estimation pipeline.

    - Calibrates benchmarks from authorized ad accounts
    - Provides validated impression forecasts for ads lacking source impressions
    - Distinguishes configured budget from average daily spend
    """

    def __init__(
        self,
        *,
        marketing_service: MarketingCalibrationService | None = None,
        benchmark_registry: BenchmarkRegistry | None = None,
    ) -> None:
        self.marketing_service = marketing_service or MarketingCalibrationService()
        self.benchmark_registry = benchmark_registry or BenchmarkRegistry()

    async def aclose(self) -> None:
        await self.marketing_service.aclose()

    async def calibrate_and_register_benchmarks(
        self,
        request: "CalibrationRequest",
        *,
        benchmark_version: str,
        configuration_version: str,
    ) -> tuple["CalibrationResult", tuple["MetricBenchmark", ...]]:
        """
        Calibrate benchmarks from Marketing API and convert to registry format.

        Returns calibration result and benchmark records ready for DB persistence.
        """
        from backend.app.services.marketing.calibration import (
            build_metric_benchmarks_from_calibration,
            BenchmarkCalibrationInput,
        )

        result = await self.marketing_service.calibrate_from_accounts(request)

        if result.calibration_summary is None:
            return result, ()

        # Build benchmark records
        input = BenchmarkCalibrationInput(
            summary=result.calibration_summary,
            request=request,
            benchmark_version=benchmark_version,
            configuration_version=configuration_version,
        )
        benchmarks = build_metric_benchmarks_from_calibration(input)

        return result, benchmarks

    async def get_validated_impression_forecast(
        self,
        *,
        advertisement_id: UUID,
        context: MetricComparisonContext,
        evidence_repo: MetricEvidenceRepository,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        publisher_platform: str | None = None,
    ) -> ImpressionForecastResult:
        """
        Generate impression forecast using only validated signals.

        Loads observable signals from ad evidence and tracking history.
        Returns INSUFFICIENT_DATA if no validated signals available.
        """
        # Load ad baseline for observable signals
        from backend.app.repositories.history import HistoryRepository
        from backend.app.db.session import session_transaction

        async with session_transaction() as session:
            history_repo = HistoryRepository(session)
            baseline = await history_repo.get_authorized_ad_baseline(
                advertisement_id=advertisement_id,
                permitted_providers=permitted_providers,
                provider_allowed_countries=provider_allowed_countries,
                evaluated_at=evaluated_at,
            )

            # Load metric evidence for engagement signals
            evidence = await evidence_repo.load_authorized_batch(
                advertisement_ids=[advertisement_id],
                context=context,
                permitted_providers=permitted_providers,
                provider_allowed_countries=provider_allowed_countries,
                evaluated_at=evaluated_at,
            )

        if baseline is None:
            return ImpressionForecastResult(
                confidence_level="unavailable",
                signals_used=(),
                methodology=("Ad baseline not found",),
                limitations=("Cannot forecast without ad metadata",),
                validation_references=(),
                calculated_at=evaluated_at,
            )

        # Build forecast input from observable signals
        forecast_input = self._build_forecast_input(
            baseline=baseline,
            evidence=evidence,
            context=context,
            publisher_platform=publisher_platform,
        )

        # Get benchmarks for daily delivery and frequency
        daily_delivery = self._get_daily_delivery_benchmark(context, evaluated_at, publisher_platform)
        frequency = self._get_frequency_benchmark(context, evaluated_at, publisher_platform)

        # Generate forecast
        return forecast_impressions(
            forecast_input,
            daily_delivery_benchmark=daily_delivery,
            frequency_benchmark=frequency,
        )

    def _build_forecast_input(
        self,
        baseline: Any,
        evidence: list[Any],
        context: MetricComparisonContext,
        publisher_platform: str | None,
    ) -> ImpressionForecastInput:
        """Build forecast input from ad baseline and evidence."""
        # Running days from status and dates
        running_days = None
        if baseline.status and baseline.start_date and baseline.end_date:
            from backend.app.utils.running_duration import compute_verified_running_days
            running_days = compute_verified_running_days(
                status=baseline.status,
                start_date=baseline.start_date,
                end_date=baseline.end_date,
                as_of=datetime.now(UTC),
                status_observed_at=baseline.last_seen_at,
            )

        # Creative signals
        creative_count = baseline.ad_variant_count
        if creative_count is None and baseline.creative_variants is not None:
            creative_count = len(baseline.creative_variants)

        duplicate_count = baseline.duplicate_count
        if duplicate_count is None and baseline.collation_id and baseline.collation_count:
            duplicate_count = baseline.collation_count - 1

        # Published reach (country-specific only)
        published_reach = None
        vn_reach = None
        eu_reach = None
        uk_reach = None

        # Extract from transparency data if available
        # This would come from the ad's transparency fields
        # For now, we don't substitute EU for VN

        # Platform signals
        publisher_platforms = tuple(baseline.publisher_platforms or ())
        platform_count = len(publisher_platforms) if publisher_platforms else None

        # Engagement signals from evidence
        video_views = None
        video_thruplay_rate = None
        engagement_rate = None
        ctr = None

        for ev in evidence:
            if ev.metric.metric_name == "video_plays":
                video_views = int(ev.metric.upper_bound or 0)
            elif ev.metric.metric_name == "video_thruplay_rate":
                video_thruplay_rate = ev.metric.upper_bound
            elif ev.metric.metric_name == "engagement_rate":
                engagement_rate = ev.metric.upper_bound
            elif ev.metric.metric_name == "ctr":
                ctr = ev.metric.upper_bound

        return ImpressionForecastInput(
            running_days=running_days,
            creative_count=creative_count,
            duplicate_count=duplicate_count,
            published_reach=published_reach,
            vn_reach=vn_reach,
            eu_reach=eu_reach,
            uk_reach=uk_reach,
            video_views=video_views,
            video_thruplay_rate=video_thruplay_rate,
            engagement_rate=engagement_rate,
            click_through_rate=ctr,
            publisher_platforms=publisher_platforms,
            platform_count=platform_count,
        )

    def _get_daily_delivery_benchmark(
        self,
        context: MetricComparisonContext,
        evaluated_at: datetime,
        publisher_platform: str | None,
    ) -> Decimal | None:
        """Get daily delivery benchmark (impressions per day) from registry."""
        # This would resolve a "daily_impressions" benchmark kind
        # Currently not in the benchmark kinds - would need to be added
        # For now, return None to indicate unavailable
        return None

    def _get_frequency_benchmark(
        self,
        context: MetricComparisonContext,
        evaluated_at: datetime,
        publisher_platform: str | None,
    ) -> Decimal | None:
        """Get frequency benchmark from registry."""
        benchmark, _ = self.benchmark_registry.resolve(
            kind="frequency",
            context=context,
            calculated_at=evaluated_at,
            publisher_platform=publisher_platform,
        )
        if benchmark is not None:
            return benchmark.scenario_base
        return None


def distinguish_budget_from_daily_spend(
    *,
    configured_daily_budget: Decimal | None,
    observed_total_spend: Decimal | None,
    running_days: int | None,
    measurement_days: int | None,
) -> dict[str, Any]:
    """
    Distinguish configured budget from average daily spend.

    Returns explicit classification for each metric.
    """
    result = {
        "configured_daily_budget": None,
        "average_daily_spend": None,
        "budget_utilization": None,
        "classification": "INSUFFICIENT_DATA",
        "notes": [],
    }

    # Configured daily budget (from Marketing API or ad account settings)
    if configured_daily_budget is not None and configured_daily_budget > 0:
        result["configured_daily_budget"] = configured_daily_budget
        result["notes"].append("Configured daily budget from ad account settings")

    # Average daily spend (observed total / running days)
    if observed_total_spend is not None and observed_total_spend > 0 and running_days is not None and running_days > 0:
        avg_daily = observed_total_spend / Decimal(running_days)
        result["average_daily_spend"] = avg_daily
        result["notes"].append(f"Average daily spend = {observed_total_spend} / {running_days} running days")

    # Budget utilization
    if result["configured_daily_budget"] is not None and result["average_daily_spend"] is not None:
        utilization = result["average_daily_spend"] / result["configured_daily_budget"]
        result["budget_utilization"] = utilization
        if utilization > Decimal("1.2"):
            result["notes"].append("Spend exceeds configured budget (possible shared budget or budget changes)")
        elif utilization < Decimal("0.5"):
            result["notes"].append("Spend well below configured budget (possible pacing or delivery issues)")

    # Classification
    if result["configured_daily_budget"] is not None and result["average_daily_spend"] is not None:
        result["classification"] = "BOTH_AVAILABLE"
    elif result["configured_daily_budget"] is not None:
        result["classification"] = "CONFIGURED_ONLY"
    elif result["average_daily_spend"] is not None:
        result["classification"] = "OBSERVED_ONLY"

    return result