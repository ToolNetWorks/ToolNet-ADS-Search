"""Extend the accepted estimator with source-aware cost/performance scenarios."""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from typing import Literal

from backend.app.schemas.analytics import (
    AdAnalytics,
    AnalyticsMetric,
    BudgetProjection,
    BudgetTarget,
    CostMetrics,
    EstimatedMetrics,
    PerformanceMetrics,
    SourceMetricState,
)
from backend.app.schemas.metrics import MetricComparisonContext, SourceMetric
from backend.app.services.analytics.estimation.arithmetic import (
    available,
    combine,
    unavailable,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.budget_scenario import (
    reference_budget_scenario,
)
from backend.app.services.analytics.estimation.calculator import estimate_metric

BenchmarkKind = Literal["daily_budget", "cpm", "frequency", "ctr", "conversation_rate", "cpc", "cost_per_conversation"]


def estimate_intelligence(
    *, source_metrics: Sequence[SourceMetric], context: MetricComparisonContext,
    benchmarks: BenchmarkRegistry, calculated_at: datetime,
    publisher_platform: str | None = None, active_days: int | None = None,
    retention_expires_at: datetime | None = None, target: BudgetTarget | None = None,
) -> AdAnalytics:
    if calculated_at.tzinfo is None or calculated_at.utcoffset() is None:
        raise ValueError("Calculation timestamp must be timezone-aware.")
    now = calculated_at.astimezone(UTC)
    compatible = tuple(item for item in source_metrics if (
        item.source_provider == context.source_provider and item.metric_scope == context.metric_scope
        and (item.currency is None or item.currency == context.currency)
        and item.observed_at <= now
    ))
    scope = context.metric_scope
    source_by_name: dict[str, SourceMetric] = {item.metric_name: item for item in compatible}
    if len(source_by_name) != len(compatible):
        raise ValueError("Ambiguous source metrics require explicit resolution.")
    expired = retention_expires_at is not None and retention_expires_at <= now
    if expired or scope.period_end is None or scope.period_end > now.date():
        reason = "evidence_retention_expired" if expired else "incomplete_measurement_period"
        empty = AdAnalytics(comparison_context=context, updated_at=now, benchmark_fingerprint=benchmarks.fingerprint)
        payload = empty.model_dump()
        for group_name in ("estimated_metrics", "cost_metrics", "performance_metrics"):
            for name in payload[group_name]:
                payload[group_name][name] = unavailable(reason).model_dump()
        return AdAnalytics.model_validate(payload)

    def source(name: str, unit: str, *, money: bool = False) -> AnalyticsMetric:
        item = source_by_name.get(name)
        currency = context.currency if money else None
        if item is None:
            return unavailable(f"missing_source_{name}", unit=unit, currency=currency)
        if item.data_quality == "unverified":
            return unavailable("unverified_source_evidence", unit=unit, currency=currency)
        if scope.period_end is None or scope.period_end > item.observed_at.date():
            return unavailable("incomplete_measurement_period", unit=unit, currency=currency)
        if retention_expires_at is not None and retention_expires_at <= now:
            return unavailable("evidence_retention_expired", unit=unit, currency=currency)
        if item.lower_bound is None or item.upper_bound is None:
            return unavailable("incomplete_source_range", unit=unit, currency=currency)
        with localcontext() as decimal_context:
            decimal_context.prec = 60
            midpoint = (item.lower_bound + item.upper_bound) / Decimal(2)
        return available(item.lower_bound, midpoint, item.upper_bound, unit=unit, currency=currency,
            classification=item.metric_classification, references=(item.evidence_reference,),
            methodology=f"Source {name}; Base uses range midpoint when not exact.", expires_at=retention_expires_at)

    selected = {}

    def benchmark(kind: BenchmarkKind, unit: str, *, money: bool = False) -> AnalyticsMetric:
        currency = context.currency if money else None
        item, reason = benchmarks.resolve(kind=kind, context=context, calculated_at=now, publisher_platform=publisher_platform,
                                          budget_purpose="ad_estimate" if kind == "daily_budget" else None,
                                          require_conversion_basis=kind == "conversation_rate")
        if item is None:
            return unavailable(reason, unit=unit, currency=currency)
        selected[kind] = item
        divisor = Decimal(100) if item.rate_unit == "percent" else Decimal(1)
        expiry = min(item.valid_until, retention_expires_at) if retention_expires_at is not None else item.valid_until
        return available(item.lower_bound / divisor, item.scenario_base / divisor, item.upper_bound / divisor,
            unit=unit, currency=currency, references=(item.source_reference,), is_benchmark=True,
            confidence=item.confidence_level, source_label="Mốc tham chiếu đã xác minh",
            methodology=f"Evidenced {kind} benchmark {item.benchmark_version}/{item.configuration_version}; "
                + ("Base supplied." if item.base_value is not None else "Base is range midpoint assumption."),
            expires_at=expiry)

    def choose(primary: AnalyticsMetric, fallback: AnalyticsMetric) -> AnalyticsMetric:
        if primary.status == "AVAILABLE":
            return primary
        if fallback.status == "AVAILABLE":
            return fallback
        return fallback.model_copy(update={"reason_codes":tuple(sorted(set(primary.reason_codes + fallback.reason_codes)))})

    impressions = source("impressions", "impressions")
    reach = source("reach", "people")
    if reach.status != "AVAILABLE" and scope.geographic_scope == "region:EU":
        reach = choose(source("eu_total_reach", "people"), reach)
    source_impressions, source_reach = impressions, reach
    source_spend = source("spend", "currency", money=True)
    observed_frequency = combine(source_impressions, source_reach, operation="divide", unit="ratio",
        methodology="Frequency = source Impressions / source Reach.")
    observed_cpm = combine(source_spend, source_impressions, operation="divide", unit="currency_per_1000_impressions",
        currency=context.currency, scale=Decimal(1000), methodology="CPM = source Spend / source Impressions × 1000.")
    source_frequency = source("frequency", "ratio")
    source_cpm = source("cpm", "currency_per_1000_impressions", money=True)
    frequency = choose(source_frequency, choose(observed_frequency, benchmark("frequency", "ratio")))
    cpm = choose(source_cpm, choose(observed_cpm, benchmark("cpm", "currency_per_1000_impressions", money=True)))
    impressions = choose(impressions, combine(reach, frequency, operation="multiply", unit="impressions",
        methodology="Impressions = Reach × Frequency; exact matching measurement scope."))

    daily_reference = benchmark("daily_budget", "currency_per_day", money=True)
    model_spend = source_spend
    delivery_cost_known = impressions.status == "AVAILABLE" and cpm.status == "AVAILABLE"
    if active_days is not None and active_days > 0 and not delivery_cost_known:
        duration = available(Decimal(active_days), Decimal(active_days), Decimal(active_days), unit="days",
                             references=("observed_active_duration",), methodology="Ngày chạy quan sát, tính cả hai đầu.")
        model_spend = choose(source_spend, combine(daily_reference, duration, operation="multiply", unit="currency",
                             currency=context.currency, methodology="Ngân sách ngày tham chiếu × số ngày chạy quan sát."))
    impressions = choose(impressions, combine(model_spend, cpm, operation="divide", scale=Decimal(1000),
                         unit="impressions", methodology="Chi tiêu / CPM × 1.000."))
    # Reuse the accepted spend/reach engine when its verified source-impressions port applies.
    original_impressions = source_by_name.get("impressions")
    legacy: dict[str, AnalyticsMetric] = {}
    metric_names: tuple[Literal["spend", "reach"], ...] = ("spend", "reach")
    for name in metric_names:
        if name == "spend" and (source_cpm.status == "AVAILABLE" or observed_cpm.status == "AVAILABLE"):
            continue
        if name == "reach" and (source_frequency.status == "AVAILABLE" or observed_frequency.status == "AVAILABLE"):
            continue
        estimate = estimate_metric(metric_name=name, impressions=original_impressions, context=context,
            benchmarks=benchmarks, calculated_at=now, retention_expires_at=retention_expires_at, publisher_platform=publisher_platform)
        if estimate.estimation_status != "COMPUTED" or estimate.lower_bound is None or estimate.upper_bound is None:
            continue
        assert estimate.benchmark is not None and original_impressions is not None
        assert original_impressions.lower_bound is not None and original_impressions.upper_bound is not None
        with localcontext() as decimal_context:
            decimal_context.prec = 60
            midpoint = (original_impressions.lower_bound + original_impressions.upper_bound) / Decimal(2)
            base = midpoint * estimate.benchmark.scenario_base / Decimal(1000) if name == "spend" else midpoint / estimate.benchmark.scenario_base
        legacy[name] = available(estimate.lower_bound, min(estimate.upper_bound, max(estimate.lower_bound, base)), estimate.upper_bound,
            unit="currency" if name == "spend" else "people", currency=estimate.currency,
            references=estimate.evidence_references, methodology=estimate.formula_version + "; Base uses evidenced benchmark or midpoint.",
            expires_at=estimate.expires_at)

    reach = choose(reach, legacy.get("reach", combine(impressions, frequency, operation="divide", unit="people",
        methodology="Reach = Impressions / Frequency; conservative interval division.")))
    spend = choose(model_spend, legacy.get("spend", combine(impressions, cpm,
        operation="multiply", scale=Decimal("0.001"), unit="currency", currency=context.currency,
        methodology="Spend = Impressions × CPM / 1000.")))
    if context.currency is None:
        spend = unavailable("missing_currency", unit="currency")
    frequency = choose(frequency, combine(impressions, reach, operation="divide", unit="ratio",
        methodology="Frequency = Impressions / Reach."))
    if frequency.scenarios is not None and frequency.scenarios.low < 1:
        scenario = frequency.scenarios
        frequency = unavailable("incompatible_frequency_evidence",unit="ratio") if scenario.high < 1 else available(
            Decimal(1),max(Decimal(1),scenario.base),scenario.high,unit="ratio",
            references=frequency.evidence_references,expires_at=frequency.expires_at,
            methodology="Frequency = Impressions / Reach; physical lower bound is one impression per reached person.")
    days = (scope.period_end - scope.period_start).days + 1 if scope.period_start and scope.period_end else 0
    days_metric = available(Decimal(days), Decimal(days), Decimal(days), unit="days", references=("explicit_measurement_period",),
        methodology="Inclusive measurement dates; not ad running days or first seen.") if days > 0 else unavailable("missing_measurement_period")
    daily = combine(spend, days_metric, operation="divide", unit="currency_per_day", currency=context.currency,
        methodology="Daily Spend = Spend / Measurement Days (inclusive).")
    if source_spend.status != "AVAILABLE" and model_spend.status == "AVAILABLE":
        daily = daily_reference
    else:
        daily = choose(daily, daily_reference)
    cost_reach = combine(spend, reach, operation="divide", unit="currency_per_person", currency=context.currency,
        methodology="Cost Per Reach = Spend / Reach.")
    cost_1000 = combine(spend, reach, operation="divide", scale=Decimal(1000), unit="currency_per_1000_people", currency=context.currency,
        methodology="Cost Per 1000 Reach = Spend / Reach × 1000.")
    cpm = choose(cpm, combine(spend, impressions, operation="divide",
        scale=Decimal(1000), unit="currency_per_1000_impressions", currency=context.currency,
        methodology="CPM = Spend / Impressions × 1000."))
    source_clicks = source("clicks", "clicks")
    observed_ctr = combine(source_clicks, source_impressions, operation="divide", unit="fraction",
        methodology="CTR = source Clicks / source Impressions.")
    ctr = choose(source("ctr", "fraction"), choose(observed_ctr, benchmark("ctr", "fraction")))
    clicks = choose(source_clicks, combine(impressions, ctr, operation="multiply", unit="clicks",
        methodology="Clicks = Impressions × CTR (fraction, not percent)."))
    ctr = choose(ctr, combine(clicks, impressions, operation="divide", unit="fraction",
        methodology="CTR = Clicks / Impressions."))
    source_conversations = source("conversations", "conversations")
    observed_conversion = combine(source_conversations, source_reach, operation="divide", unit="fraction",
        methodology="Conversation Conversion Rate = source Conversations / source Reach.")
    reported_rate = source("conversation_rate", "fraction")
    conversion = choose(reported_rate, choose(observed_conversion, benchmark("conversation_rate", "fraction")))
    if reported_rate.status == "AVAILABLE":
        basis = source_by_name["conversation_rate"].conversion_basis
    elif observed_conversion.status == "AVAILABLE":
        basis = "reach"
    else:
        rate_benchmark = selected.get("conversation_rate")
        basis = rate_benchmark.conversion_basis if rate_benchmark else None
    conversion_volume = clicks if basis == "clicks" else reach if basis == "reach" else unavailable("missing_conversion_basis")
    conversations = choose(source_conversations, combine(conversion_volume, conversion, operation="multiply", unit="conversations",
        methodology=f"Conversions = {basis} × CVR."))
    conversion = choose(conversion, combine(conversations, reach, operation="divide", unit="fraction",
        methodology="Conversation Conversion Rate = Conversations / Reach."))
    conversion = conversion.model_copy(update={"conversion_basis": basis})
    cpc = choose(source("cpc", "currency_per_click", money=True), choose(combine(spend, clicks, operation="divide", unit="currency_per_click",
        currency=context.currency, methodology="CPC = Spend / Clicks."), benchmark("cpc", "currency_per_click", money=True)))
    cost_conversation = choose(source("cost_per_conversation", "currency_per_conversation", money=True), choose(combine(spend, conversations,
        operation="divide", unit="currency_per_conversation", currency=context.currency,
        methodology="Cost Per Conversation = Spend / Conversations."), benchmark("cost_per_conversation", "currency_per_conversation", money=True)))
    for name, rate in (("ctr", ctr), ("conversation_rate", conversion)):
        if rate.upper_bound is not None and rate.upper_bound > 1:
            if name == "ctr":
                ctr = unavailable("incompatible_rate_evidence", unit="fraction")
            else:
                conversion = unavailable("incompatible_rate_evidence", unit="fraction")
    display_metrics = []
    for item in source_metrics:
        if item.source_provider != context.source_provider or item.observed_at > now or (item.currency is not None and item.currency != context.currency):
            continue
        status: Literal["AVAILABLE", "UNVERIFIED", "INSUFFICIENT_DATA"] = "AVAILABLE"
        reasons: tuple[str, ...] = ()
        if item.lower_bound is None or item.upper_bound is None:
            status, reasons = "INSUFFICIENT_DATA", ("incomplete_source_range",)
        elif item.data_quality != "verified":
            status, reasons = "UNVERIFIED", ("unverified_source_evidence",)
        display_metrics.append(SourceMetricState(**item.model_dump(),status=status,reason_codes=reasons))
    result = AdAnalytics(comparison_context=context, source_metrics=tuple(display_metrics),
        estimated_metrics=EstimatedMetrics(estimated_total_spend=spend, estimated_daily_spend=daily,
            estimated_impressions=impressions, estimated_reach=reach, estimated_frequency=frequency),
        cost_metrics=CostMetrics(estimated_cpm=cpm, estimated_cost_per_reach=cost_reach,
            estimated_cost_per_1000_reach=cost_1000, estimated_cpc=cpc, estimated_cost_per_conversation=cost_conversation),
        performance_metrics=PerformanceMetrics(estimated_ctr=ctr, estimated_clicks=clicks,
            estimated_conversations=conversations, estimated_conversation_rate=conversion),
        updated_at=now, benchmark_fingerprint=benchmarks.fingerprint)
    values = result.metric_values()
    available_values = [item for item in values if item.status == "AVAILABLE"]
    expiries = [item.expires_at for item in available_values if item.expires_at is not None]
    budget_scenario = None
    if spend.status != "AVAILABLE":
        budget_scenario = reference_budget_scenario(
            context=context, benchmarks=benchmarks, now=now, active_days=active_days,
            publisher_platform=publisher_platform, cpm=cpm, frequency=frequency,
            retention_expires_at=retention_expires_at,
        )
    if budget_scenario and budget_scenario.spend.expires_at:
        expiries.append(budget_scenario.spend.expires_at)
    used_metrics = {"daily_budget": daily, "cpm": cpm, "frequency": frequency, "ctr": ctr,
                    "conversation_rate": conversion, "cpc": cpc, "cost_per_conversation": cost_conversation}
    result = result.model_copy(update={
        "running_days_used": active_days,
        "calculation_mode": "ESTIMATED" if any(m.calculation_mode == "ESTIMATED" for m in available_values) else "SOURCE" if available_values else "INSUFFICIENT_DATA",
        "data_quality": "AVAILABLE" if len(available_values) == len(values) else "PARTIAL" if available_values else "INSUFFICIENT_DATA",
        "evidence": tuple(sorted({reference for item in available_values for reference in item.evidence_references})),
        "calculation_methodology": tuple(sorted({item.methodology for item in available_values if item.methodology})),
        "expires_at": min(expiries) if expiries else retention_expires_at,
        "budget_scenario": budget_scenario,
        "benchmark_configuration":tuple(item.model_dump(mode="json") for kind, item in selected.items()
            if item.source_reference in used_metrics[kind].evidence_references),
    })
    return result.model_copy(update={"budget_projection": project_budget(result, target=target, evaluated_at=now)})


def project_budget(analytics: AdAnalytics, *, target: BudgetTarget | None, evaluated_at: datetime) -> BudgetProjection:
    if target is None:
        return BudgetProjection()
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("Projection timestamp must be timezone-aware.")
    if analytics.comparison_context is None:
        return BudgetProjection(target=target,projected_budget=unavailable("missing_comparison_context",unit="currency"))
    costs = {"reach": analytics.cost_metrics.estimated_cost_per_reach,
        "clicks": analytics.cost_metrics.estimated_cpc,
        "conversations": analytics.cost_metrics.estimated_cost_per_conversation}
    cost = costs[target.metric]
    expected_unit = {"reach":"currency_per_person","clicks":"currency_per_click","conversations":"currency_per_conversation"}[target.metric]
    if cost.status == "AVAILABLE" and (cost.unit != expected_unit or cost.currency != analytics.comparison_context.currency):
        return BudgetProjection(target=target,projected_budget=unavailable("incompatible_projection_unit_or_currency",unit="currency"))
    if cost.expires_at is not None and cost.expires_at <= evaluated_at:
        return BudgetProjection(target=target, projected_budget=unavailable("projection_evidence_expired", unit="currency", currency=cost.currency))
    if cost.currency is None:
        return BudgetProjection(target=target, projected_budget=unavailable("missing_currency", unit="currency"))
    amount = available(target.amount, target.amount, target.amount, unit=target.metric,
        references=("caller_supplied_budget_target",), methodology="Caller-supplied simulation target.")
    budget = combine(amount, cost, operation="multiply", unit="currency", currency=cost.currency,
        methodology=f"Projected Budget = Target {target.metric.title()} × Cost Per {target.metric.title()}.")
    if budget.status == "AVAILABLE":
        budget = budget.model_copy(update={"classification": "SIMULATED_BUDGET", "calculation_mode": "SIMULATED"})
    return BudgetProjection(target=target, projected_budget=budget)
