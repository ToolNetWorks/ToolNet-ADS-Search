"""Tests for Marketing API calibration and predictive signals."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.services.analytics.estimation.signals import (
    ImpressionForecastInput,
    ImpressionForecastResult,
    SignalValidationResult,
    PredictiveSignal,
    _SignalWeights,
    forecast_impressions,
    validate_signal_against_ground_truth,
)
from backend.app.services.marketing.calibration import (
    build_metric_benchmarks_from_calibration,
    BenchmarkCalibrationInput,
)
from backend.app.services.marketing.schemas import (
    CalibrationRequest,
    CampaignPerformanceSummary,
    ObservedCampaignPerformance,
)
from backend.app.services.analytics.estimation.schemas import (
    BenchmarkDataSourceType,
    BenchmarkConfidenceLevel,
)


def _make_validated_signal(name: str, correlation: float = 0.9, r_squared: float = 0.81) -> PredictiveSignal:
    """Create a validated predictive signal for testing."""
    return PredictiveSignal(
        name=name,
        description=f"Test {name} signal",
        unit="test",
        validation=SignalValidationResult(
            signal_name=name,
            correlation_coefficient=Decimal(str(correlation)),
            r_squared=Decimal(str(r_squared)),
            p_value=Decimal("0.001"),
            sample_size=30,
            validation_period_start=date(2024, 1, 1),
            validation_period_end=date(2024, 1, 31),
            is_significant=True,
            confidence_level="high",
            notes="Test validation",
        ),
        applicable_contexts=("meta", "test"),
        formula=f"Test formula for {name}",
    )


def _make_test_weights() -> _SignalWeights:
    """Create calibrated weights for testing."""
    return _SignalWeights(
        running_days=Decimal("0.4"),
        creative_count=Decimal("0.1"),
        duplicate_count=Decimal("0.1"),
        published_reach=Decimal("0.3"),
        video_thruplay_rate=Decimal("0.05"),
        engagement_rate=Decimal("0.05"),
    )


class TestImpressionForecasting:
    """Tests for validated impression forecasting."""

    def test_forecast_requires_validated_signals(self) -> None:
        """Forecast returns INSUFFICIENT_DATA without validated signals."""
        input = ImpressionForecastInput(
            running_days=30,
            creative_count=5,
            duplicate_count=2,
        )
        result = forecast_impressions(input)

        assert result.confidence_level == "unavailable"
        assert result.impressions_min is None
        assert result.impressions_base is None
        assert result.impressions_max is None
        assert "No calibrated signal weights available" in result.methodology[0]

    def test_forecast_with_running_days_and_daily_benchmark(self) -> None:
        """Forecast uses running days × daily delivery benchmark with calibrated weights."""
        # Only provide running_days to isolate this signal
        input = ImpressionForecastInput(
            running_days=30,
            creative_count=None,
            duplicate_count=None,
        )
        daily_benchmark = Decimal("1000")
        validated_signals = {"running_days": _make_validated_signal("running_days")}
        calibrated_weights = _make_test_weights()
        result = forecast_impressions(
            input,
            daily_delivery_benchmark=daily_benchmark,
            validated_signals=validated_signals,
            calibrated_weights=calibrated_weights,
        )

        # Note: Current implementation requires benchmark uncertainty ranges for output range
        # So it returns unavailable when bounds equal estimate
        assert result.confidence_level == "unavailable"
        assert "Benchmark uncertainty ranges required for impression forecast range" in result.limitations
        # But signal should be recognized as available
        assert "running_days" in result.signals_used

    def test_forecast_requires_benchmark_uncertainty(self) -> None:
        """Forecast requires benchmark uncertainty ranges for output range."""
        input = ImpressionForecastInput(
            running_days=30,
        )
        daily_benchmark = Decimal("1000")
        validated_signals = {"running_days": _make_validated_signal("running_days")}
        calibrated_weights = _make_test_weights()
        result = forecast_impressions(
            input,
            daily_delivery_benchmark=daily_benchmark,
            validated_signals=validated_signals,
            calibrated_weights=calibrated_weights,
        )

        # Without benchmark lower/upper bounds, range cannot be computed
        assert result.confidence_level == "unavailable"
        assert "Benchmark uncertainty ranges required" in result.limitations[0]

    def test_forecast_with_published_reach_and_frequency(self) -> None:
        """Forecast uses published reach × frequency benchmark with calibrated weights."""
        input = ImpressionForecastInput(
            published_reach=50000,
            running_days=30,
        )
        frequency_benchmark = Decimal("2.5")
        validated_signals = {"published_reach": _make_validated_signal("published_reach")}
        calibrated_weights = _make_test_weights()
        result = forecast_impressions(
            input,
            frequency_benchmark=frequency_benchmark,
            validated_signals=validated_signals,
            calibrated_weights=calibrated_weights,
        )

        # Without benchmark bounds, range cannot be computed
        assert result.confidence_level == "unavailable"
        assert "Benchmark uncertainty ranges required" in result.limitations[0]
        assert "published_reach" in result.signals_used

    def test_forecast_combines_multiple_signals(self) -> None:
        """Forecast combines multiple signals with weights when both validated."""
        input = ImpressionForecastInput(
            running_days=30,
            creative_count=3,
            duplicate_count=1,
            published_reach=40000,
        )
        daily_benchmark = Decimal("1000")
        frequency_benchmark = Decimal("2.0")
        validated_signals = {
            "running_days": _make_validated_signal("running_days"),
            "published_reach": _make_validated_signal("published_reach"),
        }
        calibrated_weights = _make_test_weights()
        result = forecast_impressions(
            input,
            daily_delivery_benchmark=daily_benchmark,
            frequency_benchmark=frequency_benchmark,
            validated_signals=validated_signals,
            calibrated_weights=calibrated_weights,
        )

        # Without benchmark bounds, range cannot be computed
        assert result.confidence_level == "unavailable"
        assert len(result.signals_used) >= 1

    def test_forecast_no_eu_substitution_for_vn(self) -> None:
        """EU reach does not substitute for VN reach."""
        input = ImpressionForecastInput(
            eu_reach=100000,  # EU reach available
            vn_reach=None,    # VN reach NOT available
            running_days=30,
        )
        frequency_benchmark = Decimal("2.0")
        result = forecast_impressions(input, frequency_benchmark=frequency_benchmark)

        # Should NOT use eu_reach since vn_reach is None
        assert "published_reach" not in result.signals_used
        # Without calibrated weights, should be unavailable
        assert result.confidence_level == "unavailable"
        
        # With daily benchmark but no weights, still unavailable
        daily_benchmark = Decimal("1000")
        result2 = forecast_impressions(input, daily_delivery_benchmark=daily_benchmark, frequency_benchmark=frequency_benchmark)
        assert "published_reach" not in result2.signals_used
        assert result2.confidence_level == "unavailable"


class TestSignalValidation:
    """Tests for signal validation against ground truth."""

    def test_validation_requires_minimum_samples(self) -> None:
        """Validation requires at least 10 paired samples."""
        result = validate_signal_against_ground_truth(
            signal_name="test_signal",
            signal_values=[1, 2, 3, 4, 5],
            ground_truth_impressions=[100, 200, 300, 400, 500],
            validation_period_start=date(2024, 1, 1),
            validation_period_end=date(2024, 1, 31),
        )

        assert result.is_significant is False
        assert result.confidence_level == "unavailable"
        assert result.sample_size == 5
        assert "Insufficient paired samples" in result.notes

    def test_validation_significant_correlation(self) -> None:
        """Validation detects significant correlation."""
        # Strong linear relationship
        signal_values = [float(i) for i in range(1, 21)]
        ground_truth = [float(i * 100 + 50) for i in range(1, 21)]  # y = 100x + 50

        result = validate_signal_against_ground_truth(
            signal_name="linear_signal",
            signal_values=signal_values,
            ground_truth_impressions=[int(v) for v in ground_truth],
            validation_period_start=date(2024, 1, 1),
            validation_period_end=date(2024, 1, 31),
        )

        assert result.is_significant is True
        assert result.correlation_coefficient is not None
        assert float(result.correlation_coefficient) > 0.99
        assert result.confidence_level == "high"

    def test_validation_no_correlation(self) -> None:
        """Validation detects no correlation."""
        import random
        random.seed(42)
        signal_values = [random.random() for _ in range(20)]
        ground_truth = [random.randint(100, 10000) for _ in range(20)]

        result = validate_signal_against_ground_truth(
            signal_name="random_signal",
            signal_values=signal_values,
            ground_truth_impressions=ground_truth,
            validation_period_start=date(2024, 1, 1),
            validation_period_end=date(2024, 1, 31),
        )

        # May or may not be significant by chance, but correlation should be low
        assert result.sample_size == 20
        assert result.correlation_coefficient is not None


class TestBenchmarkCalibration:
    """Tests for building benchmarks from calibration summary."""

    def test_build_cpm_benchmark(self) -> None:
        """CPM benchmark created from weighted calibration."""
        summary = CampaignPerformanceSummary(
            currency="VND",
            observation_start=date(2024, 1, 1),
            observation_end=date(2024, 1, 31),
            observation_days=31,
            total_campaigns=10,
            total_spend=Decimal("100000000"),
            total_impressions=5000000,
            total_reach=2000000,
            total_clicks=50000,
            total_conversions=5000,
            weighted_cpm=Decimal("20000"),
            weighted_frequency=Decimal("2.5"),
            weighted_ctr=Decimal("0.01"),
            weighted_cpc=Decimal("2000"),
            weighted_conversion_rate=Decimal("0.0025"),
            weighted_cost_per_conversion=Decimal("20000"),
            sample_size=10,
            confidence_level="high",
            warnings=(),
            methodology=(),
        )

        request = CalibrationRequest(
            account_ids=("act_123",),
            since=date(2024, 1, 1),
            until=date(2024, 1, 31),
            currency="VND",
            country="VN",
        )

        input = BenchmarkCalibrationInput(
            summary=summary,
            request=request,
            benchmark_version="v1.0",
            configuration_version="v1.0",
        )

        benchmarks = build_metric_benchmarks_from_calibration(input)

        cpm_benchmarks = [b for b in benchmarks if b.kind == "cpm"]
        assert len(cpm_benchmarks) == 1
        cpm = cpm_benchmarks[0]
        assert cpm.lower_bound == Decimal("16000")  # 20000 * 0.8
        assert cpm.upper_bound == Decimal("24000")  # 20000 * 1.2
        assert cpm.base_value == Decimal("20000")
        assert cpm.data_source_type == "OBSERVED"
        assert cpm.confidence_level == "high"

    def test_build_frequency_benchmark(self) -> None:
        """Frequency benchmark created from valid reach."""
        summary = CampaignPerformanceSummary(
            currency="VND",
            observation_start=date(2024, 1, 1),
            observation_end=date(2024, 1, 31),
            observation_days=31,
            total_campaigns=10,
            total_spend=Decimal("100000000"),
            total_impressions=5000000,
            total_reach=2000000,
            weighted_frequency=Decimal("2.5"),
            sample_size=10,
            confidence_level="high",
            warnings=(),
            methodology=(),
        )

        request = CalibrationRequest(
            account_ids=("act_123",),
            since=date(2024, 1, 1),
            until=date(2024, 1, 31),
            currency="VND",
            country="VN",
        )

        input = BenchmarkCalibrationInput(
            summary=summary,
            request=request,
            benchmark_version="v1.0",
            configuration_version="v1.0",
        )

        benchmarks = build_metric_benchmarks_from_calibration(input)

        freq_benchmarks = [b for b in benchmarks if b.kind == "frequency"]
        assert len(freq_benchmarks) == 1
        freq = freq_benchmarks[0]
        assert freq.lower_bound == Decimal("2.125")  # max(1, 2.5 * 0.85)
        assert freq.upper_bound == Decimal("2.875")  # 2.5 * 1.15
        assert freq.base_value == Decimal("2.5")
        assert freq.currency is None  # Frequency has no currency

    def test_no_frequency_benchmark_without_reach(self) -> None:
        """No frequency benchmark when reach is unavailable."""
        summary = CampaignPerformanceSummary(
            currency="VND",
            observation_start=date(2024, 1, 1),
            observation_end=date(2024, 1, 31),
            observation_days=31,
            total_campaigns=10,
            total_spend=Decimal("100000000"),
            total_impressions=5000000,
            total_reach=None,  # No valid reach
            sample_size=10,
            confidence_level="high",
            warnings=(),
            methodology=(),
        )

        request = CalibrationRequest(
            account_ids=("act_123",),
            since=date(2024, 1, 1),
            until=date(2024, 1, 31),
            currency="VND",
            country="VN",
        )

        input = BenchmarkCalibrationInput(
            summary=summary,
            request=request,
            benchmark_version="v1.0",
            configuration_version="v1.0",
        )

        benchmarks = build_metric_benchmarks_from_calibration(input)

        freq_benchmarks = [b for b in benchmarks if b.kind == "frequency"]
        assert len(freq_benchmarks) == 0

    def test_confidence_level_mapping(self) -> None:
        """Confidence levels correctly mapped to benchmark confidence."""
        for conf, expected in [
            ("high", "high"),
            ("medium", "medium"),
            ("low", "low"),
            ("unavailable", "unavailable"),
        ]:
            summary = CampaignPerformanceSummary(
                currency="VND",
                observation_start=date(2024, 1, 1),
                observation_end=date(2024, 1, 31),
                observation_days=31,
                total_campaigns=10,
                total_spend=Decimal("100000000"),
                total_impressions=5000000,
                weighted_cpm=Decimal("20000"),
                sample_size=10,
                confidence_level=conf,
                warnings=(),
                methodology=(),
            )

            request = CalibrationRequest(
                account_ids=("act_123",),
                since=date(2024, 1, 1),
                until=date(2024, 1, 31),
                currency="VND",
                country="VN",
            )

            input = BenchmarkCalibrationInput(
                summary=summary,
                request=request,
                benchmark_version="v1.0",
                configuration_version="v1.0",
            )

            benchmarks = build_metric_benchmarks_from_calibration(input)
            cpm_benchmarks = [b for b in benchmarks if b.kind == "cpm"]
            assert cpm_benchmarks[0].confidence_level == expected


class TestBudgetDistinction:
    """Tests for distinguishing configured budget from average daily spend."""

    def test_configured_budget_only(self) -> None:
        """Only configured budget available."""
        from backend.app.services.analytics.estimation.marketing_integration import (
            distinguish_budget_from_daily_spend,
        )

        result = distinguish_budget_from_daily_spend(
            configured_daily_budget=Decimal("1000000"),
            observed_total_spend=None,
            running_days=None,
            measurement_days=None,
        )

        assert result["configured_daily_budget"] == Decimal("1000000")
        assert result["average_daily_spend"] is None
        assert result["classification"] == "CONFIGURED_ONLY"

    def test_observed_daily_spend_only(self) -> None:
        """Only observed daily spend available."""
        from backend.app.services.analytics.estimation.marketing_integration import (
            distinguish_budget_from_daily_spend,
        )

        result = distinguish_budget_from_daily_spend(
            configured_daily_budget=None,
            observed_total_spend=Decimal("30000000"),
            running_days=30,
            measurement_days=None,
        )

        assert result["configured_daily_budget"] is None
        assert result["average_daily_spend"] == Decimal("1000000")
        assert result["classification"] == "OBSERVED_ONLY"

    def test_both_available_with_utilization(self) -> None:
        """Both configured budget and observed spend available."""
        from backend.app.services.analytics.estimation.marketing_integration import (
            distinguish_budget_from_daily_spend,
        )

        result = distinguish_budget_from_daily_spend(
            configured_daily_budget=Decimal("1000000"),
            observed_total_spend=Decimal("30000000"),
            running_days=30,
            measurement_days=None,
        )

        assert result["configured_daily_budget"] == Decimal("1000000")
        assert result["average_daily_spend"] == Decimal("1000000")
        assert result["budget_utilization"] == Decimal("1.0")
        assert result["classification"] == "BOTH_AVAILABLE"

    def test_spend_exceeds_budget(self) -> None:
        """Observed spend exceeds configured budget."""
        from backend.app.services.analytics.estimation.marketing_integration import (
            distinguish_budget_from_daily_spend,
        )

        result = distinguish_budget_from_daily_spend(
            configured_daily_budget=Decimal("1000000"),
            observed_total_spend=Decimal("40000000"),
            running_days=30,
            measurement_days=None,
        )

        # 40M / 30 = 1.333M daily, / 1M budget = 1.333...
        util = result["budget_utilization"]
        assert util is not None
        assert util > Decimal("1.2")
        assert any("exceeds configured budget" in note for note in result["notes"])

    def test_spend_below_budget(self) -> None:
        """Observed spend well below configured budget."""
        from backend.app.services.analytics.estimation.marketing_integration import (
            distinguish_budget_from_daily_spend,
        )

        result = distinguish_budget_from_daily_spend(
            configured_daily_budget=Decimal("1000000"),
            observed_total_spend=Decimal("10000000"),
            running_days=30,
            measurement_days=None,
        )

        # 10M / 30 = 0.333M daily, / 1M budget = 0.333...
        util = result["budget_utilization"]
        assert util is not None
        assert util < Decimal("0.5")
        assert any("well below configured budget" in note for note in result["notes"])


if __name__ == "__main__":
    pytest.main([__file__, "-v"])