"""Isolate a published budget assumption from the advertisement's own metrics."""

from datetime import datetime
from decimal import Decimal

from backend.app.schemas.analytics import AnalyticsMetric, BudgetScenario
from backend.app.schemas.metrics import MetricComparisonContext
from backend.app.services.analytics.estimation.arithmetic import available, combine
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry


def reference_budget_scenario(
    *,
    context: MetricComparisonContext,
    benchmarks: BenchmarkRegistry,
    now: datetime,
    active_days: int | None,
    publisher_platform: str | None,
    cpm: AnalyticsMetric,
    frequency: AnalyticsMetric,
    retention_expires_at: datetime | None,
) -> BudgetScenario | None:
    if not active_days or active_days < 1 or context.currency is None:
        return None
    item, _ = benchmarks.resolve(
        kind="daily_budget",
        context=context,
        calculated_at=now,
        publisher_platform=publisher_platform,
        budget_purpose="simulation",
    )
    if item is None:
        return None
    expiry = (
        min(item.valid_until, retention_expires_at)
        if retention_expires_at
        else item.valid_until
    )
    daily = available(
        item.lower_bound,
        item.scenario_base,
        item.upper_bound,
        unit="currency_per_day",
        currency=context.currency,
        classification="SIMULATED_BUDGET",
        confidence=item.confidence_level,
        references=(item.source_reference,),
        methodology=item.methodology,
        expires_at=expiry,
    )
    days = Decimal(active_days)
    duration = available(
        days,
        days,
        days,
        unit="days",
        references=("observed_active_duration",),
        methodology="Số ngày chạy quan sát.",
    )
    spend = combine(
        daily,
        duration,
        operation="multiply",
        unit="currency",
        currency=context.currency,
        methodology="Ngân sách giả định mỗi ngày × số ngày quan sát.",
    )
    if spend.status != "AVAILABLE":
        return None
    impressions = combine(
        spend,
        cpm,
        operation="divide",
        scale=Decimal(1000),
        unit="impressions",
        methodology="Ngân sách mô phỏng / CPM × 1.000.",
    )
    reach = combine(
        impressions,
        frequency,
        operation="divide",
        unit="people",
        methodology="Lượt hiển thị mô phỏng / tần suất.",
    )
    return BudgetScenario(
        reference_updated_at=item.last_updated,
        daily_budget=daily,
        spend=spend,
        reach=reach,
        running_days=active_days,
        methodology=item.methodology,
    )
