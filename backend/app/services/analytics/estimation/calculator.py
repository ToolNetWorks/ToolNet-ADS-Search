"""Pure Decimal-based range calculations; no benchmarks or signals invented."""

from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Any, Literal

from backend.app.schemas.metrics import (
    REACH_FORMULA_VERSION,
    SPEND_FORMULA_VERSION,
    MetricComparisonContext,
    SourceMetric,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.schemas import MetricEstimationResult


def estimate_metric(
    *, metric_name: Literal["spend", "reach"], impressions: SourceMetric | None,
    context: MetricComparisonContext, benchmarks: BenchmarkRegistry, publisher_platform: str | None = None,
    calculated_at: datetime, retention_expires_at: datetime | None = None,
) -> MetricEstimationResult:
    if calculated_at.tzinfo is None or calculated_at.utcoffset() is None:
        raise ValueError("Calculation timestamp must be timezone-aware.")
    calculated_at = calculated_at.astimezone(UTC)
    base: dict[str, Any] = {
        "metric_name": metric_name, "currency": context.currency if metric_name == "spend" else None,
        "unit": "currency" if metric_name == "spend" else "people", "metric_scope": context.metric_scope,
        "source_provider": context.source_provider, "calculated_at": calculated_at,
        "formula_version": SPEND_FORMULA_VERSION if metric_name == "spend" else REACH_FORMULA_VERSION,
    }

    def insufficient(reason: str) -> MetricEstimationResult:
        return MetricEstimationResult(
            **base, metric_classification="INSUFFICIENT_DATA", estimation_status="INSUFFICIENT_DATA",
            data_quality="insufficient_data", reasons=(reason,),
            evidence_references=(impressions.evidence_reference,) if impressions is not None else (),
        )

    if impressions is None or impressions.metric_name != "impressions":
        return insufficient("missing_impressions_evidence")
    if impressions.metric_scope != context.metric_scope or impressions.source_provider != context.source_provider:
        return insufficient("incompatible_metric_scope_or_provider")
    if impressions.data_quality != "verified":
        return insufficient("unverified_impressions_evidence")
    if impressions.observed_at > calculated_at:
        return insufficient("future_metric_observation")
    if retention_expires_at is not None and retention_expires_at <= calculated_at:
        return insufficient("evidence_retention_expired")
    scope = context.metric_scope
    if scope.period_end is None or scope.period_end > impressions.observed_at.date():
        return insufficient("incomplete_measurement_period")
    if impressions.lower_bound is None or impressions.upper_bound is None:
        return insufficient("incomplete_impressions_range")
    if metric_name == "spend" and context.currency is None:
        return insufficient("missing_currency")
    benchmark, reason = benchmarks.delivery_benchmarks().resolve(
        kind="cpm" if metric_name == "spend" else "frequency", context=context, calculated_at=calculated_at, publisher_platform=publisher_platform,
    )
    if benchmark is None:
        return insufficient(reason)
    with localcontext() as decimal_context:
        decimal_context.prec = 60
        if metric_name == "spend":
            lower = impressions.lower_bound / Decimal(1000) * benchmark.lower_bound
            upper = impressions.upper_bound / Decimal(1000) * benchmark.upper_bound
            quantum = Decimal("0.000001")
            assumption = "Spend range = impressions range / 1000 * evidenced CPM range; no FX conversion."
        else:
            lower = impressions.lower_bound / benchmark.upper_bound
            upper = impressions.upper_bound / benchmark.lower_bound
            quantum = Decimal(1)
            assumption = "Reach range = impressions / frequency; lower rounded down, upper up; not exact unique people."
        if upper > Decimal("999999999999999999.999999"):
            return insufficient("estimated_range_exceeds_supported_precision")
        lower = lower.quantize(quantum, rounding=ROUND_FLOOR)
        upper = upper.quantize(quantum, rounding=ROUND_CEILING)
    expiry = min(value for value in (benchmark.valid_until, retention_expires_at) if value is not None)
    return MetricEstimationResult(
        **base, lower_bound=lower, upper_bound=upper, metric_classification="TOOLNET_ESTIMATED",
        estimation_status="COMPUTED", data_quality="verified_input_modelled_output",
        evidence_references=(impressions.evidence_reference, benchmark.source_reference),
        benchmark=benchmark, benchmark_version=benchmark.benchmark_version,
        configuration_version=benchmark.configuration_version, expires_at=expiry,
        assumptions=(assumption, "Benchmark and input have identical geography, platform and measurement period coverage."),
    )
