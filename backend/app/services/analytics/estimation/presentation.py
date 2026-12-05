"""Compute the same analytics for authorized list and detail observations."""

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from backend.app.schemas.analytics import (
    ANALYTICS_VERSION,
    AdAnalytics,
    SourceMetricState,
    exact_metric,
)
from backend.app.schemas.metrics import MetricComparisonContext, SourceMetric
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.context import build_ad_analytics_context
from backend.app.services.analytics.estimation.intelligence import estimate_intelligence
from backend.app.services.analytics.estimation.normalization import (
    normalize_metric_evidence,
)
from backend.app.services.collector.source_metrics import source_metric_bundles
from backend.app.services.collector.transparency import regional_reach_evidence
from backend.app.utils.dates import parse_source_calendar_date

if TYPE_CHECKING:
    from backend.app.services.search.local_schemas import LocalSearchAd


def _observation_date(value: str | None) -> date | None:
    return parse_source_calendar_date(value)


def current_cached_analytics(
    cached: AdAnalytics,
    benchmarks: BenchmarkRegistry,
    running_days: int | None,
) -> AdAnalytics:
    """Project compatible historical evidence without changing the stored snapshot."""
    has_planning_inputs = (
        cached.calculation_mode == "SIMULATED"
        or "observed_active_duration" in cached.evidence
        or cached.budget_projection.projected_budget.calculation_mode == "SIMULATED"
        or any(item.get("kind") == "daily_budget" for item in cached.benchmark_configuration)
        or any(item.calculation_mode == "SIMULATED" for item in cached.metric_values())
    )
    if cached.contract_version == ANALYTICS_VERSION and not has_planning_inputs:
        return cached
    context = cached.comparison_context
    if context is None or cached.updated_at is None:
        return AdAnalytics() if has_planning_inputs else cached
    scope = context.metric_scope
    if running_days and scope.period_start and scope.period_end:
        running_days = min(
            running_days, (scope.period_end - scope.period_start).days + 1
        )
    evidence = [
        SourceMetric.model_validate(item.model_dump(exclude={"status", "reason_codes"}))
        for item in cached.source_metrics
    ]
    return estimate_intelligence(
        source_metrics=evidence,
        context=context,
        benchmarks=benchmarks,
        calculated_at=cached.updated_at,
        active_days=running_days,
        retention_expires_at=cached.expires_at,
    )


def observed_analytics(
    ad: "LocalSearchAd", benchmarks: BenchmarkRegistry, now: datetime, *, supplemental: bool = False
) -> AdAnalytics:
    previous = ad.analytics
    observed = min(ad.last_seen_at or now, now)

    start = _observation_date(ad.start_date)
    bundles = source_metric_bundles(ad, platform=ad.platform, observed_at=observed)
    bundles.extend(regional_reach_evidence(ad, platform=ad.platform, observed_at=observed))
    candidates = [metric for bundle in bundles for metric in normalize_metric_evidence(bundle)
                  if metric.observed_at <= now]
    result = previous
    recalculate = previous.comparison_context is None or previous.updated_at is None
    if supplemental:
        # Published facts without measurement dates extend the source list only.
        cached = [SourceMetric.model_validate(m.model_dump(exclude={"status", "reason_codes"}))
                  for m in previous.source_metrics]
        recalculate = any(m.metric_scope.is_comparable and m not in cached for m in candidates)
        if recalculate:
            candidates = [*cached, *candidates]
    if recalculate:
        result = _calculate_from_observation(ad, benchmarks, now, observed, start, candidates)

    # The comparison context limits arithmetic. Source facts retain their original
    # market and owner, including when a second provider supplies a regional total.
    source_states = {(m.source_provider, m.metric_scope.geographic_scope, m.metric_name): m for m in result.source_metrics}
    for metric in candidates:
        key = (metric.source_provider, metric.metric_scope.geographic_scope, metric.metric_name)
        if key in source_states:
            continue
        incomplete = metric.lower_bound is None or metric.upper_bound is None
        source_states[key] = SourceMetricState(**metric.model_dump(),
            status="INSUFFICIENT_DATA" if incomplete else "UNVERIFIED",
            reason_codes=("incomplete_source_range" if incomplete else "unverified_source_evidence",))
    result = result.model_copy(update={"source_metrics": tuple(source_states.values())})
    return result if supplemental and not recalculate else _add_observation_scores(ad, result, start)


def _calculate_from_observation(
    ad: "LocalSearchAd",
    benchmarks: BenchmarkRegistry,
    now: datetime,
    observed: datetime,
    start: date | None,
    candidates: list[SourceMetric],
) -> AdAnalytics:
    end = _observation_date(ad.end_date)
    resolved = build_ad_analytics_context(
        source_provider=ad.provider,
        platform=ad.platform,
        country_code=ad.country_code,
        benchmarks=benchmarks.delivery_benchmarks(),
        evaluated_at=now,
        start_date=start,
        end_date=end,
        status=ad.status,
        status_observed_at=ad.last_seen_at,
        has_eu_reach=ad.eu_total_reach is not None,
        explicit_currency=getattr(ad, "currency", None),
        explicit_industry=ad.category,
        cta=ad.cta_text,
        messaging_destinations=ad.messaging_destinations,
        publisher_platforms=ad.publisher_platforms,
        creative_media_types=ad.creative_media_types,
        text_signals=[
            s for s in (ad.title, ad.body, ad.description, ad.page_name) if s
        ],
    )
    if resolved is None:
        return ad.analytics
    context = resolved.context
    # Prefer a published volume with an explicit period. Delivery dates and
    # the query market alone cannot establish a measurement context.
    priority = {"spend": 3, "impressions": 2, "reach": 1}
    anchor = max((m for m in candidates if m.metric_scope.is_comparable and m.metric_name in priority
                  and m.metric_scope.geographic_scope == context.metric_scope.geographic_scope),
                 key=lambda m: (priority[m.metric_name], m.observed_at), default=None)
    if anchor is not None:
        scope = anchor.metric_scope
        context = MetricComparisonContext(source_provider=anchor.source_provider,
            metric_scope=scope.model_copy(update={
                "industry": context.metric_scope.industry,
                "ad_objective": context.metric_scope.ad_objective,
            }), currency=anchor.currency or context.currency)
    metrics: dict[str, SourceMetric] = {}
    for metric in sorted(candidates, key=lambda m: m.observed_at):
        scope = metric.metric_scope
        if (metric.source_provider != context.source_provider
                or scope.geographic_scope != context.metric_scope.geographic_scope
                or scope.period_start != context.metric_scope.period_start
                or scope.period_end != context.metric_scope.period_end
                or scope.media_type != context.metric_scope.media_type
                or metric.currency not in (None, context.currency)):
            continue
        metrics[metric.metric_name] = metric.model_copy(update={"metric_scope": context.metric_scope})
    return estimate_intelligence(
        source_metrics=list(metrics.values()),
        context=context,
        benchmarks=benchmarks,
        calculated_at=now,
        publisher_platform=resolved.publisher_platform,
        active_days=resolved.running_days if start else None,
    )


def _add_observation_scores(
    ad: "LocalSearchAd", result: AdAnalytics, start: date | None
) -> AdAnalytics:
    previous = ad.analytics
    quality_inputs = (
        bool(ad.page_id),
        bool(start),
        bool(ad.country_code),
        bool(ad.title or ad.body),
        bool(ad.media or ad.creative_media_types),
        any(
            m.data_quality != "unverified" and m.lower_bound is not None
            for m in result.source_metrics
        ),
    )
    quality = exact_metric(
        (Decimal(100 * sum(quality_inputs)) / len(quality_inputs)).quantize(
            Decimal("0.1")
        ),
        unit="score_0_100",
        reference="authorized_ad_observation",
        methodology="Tỷ lệ trường có bằng chứng: trang, ngày bắt đầu, thị trường, nội dung, định dạng và chỉ số nguồn.",
    )
    winning = result.winning_product_score
    if (
        ad.creative_group_id
        and ad.scaling_score is not None
        and ad.burst_index is not None
    ):
        score = (Decimal(str(ad.scaling_score)) + Decimal(str(ad.burst_index))) / 2
        winning = exact_metric(
            score,
            unit="score_0_100",
            reference=f"observed_creative_group:{ad.creative_group_id}",
            methodology="Trung bình điểm mở rộng và chỉ số tăng tốc của quảng cáo trong nhóm mẫu đã xác minh.",
        )

    return result.model_copy(
        update={
            "scaling_score": previous.scaling_score,
            "burst_index": previous.burst_index,
            "duplicate_statistics": previous.duplicate_statistics,
            "winning_product_score": winning,
            "data_quality_score": quality,
            "running_days_used": ad.running_days,
            "observed_ads_in_group": max(1, ad.duplicate_count or 1),
        }
    )
