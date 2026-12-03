"""Compute the same analytics for authorized list and detail observations."""

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from backend.app.schemas.analytics import ANALYTICS_VERSION, AdAnalytics, exact_metric
from backend.app.schemas.metrics import SourceMetric
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.context import build_ad_analytics_context
from backend.app.services.analytics.estimation.intelligence import estimate_intelligence
from backend.app.services.analytics.estimation.normalization import (
    normalize_metric_evidence,
)
from backend.app.services.collector.source_metrics import build_source_metric_evidence

if TYPE_CHECKING:
    from backend.app.services.search.local_schemas import LocalSearchAd


def _observation_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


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
    ad: "LocalSearchAd", benchmarks: BenchmarkRegistry, now: datetime
) -> AdAnalytics:
    previous = ad.analytics
    observed = min(ad.last_seen_at or now, now)

    start = _observation_date(ad.start_date)
    if previous.comparison_context is not None and previous.updated_at is not None:
        # Repository selected this exact, authorized and current evidence fingerprint.
        return _add_observation_scores(ad, previous, start)
    result = _calculate_from_observation(ad, benchmarks, now, observed, start)
    return _add_observation_scores(ad, result, start)


def _calculate_from_observation(
    ad: "LocalSearchAd",
    benchmarks: BenchmarkRegistry,
    now: datetime,
    observed: datetime,
    start: date | None,
) -> AdAnalytics:
    end = _observation_date(ad.end_date)
    resolved = build_ad_analytics_context(
        source_provider=ad.provider,
        platform=ad.platform,
        country_code=ad.country_code,
        benchmarks=benchmarks,
        evaluated_at=observed,
        start_date=start or observed.date(),
        end_date=end,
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
    metrics = {}
    # The legacy list range has no delivery geography unless the source tagged it.
    scoped_ad = (
        ad
        if ad.field_provenance.get("impressions", {}).get("metric_scope")
        else ad.model_copy(update={"impressions": None})
    )
    bundle = build_source_metric_evidence(
        scoped_ad,
        platform=ad.platform,
        country_code=ad.country_code,
        start_date=start,
        end_date=end,
        observed_at=observed,
    )
    candidates = list(normalize_metric_evidence(bundle)) if bundle else []
    if ad.eu_total_reach is not None:
        candidates.append(
            SourceMetric(
                metric_name="eu_total_reach",
                unit="people",
                metric_classification="SOURCE_ESTIMATED",
                lower_bound=Decimal(ad.eu_total_reach),
                upper_bound=Decimal(ad.eu_total_reach),
                metric_scope=context.metric_scope.model_copy(
                    update={"geographic_scope": "region:EU"}
                ),
                source_provider=context.source_provider,
                observed_at=observed,
                data_quality="partial",
                evidence_reference=f"stored:{ad.provider}:{ad.library_id}:eu_total_reach",
            )
        )
    for metric in candidates:
        scope = metric.metric_scope
        if metric.source_provider != context.source_provider:
            continue
        if (
            scope.geographic_scope == context.metric_scope.geographic_scope
            and scope.period_start == context.metric_scope.period_start
            and scope.period_end == context.metric_scope.period_end
            and scope.platform == context.metric_scope.platform
        ):
            metric = metric.model_copy(update={"metric_scope": context.metric_scope})
        metrics[(metric.metric_scope.key, metric.metric_name)] = metric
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
