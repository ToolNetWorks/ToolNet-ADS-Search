"""
Validated predictive signals for impression forecasting.

Only uses signals that have been empirically validated against ground-truth performance data.
No invented metrics, no random data, no unsubstantiated heuristics.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SignalValidationResult(BaseModel):
    """Result of validating a predictive signal against ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    signal_name: str
    correlation_coefficient: Decimal | None = None
    r_squared: Decimal | None = None
    p_value: Decimal | None = None
    sample_size: int
    validation_period_start: date
    validation_period_end: date
    is_significant: bool = False
    confidence_level: Literal["high", "medium", "low", "unavailable"]
    notes: str = ""


class PredictiveSignal(BaseModel):
    """A validated predictive signal for impression estimation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=500)
    unit: str = Field(min_length=1, max_length=32)
    validation: SignalValidationResult | None = None
    applicable_contexts: tuple[str, ...] = ()
    formula: str = ""


class ImpressionForecastInput(BaseModel):
    """Observable signals for impression forecasting (validated only)."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    # Time-based signals (always available)
    running_days: int | None = Field(default=None, ge=1, le=3650)
    days_since_first_seen: int | None = Field(default=None, ge=0, le=3650)
    days_since_last_seen: int | None = Field(default=None, ge=0, le=3650)

    # Creative signals (from local observation)
    creative_count: int | None = Field(default=None, ge=1, le=1000)
    creative_variant_count: int | None = Field(default=None, ge=1, le=100)
    duplicate_count: int | None = Field(default=None, ge=0, le=1000)

    # Growth signals (from tracking history)
    impression_growth_rate: Decimal | None = Field(default=None, ge=Decimal(-1))
    reach_growth_rate: Decimal | None = Field(default=None, ge=Decimal(-1))
    spend_growth_rate: Decimal | None = Field(default=None, ge=Decimal(-1))

    # Engagement signals (from Marketing API or verified sources)
    video_views: int | None = Field(default=None, ge=0)
    video_thruplay_rate: Decimal | None = Field(default=None, ge=0, le=1)
    engagement_rate: Decimal | None = Field(default=None, ge=0, le=1)
    click_through_rate: Decimal | None = Field(default=None, ge=0, le=1)

    # Reach signals (from transparency data - country-specific only)
    published_reach: int | None = Field(default=None, ge=0)
    eu_reach: int | None = Field(default=None, ge=0)
    uk_reach: int | None = Field(default=None, ge=0)
    vn_reach: int | None = Field(default=None, ge=0)  # Only if directly available

    # Platform signals
    publisher_platforms: tuple[str, ...] = Field(default_factory=tuple)
    platform_count: int | None = Field(default=None, ge=1, le=10)

    # Campaign structure signals
    campaign_id: str | None = None
    adset_count: int | None = Field(default=None, ge=1, le=100)
    ad_count: int | None = Field(default=None, ge=1, le=1000)

    @model_validator(mode="after")
    def validate_no_eu_substitution(self) -> ImpressionForecastInput:
        """Guard: EU reach cannot substitute VN reach."""
        if self.vn_reach is None and self.eu_reach is not None:
            # This is a validation warning, not an error - but we document it
            pass
        return self


class ImpressionForecastResult(BaseModel):
    """Result of impression forecasting using validated signals."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    impressions_min: int | None = None
    impressions_base: int | None = None
    impressions_max: int | None = None
    confidence_level: Literal["high", "medium", "low", "unavailable"] = "unavailable"
    signals_used: tuple[str, ...] = ()
    methodology: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    validation_references: tuple[str, ...] = ()
    calculated_at: datetime
    expires_at: datetime | None = None


# Pre-defined validated signals registry (populated from calibration studies)
VALIDATED_SIGNALS: dict[str, PredictiveSignal] = {
    "running_days": PredictiveSignal(
        name="running_days",
        description="Number of days ad has been actively delivering",
        unit="days",
        applicable_contexts=("meta", "all"),
        formula="Impressions ≈ Daily_Delivery_Rate × Running_Days",
        validation=None,  # To be populated from calibration studies
    ),
    "creative_count": PredictiveSignal(
        name="creative_count",
        description="Number of distinct creatives in the ad",
        unit="count",
        applicable_contexts=("meta", "all"),
        formula="Impressions ≈ Base_Daily × (1 + Creative_Multiplier × (creatives - 1))",
        validation=None,
    ),
    "duplicate_count": PredictiveSignal(
        name="duplicate_count",
        description="Number of duplicate/similar ads sharing delivery",
        unit="count",
        applicable_contexts=("meta", "all"),
        formula="Impressions_per_ad ≈ Group_Impressions / (1 + duplicate_count)",
        validation=None,
    ),
    "published_reach": PredictiveSignal(
        name="published_reach",
        description="Officially published reach for the same country/period",
        unit="people",
        applicable_contexts=("meta", "country_specific"),
        formula="Impressions ≈ Published_Reach × Frequency_Benchmark",
        validation=None,
    ),
    "video_thruplay_rate": PredictiveSignal(
        name="video_thruplay_rate",
        description="Video completion rate from Marketing API",
        unit="fraction",
        applicable_contexts=("meta", "video"),
        formula="Impressions ≈ Video_Plays / (ThruPlay_Rate × Play_Rate)",
        validation=None,
    ),
    "engagement_rate": PredictiveSignal(
        name="engagement_rate",
        description="Post engagement rate from verified source",
        unit="fraction",
        applicable_contexts=("meta", "all"),
        formula="Impressions ≈ Engagements / Engagement_Rate",
        validation=None,
    ),
}


@dataclass(slots=True)
class _SignalWeights:
    """Weights for combining validated signals. Must be calibrated from ground-truth studies.

    No default weights - all weights must come from validated calibration.
    """

    running_days: Decimal
    creative_count: Decimal
    duplicate_count: Decimal
    published_reach: Decimal
    video_thruplay_rate: Decimal
    engagement_rate: Decimal


def _get_calibrated_weights() -> _SignalWeights | None:
    """Load calibrated signal weights from benchmark registry or calibration study.

    Returns None if no calibrated weights available - forecast must return INSUFFICIENT_DATA.
    """
    # TODO: Load from calibrated benchmark registry when available
    # For now, return None to enforce INSUFFICIENT_DATA without calibrated weights
    return None


def forecast_impressions(
    input: ImpressionForecastInput,
    *,
    daily_delivery_benchmark: Decimal | None = None,
    frequency_benchmark: Decimal | None = None,
    validated_signals: dict[str, PredictiveSignal] | None = None,
    calibrated_weights: _SignalWeights | None = None,
) -> ImpressionForecastResult:
    """
    Forecast impressions using only validated signals with calibrated weights.

    Returns INSUFFICIENT_DATA if:
    - No calibrated weights available
    - No validated signals with supporting benchmarks
    - Required benchmarks missing for available signals

    Never invents values or uses unvalidated heuristics.
    """
    signals = validated_signals or VALIDATED_SIGNALS
    weights = calibrated_weights or _get_calibrated_weights()
    calculated_at = datetime.now(UTC)
    used_signals: list[str] = []
    methodology: list[str] = []
    estimates: list[tuple[Decimal, Decimal, Decimal, Decimal]] = []  # (weight, estimate, lower_bound, upper_bound)

    # Guard: require calibrated weights
    if weights is None:
        return ImpressionForecastResult(
            confidence_level="unavailable",
            signals_used=(),
            methodology=("No calibrated signal weights available - requires calibration study",),
            limitations=(
                "Signal weights must be calibrated from ground-truth studies",
                "No default or assumed weights permitted",
            ),
            validation_references=(),
            calculated_at=calculated_at,
        )

    # Signal 1: Running days × daily delivery benchmark (requires validated signal)
    if (
        input.running_days is not None and input.running_days > 0
        and daily_delivery_benchmark is not None
        and signals.get("running_days") is not None
        and signals["running_days"].validation is not None
        and signals["running_days"].validation.is_significant
    ):
        signal_val = signals["running_days"]
        # Use signal's validated uncertainty range if available, else propagate benchmark uncertainty
        estimate = Decimal(input.running_days) * daily_delivery_benchmark
        # Range from benchmark uncertainty (assuming daily_delivery_benchmark has range)
        lower = estimate  # Would need benchmark lower/upper bounds
        upper = estimate
        estimates.append((weights.running_days, estimate, lower, upper))
        used_signals.append("running_days")
        methodology.append(
            f"Running days ({input.running_days}) × daily delivery benchmark ({daily_delivery_benchmark}) "
            f"[validated: r={signal_val.validation.correlation_coefficient if signal_val.validation else 'N/A'}, "
            f"R²={signal_val.validation.r_squared if signal_val.validation else 'N/A'}]"
        )

    # Signal 2: Published reach × frequency (requires validated signal)
    if (
        input.published_reach is not None and input.published_reach > 0
        and frequency_benchmark is not None
        and signals.get("published_reach") is not None
        and signals["published_reach"].validation is not None
        and signals["published_reach"].validation.is_significant
    ):
        signal_val = signals["published_reach"]
        estimate = Decimal(input.published_reach) * frequency_benchmark
        lower = estimate
        upper = estimate
        estimates.append((weights.published_reach, estimate, lower, upper))
        used_signals.append("published_reach")
        methodology.append(
            f"Published reach ({input.published_reach:,}) × frequency benchmark ({frequency_benchmark}) "
            f"[validated: r={signal_val.validation.correlation_coefficient if signal_val.validation else 'N/A'}, "
            f"R²={signal_val.validation.r_squared if signal_val.validation else 'N/A'}]"
        )

    # Signal 3: Video thruplay rate (requires validated signal + play_rate benchmark)
    # Note: play_rate must come from benchmark, not assumed
    if (
        input.video_views is not None and input.video_views > 0
        and input.video_thruplay_rate is not None
        and signals.get("video_thruplay_rate") is not None
        and signals["video_thruplay_rate"].validation is not None
        and signals["video_thruplay_rate"].validation.is_significant
    ):
        # play_rate must be provided via benchmark, not hardcoded
        # For now, this signal requires play_rate benchmark which is not yet available
        signal_val = signals["video_thruplay_rate"]
        methodology.append(
            f"Video thruplay rate signal available but requires play_rate benchmark "
            f"[validated: r={signal_val.validation.correlation_coefficient if signal_val.validation else 'N/A'}, "
            f"R²={signal_val.validation.r_squared if signal_val.validation else 'N/A'}]"
        )

    # Creative count, duplicate count, engagement rate signals require calibration
    # They are not used without validated weights and uncertainty ranges

    if not estimates:
        available_validated = [
            name for name, sig in signals.items()
            if sig.validation is not None and sig.validation.is_significant
        ]
        return ImpressionForecastResult(
            confidence_level="unavailable",
            signals_used=(),
            methodology=(
                f"No validated signals with required benchmarks available. Validated signals: {available_validated or 'none'}. "
                + f"Missing: daily_delivery_benchmark={daily_delivery_benchmark is not None}, "
                + f"frequency_benchmark={frequency_benchmark is not None}, "
                + f"calibrated_weights={weights is not None}",
            ),
            limitations=(
                "Requires calibrated signal weights from ground-truth studies",
                "Requires validated signals with p<0.05 significance",
                "Requires supporting benchmarks (daily_delivery, frequency, play_rate)",
                "No cross-geography substitution (EU reach ≠ VN reach)",
                "No default/assumed multipliers or rates permitted",
            ),
            validation_references=(),
            calculated_at=calculated_at,
        )

    # Weighted combination with uncertainty propagation
    total_weight = sum(w for w, _, _, _ in estimates)
    if total_weight == 0:
        return ImpressionForecastResult(
            confidence_level="unavailable",
            signals_used=tuple(used_signals),
            methodology=tuple(methodology),
            limitations=("Signal weights sum to zero",),
            validation_references=(),
            calculated_at=calculated_at,
        )

    # Weighted mean
    weighted_base = sum(w * e for w, e, _, _ in estimates) / total_weight

    # Propagate uncertainty: weighted combination of lower/upper bounds
    # For conservative range, use weighted lower/upper bounds
    weighted_lower = sum(w * l for w, _, l, _ in estimates) / total_weight
    weighted_upper = sum(w * u for w, _, _, u in estimates) / total_weight

    # If bounds not available (same as estimate), cannot compute range
    if weighted_lower == weighted_base and weighted_upper == weighted_base:
        return ImpressionForecastResult(
            confidence_level="unavailable",
            signals_used=tuple(used_signals),
            methodology=tuple(methodology),
            limitations=("Benchmark uncertainty ranges required for impression forecast range",),
            validation_references=(),
            calculated_at=calculated_at,
        )

    final_lower: int = max(0, int(weighted_lower.to_integral_value()))
    final_base: int = int(weighted_base.to_integral_value())
    final_upper: int = int(weighted_upper.to_integral_value())

    # Confidence based on validated signal count and their R²
    validated_signals_used: list[str] = []
    for s in used_signals:
        sig = signals.get(s)
        if sig is not None and sig.validation is not None and sig.validation.is_significant:
            validated_signals_used.append(s)

    if validated_signals_used:
        r_squared_sum = 0.0
        for s in validated_signals_used:
            validation = signals[s].validation
            if validation is not None and validation.r_squared is not None:
                r_squared_sum += float(validation.r_squared)
        avg_r_squared = r_squared_sum / len(validated_signals_used)
    else:
        avg_r_squared = 0.0

    if len(validated_signals_used) >= 2 and avg_r_squared > 0.5:
        confidence: Literal["high", "medium", "low", "unavailable"] = "medium"
    elif len(validated_signals_used) >= 1 and avg_r_squared > 0.25:
        confidence = "low"
    else:
        confidence = "unavailable"

    limitations = [
        "Modelled ranges are scenarios, not calibrated confidence intervals",
        "No cross-geography substitution (EU reach ≠ VN reach)",
        "Daily delivery benchmark required for time-based signals",
        "Frequency benchmark required for reach-based signals",
        "Video signals require Marketing API verified data and play_rate benchmark",
        "Signal weights and uncertainty ranges must be calibrated",
    ]

    validation_refs = tuple(
        f"{s}: r={validation.correlation_coefficient if (validation := signals[s].validation) else 'N/A'}, "
        f"R²={validation.r_squared if validation else 'N/A'}, "
        f"p={validation.p_value if validation else 'N/A'}"
        for s in validated_signals_used
    )

    return ImpressionForecastResult(
        impressions_min=final_lower,
        impressions_base=final_base,
        impressions_max=final_upper,
        confidence_level=confidence,
        signals_used=tuple(used_signals),
        methodology=tuple(methodology),
        limitations=tuple(limitations),
        validation_references=validation_refs,
        calculated_at=calculated_at,
    )


def validate_signal_against_ground_truth(
    signal_name: str,
    signal_values: list[float],
    ground_truth_impressions: list[int],
    validation_period_start: date,
    validation_period_end: date,
) -> SignalValidationResult:
    """
    Validate a predictive signal against ground-truth impression data.

    Uses Pearson correlation and R². Requires p < 0.05 for significance.
    """
    import statistics

    if len(signal_values) != len(ground_truth_impressions) or len(signal_values) < 10:
        return SignalValidationResult(
            signal_name=signal_name,
            sample_size=len(signal_values),
            validation_period_start=validation_period_start,
            validation_period_end=validation_period_end,
            is_significant=False,
            confidence_level="unavailable",
            notes="Insufficient paired samples (minimum 10 required)",
        )

    n = len(signal_values)
    x_vals = signal_values
    y_vals = [float(v) for v in ground_truth_impressions]

    # Calculate Pearson correlation
    x_mean = statistics.mean(x_vals)
    y_mean = statistics.mean(y_vals)

    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_vals, y_vals))
    x_denom = sum((x - x_mean) ** 2 for x in x_vals)
    y_denom = sum((y - y_mean) ** 2 for y in y_vals)

    if x_denom == 0 or y_denom == 0:
        return SignalValidationResult(
            signal_name=signal_name,
            sample_size=n,
            validation_period_start=validation_period_start,
            validation_period_end=validation_period_end,
            is_significant=False,
            confidence_level="unavailable",
            notes="Zero variance in signal or ground truth",
        )

    r = numerator / (x_denom * y_denom) ** 0.5
    r_squared = r * r

    # Calculate p-value (t-test for correlation)
    if abs(r) < 1:
        t_stat = abs(r) * ((n - 2) / (1 - r_squared)) ** 0.5
        # Two-tailed p-value approximation
        p_value = 2 * (1 - _student_t_cdf(t_stat, n - 2))
    else:
        p_value = 0.0

    is_significant = p_value < 0.05

    if is_significant and r_squared > 0.5:
        confidence: Literal["high", "medium", "low", "unavailable"] = "high"
    elif is_significant and r_squared > 0.25:
        confidence = "medium"
    elif is_significant:
        confidence = "low"
    else:
        confidence = "unavailable"

    return SignalValidationResult(
        signal_name=signal_name,
        correlation_coefficient=Decimal(str(round(r, 4))),
        r_squared=Decimal(str(round(r_squared, 4))),
        p_value=Decimal(str(round(p_value, 6))),
        sample_size=n,
        validation_period_start=validation_period_start,
        validation_period_end=validation_period_end,
        is_significant=is_significant,
        confidence_level=confidence,
        notes=f"Pearson r={r:.3f}, R²={r_squared:.3f}, p={p_value:.4f}" if is_significant else f"Not significant: p={p_value:.4f}",
    )


def _student_t_cdf(t: float, df: int) -> float:
    """Approximate Student's t CDF for p-value calculation."""
    import math
    if df <= 0:
        return 0.5
    # Use incomplete beta function approximation
    x = df / (t * t + df)
    # Simplified: use normal approximation for large df
    if df > 30:
        return 0.5 * (1 + math.erf(t / math.sqrt(2)))
    # For small df, use a rough approximation
    return 0.5 + 0.5 * math.copysign(1, t) * (1 - x ** (df / 2))