"""Ad delivery scenarios, kept outside evidence, scoring, ranking and campaign budgets."""

from datetime import date, datetime, timedelta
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
from backend.app.services.analytics.estimation.context import compute_running_days

if TYPE_CHECKING:
    from backend.app.services.search.local_schemas import LocalSearchAd

# Illustrative delivery plans, denominated in impressions per active day. These are
# hypothetical inputs, not learned market rates or statistics from another site.
_DAILY_DELIVERY = ScenarioValues(low=Decimal(500), base=Decimal(1000), high=Decimal(2000))
_EXAMPLE_CPM_USD = ScenarioValues(low=Decimal(3), base=Decimal(5), high=Decimal(8))
_EXAMPLE_FREQUENCY = ScenarioValues(low=Decimal(1), base=Decimal("1.5"), high=Decimal(2))
_DAY = Decimal(86400)


def _rate(
    kind: Literal["cpm", "frequency"], analytics: AdAnalytics, ad: "LocalSearchAd",
    registry: BenchmarkRegistry, now: datetime, days: int | None, cutoff: date,
) -> tuple[ScenarioValues, str, str | None]:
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
        benchmark, _ = registry.resolve(kind=kind, context=context, calculated_at=now, publisher_platform=placement)
        if benchmark is not None and benchmark.lower_bound > 0:
            reference = (f"{benchmark.source_reference} · {benchmark.observation_period_start} – "
                         f"{benchmark.observation_period_end} · n={benchmark.sample_size}")
            return ScenarioValues(low=benchmark.lower_bound, base=benchmark.scenario_base, high=benchmark.upper_bound), reference, benchmark.currency
    if kind == "cpm":
        return _EXAMPLE_CPM_USD, "Giả định minh họa bằng USD, không có benchmark CPM phù hợp", "USD"
    return _EXAMPLE_FREQUENCY, "Giả định minh họa, không có benchmark tần suất phù hợp", None


def _display_range(value: ScenarioValues) -> str:
    return " / ".join(format(v.normalize(), "f") for v in (value.low, value.base, value.high))


def project_delivery(
    ad: "LocalSearchAd", analytics: AdAnalytics, benchmarks: BenchmarkRegistry, calculated_at: datetime,
    overrides: DeliveryAssumptions | None = None,
) -> PredictivePerformance:
    """Model a shared delivery pool over the observed period, without claiming measured spend."""
    def insufficient(reason: str) -> PredictivePerformance:
        return PredictivePerformance(mode="INSUFFICIENT_DATA", confidence_level="unavailable",
                                     calculated_at=calculated_at, assumptions=(reason,),
                                     burst_index=ad.burst_index, scaling_score=ad.scaling_score)

    if calculated_at.utcoffset() is None:
        raise ValueError("A timezone-aware calculation timestamp is required.")
    if ad.platform != "meta" or ad.last_seen_at > calculated_at:
        return insufficient("Cần quảng cáo Meta đã quan sát tại thời điểm tính.")
    seconds, days = ad.active_duration_seconds, ad.running_days
    cutoff = min(ad.running_days_cutoff or ad.last_seen_at.date(), ad.last_seen_at.date())
    if days is None and ad.start_date:
        try:
            start = date.fromisoformat(ad.start_date[:10])
            end = date.fromisoformat(ad.end_date[:10]) if ad.end_date else None
        except ValueError:
            return insufficient("Ngày phân phối chưa hợp lệ.")
        cutoff = min(cutoff, end) if end is not None else cutoff
        days = compute_running_days(start_date=start, end_date=end, observed_date=cutoff)
    if seconds is None and (days is None or days <= 0):
        return insufficient("Thiếu thời gian hoạt động hoặc số ngày chạy đã quan sát.")
    if seconds is not None and days is not None and seconds > days * 86400:
        return insufficient("Thời gian hoạt động vượt khoảng ngày chạy đã ghi nhận.")
    if seconds is not None:
        active_days = Decimal(seconds) / _DAY
        duration_note = f"Dùng {seconds} giây hoạt động do nguồn cung cấp."
    else:
        assert days is not None
        active_days = Decimal(days)
        duration_note = f"Giả định phân phối liên tục trong {days} ngày chạy, đến {cutoff.isoformat()}."
    if not 0 <= active_days <= 3650 or (days is not None and not 0 <= days <= 3650):
        return insufficient("Kỳ tính nằm ngoài giới hạn 3.650 ngày.")

    siblings = ad.duplicate_count if ad.creative_group_id is not None else None
    if siblings is None and ad.collation_id and ad.collation_count is not None and ad.collation_count > 0:
        siblings = ad.collation_count - 1
    members = 1 + siblings if siblings is not None else 1
    # Equal sharing over the horizon is an explicit counterfactual. The upper
    # scenario allocates the entire group's delivery to the selected ad.
    volumes = _DAILY_DELIVERY
    currency: str | None
    if overrides is not None:
        volumes, cpm, frequency = overrides.daily_impressions, overrides.cpm, overrides.frequency
        currency = overrides.currency
        cpm_source = frequency_source = "Giả định do người dùng nhập cho lần tính này"
    else:
        registry = benchmarks.delivery_benchmarks()
        cpm, cpm_source, currency = _rate("cpm", analytics, ad, registry, calculated_at, days, cutoff)
        frequency, frequency_source, _ = _rate("frequency", analytics, ad, registry, calculated_at, days, cutoff)
    assert currency is not None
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
        assumptions=(duration_note, f"Giả định {_display_range(volumes)} lượt hiển thị mỗi ngày cho cả nhóm mô phỏng.",
                     group_note, creative_note, f"CPM {_display_range(cpm)} {currency}. Tần suất cả kỳ {_display_range(frequency)}.",
                     "Chi tiêu = lượt hiển thị × CPM / 1.000. Reach = lượt hiển thị / tần suất cả kỳ.",
                     "Biến thể, bản sao và xu hướng creative mô tả hoạt động đã quan sát. Chúng không xác định số ad set hoặc ngân sách."),
    )
