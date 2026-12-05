"""Ad delivery scenarios, kept outside evidence, scoring, ranking and campaign budgets.

No illustrative/hypothetical values. All benchmarks must come from verified sources
(Marketing API calibration, admin-configured benchmarks with evidence, or user overrides).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import TYPE_CHECKING, Literal

from backend.app.schemas.analytics import (
    AdAnalytics,
    DeliveryAssumptions,
    PredictivePerformance,
    ScenarioValues,
)
from backend.app.services.analytics.estimation.arithmetic import MAX_AMOUNT
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.utils.dates import parse_source_calendar_date
from backend.app.utils.running_duration import compute_verified_running_days

if TYPE_CHECKING:
    from backend.app.services.search.local_schemas import LocalSearchAd


def _rate(
    kind: Literal["cpm", "frequency"], analytics: AdAnalytics, ad: "LocalSearchAd",
    registry: BenchmarkRegistry, now: datetime, days: int | None, cutoff: date,
) -> tuple[ScenarioValues, str, str | None]:
    """Resolve benchmark for CPM or frequency. Returns INSUFFICIENT_DATA if no verified benchmark."""
    context = analytics.comparison_context
    if (context is not None and ad.country_code is not None
            and context.metric_scope.geographic_scope == f"country:{ad.country_code}"
            and context.metric_scope.platform == ad.platform):
        placement = ad.publisher_platforms[0] if len(ad.publisher_platforms) == 1 else None
        # Resolve validity over the modeled window, even if measured evidence in
        # the analytics object covers only one day.
        if days and days > 0:
            start = cutoff - timedelta(days=days - 1)
            context = context.model_copy(update={"metric_scope": context.metric_scope.model_copy(update={
                "period_start": start, "period_end": cutoff,
            })})
        benchmark, reason = registry.resolve(kind=kind, context=context, calculated_at=now, publisher_platform=placement)
        if benchmark is not None and benchmark.lower_bound > 0:
            reference = (f"{benchmark.source_reference} · {benchmark.observation_period_start} – "
                         f"{benchmark.observation_period_end} · n={benchmark.sample_size}")
            return ScenarioValues(low=benchmark.lower_bound, base=benchmark.scenario_base, high=benchmark.upper_bound), reference, benchmark.currency
        # Benchmark resolved but not usable (e.g., not verified, expired, scope mismatch)
        reason_str = f"Benchmark {kind} resolved but not usable: {reason}"
    else:
        reason_str = f"Benchmark {kind}: context/platform/geography mismatch"

    # No fallback to illustrative values - require verified benchmark or user override
    raise ValueError(f"No verified {kind.upper()} benchmark available: {reason_str}")


def _display_range(value: ScenarioValues) -> str:
    return " / ".join(format(v.normalize(), "f") for v in (value.low, value.base, value.high))


def project_delivery(
    ad: "LocalSearchAd", analytics: AdAnalytics, benchmarks: BenchmarkRegistry, calculated_at: datetime,
    overrides: DeliveryAssumptions | None = None,
    *, status_freshness_seconds: int = 86_400,
) -> PredictivePerformance:
    """Model a shared delivery pool over the observed period, without claiming measured spend.
    
    Requires either:
    - User overrides (DeliveryAssumptions with daily_impressions, cpm, frequency, currency)
    - Verified benchmarks from registry (CPM and frequency with lower_bound > 0)
    
    Returns INSUFFICIENT_DATA if neither is available.
    """
    def insufficient(reason: str) -> PredictivePerformance:
        return PredictivePerformance(mode="INSUFFICIENT_DATA", confidence_level="unavailable",
                                     calculated_at=calculated_at, assumptions=(reason,),
                                     burst_index=ad.burst_index, scaling_score=ad.scaling_score)

    if calculated_at.tzinfo is None or calculated_at.utcoffset() is None:
        raise ValueError("A timezone-aware calculation timestamp is required.")
    calculated_at = calculated_at.astimezone(UTC)
    last_seen_at = ad.last_seen_at.astimezone(UTC)
    if ad.platform != "meta" or last_seen_at > calculated_at:
        return insufficient("Cần quảng cáo Meta đã quan sát tại thời điểm tính.")
    start = parse_source_calendar_date(ad.start_date)
    end = parse_source_calendar_date(ad.end_date)
    if ad.start_date is not None and start is None:
        return insufficient("Ngày bắt đầu chưa hợp lệ.")
    if ad.end_date is not None and end is None:
        return insufficient("Ngày kết thúc chưa hợp lệ.")
    days = compute_verified_running_days(
        status=ad.status,
        start_date=start,
        end_date=end,
        as_of=calculated_at,
        status_observed_at=last_seen_at,
        status_freshness_seconds=status_freshness_seconds,
    )
    if days is None:
        status_age = (calculated_at - last_seen_at).total_seconds()
        if ad.status == "active" and not 0 <= status_age <= status_freshness_seconds:
            return insufficient("Trạng thái ACTIVE đã cũ hoặc chưa được xác minh lại từ nguồn.")
        return insufficient("Thiếu ngày bắt đầu/kết thúc hoặc trạng thái chưa đủ căn cứ.")
    cutoff = end if ad.status == "inactive" else calculated_at.date()
    if cutoff is None:
        return insufficient("Thiếu mốc ngày kết thúc đã xác minh.")
    active_days = Decimal(days)
    duration_note = f"Dùng {days} ngày chạy đã xác minh đến {cutoff.isoformat()}."
    if not 0 <= active_days <= 3650:
        return insufficient("Kỳ tính nằm ngoài giới hạn 3.650 ngày.")

    siblings = ad.duplicate_count if ad.creative_group_id is not None else None
    if siblings is None and ad.collation_id and ad.collation_count is not None and ad.collation_count > 0:
        siblings = ad.collation_count - 1
    members = 1 + siblings if siblings is not None else 1
    # Equal sharing over the horizon is an explicit counterfactual. The upper
    # scenario allocates the entire group's delivery to the selected ad.
    
    volumes: ScenarioValues
    cpm: ScenarioValues
    frequency: ScenarioValues
    currency: str | None
    cpm_source: str
    frequency_source: str
    
    if overrides is not None:
        # User provided all required parameters
        if overrides.daily_impressions is None or overrides.cpm is None or overrides.frequency is None or overrides.currency is None:
            return insufficient("User override missing required fields: daily_impressions, cpm, frequency, currency")
        volumes = overrides.daily_impressions
        cpm = overrides.cpm
        frequency = overrides.frequency
        currency = overrides.currency
        cpm_source = frequency_source = "Giả định do người dùng nhập cho lần tính này"
    else:
        # Must resolve verified benchmarks from registry
        registry = benchmarks.delivery_benchmarks()
        try:
            cpm, cpm_source, currency = _rate("cpm", analytics, ad, registry, calculated_at, days, cutoff)
        except ValueError as e:
            return insufficient(str(e))
        try:
            frequency, frequency_source, _ = _rate("frequency", analytics, ad, registry, calculated_at, days, cutoff)
        except ValueError as e:
            return insufficient(str(e))
        
        # Ensure currency is set (CPM benchmark should provide it)
        if currency is None:
            currency = "VND"
        
        # Need daily delivery benchmark - check if there's a benchmark for daily_impressions
        # If not available, cannot proceed without user override
        if analytics.comparison_context is None:
            return insufficient("No comparison context available for daily delivery benchmark resolution")
        daily_benchmark, daily_source = registry.resolve(
            kind="daily_impressions",
            context=analytics.comparison_context,
            calculated_at=calculated_at,
            publisher_platform=ad.publisher_platforms[0] if ad.publisher_platforms else None
        )
        if daily_benchmark is None or daily_benchmark.lower_bound <= 0:
            return insufficient(f"No verified daily delivery benchmark available: {daily_source}. Provide user override or calibrate benchmark.")
        volumes = ScenarioValues(low=daily_benchmark.lower_bound, base=daily_benchmark.scenario_base, high=daily_benchmark.upper_bound)
        cpm_source += f" | daily: {daily_source}"

    with localcontext() as ctx:
        ctx.prec = 64
        lower = volumes.low * active_days / members
        base = volumes.base * active_days / members
        upper = volumes.high * active_days
        if (upper * cpm.high / 1000).to_integral_value(rounding=ROUND_CEILING) > MAX_AMOUNT or upper > MAX_AMOUNT:
            return insufficient("Kịch bản vượt giới hạn giá trị có thể hiển thị.")
    parameters = DeliveryAssumptions(daily_impressions=volumes, cpm=cpm, frequency=frequency, currency=currency)
    group_note = (f"Nhóm quan sát gồm {members} quảng cáo. Mức thấp/cơ sở chia đều, mức cao dồn toàn bộ cho quảng cáo này."
                  if siblings is not None else "Mô phỏng riêng một quảng cáo, chưa áp dụng chia sẻ phân phối theo nhóm.")
    variants = ad.ad_variant_count
    if variants is None and ad.creative_variants is not None:
        variants = len(ad.creative_variants)
    creative_note = (f"{variants} biến thể đã ghi nhận cùng chia sẻ lượng phân phối của quảng cáo."
                     if variants is not None else "Chưa rõ số biến thể. Không nhân lượng phân phối theo số creative.")
    if ad.status in {"inactive", "paused"}:
        duration_note += " Kịch bản chỉ xét kỳ đã ghi nhận của quảng cáo ngừng chạy."
    return PredictivePerformance(
        mode="SCENARIO", currency=currency, calculated_at=calculated_at, parameters=parameters,
        running_days=days, observed_group_size=members if siblings is not None else None,
        estimated_spend_min=(lower * cpm.low / 1000).quantize(Decimal(".01"), rounding=ROUND_FLOOR),
        estimated_spend_base=(base * cpm.base / 1000).quantize(Decimal(".01")),
        estimated_spend_max=(upper * cpm.high / 1000).quantize(Decimal(".01"), rounding=ROUND_CEILING),
        estimated_reach_min=int((lower / frequency.high).to_integral_value(rounding=ROUND_FLOOR)),
        estimated_reach_base=int((base / frequency.base).to_integral_value()),
        estimated_reach_max=int((upper / frequency.low).to_integral_value(rounding=ROUND_CEILING)),
        burst_index=ad.burst_index, scaling_score=ad.scaling_score,
        benchmark_source={"cpm": cpm_source, "frequency": frequency_source},
        assumptions=(duration_note, f"Daily delivery {_display_range(volumes)} impressions/day per group.",
                     group_note, creative_note, f"CPM {_display_range(cpm)} {currency}. Frequency {_display_range(frequency)}.",
                     "Spend = impressions × CPM / 1,000. Reach = impressions / frequency.",
                     "Variants, duplicates and creative trends describe observed activity. They do not determine ad sets or budgets."),
    )
