"""Conservative Decimal interval arithmetic for evidenced, benchmark, and simulated analytics."""

from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Literal

from backend.app.schemas.analytics import (
    AnalyticsConfidence,
    AnalyticsMetric,
    AnalyticsMetricClassification,
    MetricCalculationMode,
    ScenarioValues,
)

MAX_AMOUNT = Decimal("999999999999999999.999999")
_CONFIDENCE_RANK: dict[AnalyticsConfidence, int] = {
    "unavailable": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}
_RANK_TO_CONFIDENCE: dict[int, AnalyticsConfidence] = {
    value: key for key, value in _CONFIDENCE_RANK.items()
}


def lowest_confidence(*levels: AnalyticsConfidence | None) -> AnalyticsConfidence | None:
    present = [level for level in levels if level is not None]
    if not present:
        return None
    min_rank = min(_CONFIDENCE_RANK[level] for level in present)
    return _RANK_TO_CONFIDENCE[min_rank]


def unavailable(
    reason: str,
    *,
    unit: str = "unknown",
    currency: str | None = None,
    reasons: tuple[str, ...] | None = None,
) -> AnalyticsMetric:
    reason_tuple = reasons if reasons is not None else (reason,)
    return AnalyticsMetric(
        reason_codes=reason_tuple,
        unit=unit,
        currency=currency,
        confidence="unavailable",
    )


def available(
    low: Decimal,
    base: Decimal,
    high: Decimal,
    *,
    unit: str,
    currency: str | None = None,
    classification: AnalyticsMetricClassification = "TOOLNET_ESTIMATED",
    references: tuple[str, ...],
    methodology: str,
    expires_at: datetime | None = None,
    calculation_mode: MetricCalculationMode | None = None,
    is_benchmark: bool = False,
    confidence: AnalyticsConfidence | None = None,
    source_label: str | None = None,
) -> AnalyticsMetric:
    if not all(value.is_finite() for value in (low, base, high)) or not 0 <= low <= base <= high <= MAX_AMOUNT:
        return unavailable("estimated_range_exceeds_supported_precision", unit=unit, currency=currency)
    quantum = Decimal(1) if unit in {"impressions", "people", "clicks", "conversations"} else Decimal("0.000001")
    with localcontext() as ctx:
        ctx.prec = 60
        low = low.quantize(quantum, rounding=ROUND_FLOOR)
        high = high.quantize(quantum, rounding=ROUND_CEILING)
        base = min(high, max(low, base.quantize(quantum)))
    resolved_mode = calculation_mode
    if resolved_mode is None:
        if classification in {"SOURCE_REPORTED", "SOURCE_ESTIMATED"}:
            resolved_mode = "SOURCE"
        elif classification == "SIMULATED_BUDGET":
            resolved_mode = "SIMULATED"
        else:
            resolved_mode = "ESTIMATED"
    return AnalyticsMetric(
        value=base,
        lower_bound=low,
        upper_bound=high,
        scenarios=ScenarioValues(low=low, base=base, high=high),
        unit=unit,
        currency=currency,
        classification=classification,
        calculation_mode=resolved_mode,
        is_benchmark=is_benchmark or classification == "BENCHMARK",
        confidence=confidence,
        source_label=source_label,
        status="AVAILABLE",
        reason_codes=(),
        evidence_references=references,
        methodology=methodology,
        expires_at=expires_at,
    )


def _derive_combined_mode(
    left: AnalyticsMetric, right: AnalyticsMetric
) -> MetricCalculationMode:
    modes = {left.calculation_mode, right.calculation_mode}
    if "SIMULATED" in modes:
        return "SIMULATED"
    return "ESTIMATED"


def combine(
    left: AnalyticsMetric,
    right: AnalyticsMetric,
    *,
    operation: Literal["multiply", "divide"],
    unit: str,
    currency: str | None = None,
    scale: Decimal = Decimal(1),
    methodology: str,
    classification: AnalyticsMetricClassification | None = None,
    calculation_mode: MetricCalculationMode | None = None,
    is_benchmark: bool | None = None,
    confidence: AnalyticsConfidence | None = None,
    source_label: str | None = None,
) -> AnalyticsMetric:
    if left.scenarios is None or right.scenarios is None:
        combined_reasons = tuple(sorted(set(left.reason_codes + right.reason_codes))) or (
            "missing_dependency",
        )
        return unavailable(
            "missing_dependency",
            unit=unit,
            currency=currency,
            reasons=combined_reasons,
        )
    if left.currency is not None and right.currency is not None and left.currency != right.currency:
        return unavailable("incompatible_currency", unit=unit, currency=currency)
    a, b = left.scenarios, right.scenarios
    if operation == "divide" and b.low <= 0:
        return unavailable("zero_or_unbounded_denominator", unit=unit, currency=currency)
    with localcontext() as ctx:
        ctx.prec = 60
        if operation == "multiply":
            low, base, high = a.low * b.low, a.base * b.base, a.high * b.high
        else:
            low, base, high = a.low / b.high, a.base / b.base, a.high / b.low
        low, base, high = low * scale, base * scale, high * scale
    expiry = [value for value in (left.expires_at, right.expires_at) if value is not None]
    resolved_mode = calculation_mode or _derive_combined_mode(left, right)
    resolved_is_benchmark = (
        is_benchmark if is_benchmark is not None else (left.is_benchmark and right.is_benchmark)
    )
    resolved_classification: AnalyticsMetricClassification
    if classification is not None:
        resolved_classification = classification
    elif resolved_mode == "SIMULATED":
        resolved_classification = "SIMULATED_BUDGET"
    elif resolved_is_benchmark:
        resolved_classification = "BENCHMARK"
    else:
        resolved_classification = "TOOLNET_ESTIMATED"
    resolved_confidence = confidence or lowest_confidence(left.confidence, right.confidence)
    return available(
        low,
        base,
        high,
        unit=unit,
        currency=currency,
        classification=resolved_classification,
        calculation_mode=resolved_mode,
        is_benchmark=resolved_is_benchmark,
        confidence=resolved_confidence,
        source_label=source_label,
        references=tuple(sorted(set(left.evidence_references + right.evidence_references))),
        methodology=methodology,
        expires_at=min(expiry) if expiry else None,
    )
