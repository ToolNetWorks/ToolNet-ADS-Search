"""Conservative Decimal interval arithmetic for evidenced analytics inputs."""

from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Literal

from backend.app.schemas.analytics import AnalyticsMetric, ScenarioValues

MAX_AMOUNT = Decimal("999999999999999999.999999")


def unavailable(reason: str, *, unit: str = "unknown", currency: str | None = None) -> AnalyticsMetric:
    return AnalyticsMetric(reason_codes=(reason,), unit=unit, currency=currency)


def available(
    low: Decimal, base: Decimal, high: Decimal, *, unit: str, currency: str | None = None,
    classification: Literal["SOURCE_REPORTED", "SOURCE_ESTIMATED", "TOOLNET_ESTIMATED", "SIMULATED_BUDGET"] = "TOOLNET_ESTIMATED",
    references: tuple[str, ...], methodology: str, expires_at: datetime | None = None,
) -> AnalyticsMetric:
    if not all(value.is_finite() for value in (low, base, high)) or not 0 <= low <= base <= high <= MAX_AMOUNT:
        return unavailable("estimated_range_exceeds_supported_precision", unit=unit, currency=currency)
    quantum = Decimal(1) if unit in {"impressions", "people", "clicks", "conversations"} else Decimal("0.000001")
    with localcontext() as ctx:
        ctx.prec = 60
        low = low.quantize(quantum, rounding=ROUND_FLOOR)
        high = high.quantize(quantum, rounding=ROUND_CEILING)
        base = min(high, max(low, base.quantize(quantum)))
    return AnalyticsMetric(value=base, lower_bound=low, upper_bound=high,
        scenarios=ScenarioValues(low=low, base=base, high=high), unit=unit, currency=currency,
        classification=classification, status="AVAILABLE", reason_codes=(),
        evidence_references=references, methodology=methodology, expires_at=expires_at)


def combine(
    left: AnalyticsMetric, right: AnalyticsMetric, *, operation: Literal["multiply", "divide"],
    unit: str, currency: str | None = None, scale: Decimal = Decimal(1), methodology: str,
) -> AnalyticsMetric:
    if left.scenarios is None or right.scenarios is None:
        return AnalyticsMetric(unit=unit, currency=currency, reason_codes=tuple(sorted(set(
            left.reason_codes + right.reason_codes
        ))) or ("missing_dependency",))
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
    return available(low, base, high, unit=unit, currency=currency,
        references=tuple(sorted(set(left.evidence_references + right.evidence_references))),
        methodology=methodology, expires_at=min(expiry) if expiry else None)
