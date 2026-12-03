"""Mode 3 (SIMULATED): deterministic Decimal simulation using explicit budget & assumptions."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from backend.app.schemas.analytics import (
    AdAnalytics,
    AnalyticsMetric,
    BudgetAllocationAssumption,
    BudgetProjection,
    CostMetrics,
    EstimatedMetrics,
    PerformanceMetrics,
)
from backend.app.schemas.metrics import Currency, MetricAmount, MetricComparisonContext
from backend.app.services.analytics.estimation.arithmetic import (
    available,
    combine,
    unavailable,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.schemas import BenchmarkKind


class AdSimulationRequest(BaseModel):
    """Caller-supplied budget & assumption payload for SIMULATED analytics mode."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    library_id: str | None = Field(default=None, min_length=1, max_length=128)
    budget_input_type: Literal["daily", "total"] = "daily"
    daily_budget: MetricAmount | None = Field(default=None, gt=0)
    total_budget: MetricAmount | None = Field(default=None, gt=0)
    currency: Currency
    running_days: int = Field(ge=1, le=3650)
    budget_allocation: BudgetAllocationAssumption = "shared_budget"
    observed_ads_in_group: int = Field(default=1, ge=1, le=5000)

    cvr_basis: Literal["clicks", "reach"] = "clicks"

    # Optional explicit assumption overrides (Low / Base / High or single Base).
    cpm: MetricAmount | None = Field(default=None, gt=0)
    cpm_low: MetricAmount | None = Field(default=None, gt=0)
    cpm_high: MetricAmount | None = Field(default=None, gt=0)

    frequency: MetricAmount | None = Field(default=None, ge=1)
    frequency_low: MetricAmount | None = Field(default=None, ge=1)
    frequency_high: MetricAmount | None = Field(default=None, ge=1)

    ctr_percent: MetricAmount | None = Field(default=None, gt=0, le=100)
    ctr_percent_low: MetricAmount | None = Field(default=None, gt=0, le=100)
    ctr_percent_high: MetricAmount | None = Field(default=None, gt=0, le=100)

    cvr_percent: MetricAmount | None = Field(default=None, gt=0, le=100)
    cvr_percent_low: MetricAmount | None = Field(default=None, gt=0, le=100)
    cvr_percent_high: MetricAmount | None = Field(default=None, gt=0, le=100)

    @model_validator(mode="after")
    def validate_budget_and_ranges(self) -> AdSimulationRequest:
        if self.budget_input_type == "daily":
            if self.daily_budget is None:
                raise ValueError("Chế độ ngân sách ngày yêu cầu daily_budget > 0.")
            if self.total_budget is not None:
                raise ValueError("Chỉ nhập daily_budget hoặc total_budget, không nhập cả hai.")
        else:
            if self.total_budget is None:
                raise ValueError("Chế độ tổng ngân sách yêu cầu total_budget > 0.")
            if self.daily_budget is not None:
                raise ValueError("Chỉ nhập total_budget hoặc daily_budget, không nhập cả hai.")

        for label, low, base, high in (
            ("cpm", self.cpm_low, self.cpm, self.cpm_high),
            ("frequency", self.frequency_low, self.frequency, self.frequency_high),
            ("ctr_percent", self.ctr_percent_low, self.ctr_percent, self.ctr_percent_high),
            ("cvr_percent", self.cvr_percent_low, self.cvr_percent, self.cvr_percent_high),
        ):
            if low is not None and high is not None and low > high:
                raise ValueError(f"{label}_low không được lớn hơn {label}_high.")
            if base is not None and low is not None and base < low:
                raise ValueError(f"{label} phải lớn hơn hoặc bằng {label}_low.")
            if base is not None and high is not None and base > high:
                raise ValueError(f"{label} phải nhỏ hơn hoặc bằng {label}_high.")
        return self


def _resolve_sim_parameter(
    *,
    kind: BenchmarkKind,
    unit: str,
    currency: str | None,
    low: Decimal | None,
    base: Decimal | None,
    high: Decimal | None,
    percent_input: bool,
    context: MetricComparisonContext | None,
    benchmarks: BenchmarkRegistry,
    now: datetime,
    publisher_platform: str | None,
) -> tuple[AnalyticsMetric, dict[str, JsonValue]]:
    # 1. Explicit caller simulation assumption takes precedence.
    if base is not None or low is not None or high is not None:
        divisor = Decimal(100) if percent_input else Decimal(1)
        resolved_low = (low if low is not None else (base if base is not None else high))
        resolved_high = (high if high is not None else (base if base is not None else low))
        assert resolved_low is not None and resolved_high is not None
        if base is not None:
            resolved_base = base
        else:
            with localcontext() as ctx:
                ctx.prec = 60
                resolved_base = (resolved_low + resolved_high) / Decimal(2)
        metric = available(
            resolved_low / divisor,
            resolved_base / divisor,
            resolved_high / divisor,
            unit=unit,
            currency=currency,
            classification="SIMULATED_BUDGET",
            calculation_mode="SIMULATED",
            is_benchmark=False,
            confidence="low",
            source_label="Giả định mô phỏng do người dùng nhập",
            references=(f"user_simulation:{kind}",),
            methodology=f"Thông số giả định mô phỏng cho {kind} do người dùng thiết lập.",
        )
        return metric, {
            "source": "user_simulation",
            "low": str(resolved_low),
            "base": str(resolved_base),
            "high": str(resolved_high),
        }

    # 2. Fall back to active verified Benchmark Registry matching the exact ad context.
    if context is None:
        return unavailable("missing_simulation_parameter", unit=unit, currency=currency), {
            "source": "unavailable",
        }
    bm_context = (
        context
        if currency is None or context.currency == currency
        else context.model_copy(update={"currency": currency})
    )
    item, reason = benchmarks.resolve_for_planner(
        kind=kind,
        context=bm_context,
        evaluated_at=now,
        publisher_platform=publisher_platform,
    )
    if item is None:
        return unavailable(reason, unit=unit, currency=currency), {"source": "unavailable", "reason": reason}
    divisor = Decimal(100) if item.rate_unit == "percent" else Decimal(1)
    metric = available(
        item.lower_bound / divisor,
        item.scenario_base / divisor,
        item.upper_bound / divisor,
        unit=unit,
        currency=currency,
        classification="BENCHMARK",
        calculation_mode="ESTIMATED",
        is_benchmark=True,
        confidence=item.confidence_level or "medium",
        source_label=f"Benchmark tham chiếu ({item.geographic_scope})",
        references=(item.source_reference,),
        methodology=(
            f"Evidenced {kind} benchmark {item.benchmark_version}/{item.configuration_version}; "
            "Benchmark tham chiếu dùng làm đầu vào mô phỏng (không phải chỉ số thực tế của quảng cáo)."
        ),
        expires_at=item.valid_until,
    )
    return metric, {
        "source": "benchmark_registry",
        "conversion_basis": item.conversion_basis,
        "source_reference": item.source_reference,
        "low": str(item.lower_bound),
        "base": str(item.scenario_base),
        "high": str(item.upper_bound),
    }


def simulate_ad_analytics(
    *,
    simulation: AdSimulationRequest,
    context: MetricComparisonContext | None,
    benchmarks: BenchmarkRegistry,
    calculated_at: datetime,
    publisher_platform: str | None = None,
) -> AdAnalytics:
    """Execute Mode 3 (SIMULATED) forecast without fabricating missing benchmarks."""
    if calculated_at.tzinfo is None or calculated_at.utcoffset() is None:
        raise ValueError("Calculation timestamp must be timezone-aware.")
    now = calculated_at.astimezone(UTC)

    group_size = max(1, simulation.observed_ads_in_group)
    divisor = Decimal(group_size) if simulation.budget_allocation == "shared_budget" else Decimal(1)
    days = Decimal(simulation.running_days)
    allocation_note = (
        f"Ngân sách dùng chung chia đều cho {group_size} quảng cáo đang quan sát"
        if simulation.budget_allocation == "shared_budget" and group_size > 1
        else "Ngân sách độc lập cho quảng cáo đang mô phỏng"
    )

    with localcontext() as ctx:
        ctx.prec = 60
        if simulation.budget_input_type == "daily":
            assert simulation.daily_budget is not None
            ad_daily = simulation.daily_budget / divisor
            ad_total = ad_daily * days
        else:
            assert simulation.total_budget is not None
            ad_total = simulation.total_budget / divisor
            ad_daily = ad_total / days

    spend = available(
        ad_total,
        ad_total,
        ad_total,
        unit="currency",
        currency=simulation.currency,
        classification="SIMULATED_BUDGET",
        calculation_mode="SIMULATED",
        is_benchmark=False,
        confidence="low",
        source_label=f"Ngân sách giả định ({allocation_note})",
        references=("user_simulation:budget",),
        methodology=(
            f"Tổng chi tiêu mô phỏng = Ngân sách phân bổ × {simulation.running_days} ngày "
            f"({allocation_note}; không nhân theo số creative)."
        ),
    )
    daily_spend = available(
        ad_daily,
        ad_daily,
        ad_daily,
        unit="currency_per_day",
        currency=simulation.currency,
        classification="SIMULATED_BUDGET",
        calculation_mode="SIMULATED",
        is_benchmark=False,
        confidence="low",
        source_label=f"Ngân sách ngày giả định ({allocation_note})",
        references=("user_simulation:budget",),
        methodology=f"Chi tiêu ngày mô phỏng ({allocation_note}).",
    )

    cpm, cpm_meta = _resolve_sim_parameter(
        kind="cpm",
        unit="currency_per_1000_impressions",
        currency=simulation.currency,
        low=simulation.cpm_low,
        base=simulation.cpm,
        high=simulation.cpm_high,
        percent_input=False,
        context=context,
        benchmarks=benchmarks,
        now=now,
        publisher_platform=publisher_platform,
    )
    frequency, freq_meta = _resolve_sim_parameter(
        kind="frequency",
        unit="ratio",
        currency=None,
        low=simulation.frequency_low,
        base=simulation.frequency,
        high=simulation.frequency_high,
        percent_input=False,
        context=context,
        benchmarks=benchmarks,
        now=now,
        publisher_platform=publisher_platform,
    )
    ctr, ctr_meta = _resolve_sim_parameter(
        kind="ctr",
        unit="fraction",
        currency=None,
        low=simulation.ctr_percent_low,
        base=simulation.ctr_percent,
        high=simulation.ctr_percent_high,
        percent_input=True,
        context=context,
        benchmarks=benchmarks,
        now=now,
        publisher_platform=publisher_platform,
    )
    cvr, cvr_meta = _resolve_sim_parameter(
        kind="conversation_rate",
        unit="fraction",
        currency=None,
        low=simulation.cvr_percent_low,
        base=simulation.cvr_percent,
        high=simulation.cvr_percent_high,
        percent_input=True,
        context=context,
        benchmarks=benchmarks,
        now=now,
        publisher_platform=publisher_platform,
    )

    # Exact V3 formulas:
    # Impressions = Spend / CPM × 1000
    impressions = combine(
        spend,
        cpm,
        operation="divide",
        scale=Decimal(1000),
        unit="impressions",
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Ngân sách & CPM",
        methodology="Impressions = Spend / CPM × 1000 (chế độ mô phỏng).",
    )
    # Reach = Impressions / Frequency
    reach = combine(
        impressions,
        frequency,
        operation="divide",
        unit="people",
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Hiển thị & Tần suất",
        methodology="Reach = Impressions / Frequency (chế độ mô phỏng).",
    )
    # Clicks = Impressions × CTR
    clicks = combine(
        impressions,
        ctr,
        operation="multiply",
        unit="clicks",
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Hiển thị & CTR",
        methodology="Clicks = Impressions × CTR (chế độ mô phỏng).",
    )
    basis = simulation.cvr_basis if cvr_meta["source"] == "user_simulation" else cvr_meta.get("conversion_basis")
    cvr = cvr.model_copy(update={"conversion_basis": basis})
    volume = clicks if basis == "clicks" else reach if basis == "reach" else unavailable("missing_conversion_basis")
    conversations = combine(
        volume,
        cvr,
        operation="multiply",
        unit="conversations",
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng theo định nghĩa tỷ lệ hội thoại",
        methodology=f"Conversations = {basis} × CVR.",
    )
    # Cost Per Reach = Spend / Reach
    cost_per_reach = combine(
        spend,
        reach,
        operation="divide",
        unit="currency_per_person",
        currency=simulation.currency,
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Chi tiêu & Tiếp cận",
        methodology="Cost Per Reach = Spend / Reach (chế độ mô phỏng).",
    )
    # Cost Per 1000 Reach = Spend / Reach × 1000
    cost_per_1000_reach = combine(
        spend,
        reach,
        operation="divide",
        scale=Decimal(1000),
        unit="currency_per_1000_people",
        currency=simulation.currency,
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Chi tiêu & Tiếp cận",
        methodology="Cost Per 1.000 Reach = Spend / Reach × 1000 (chế độ mô phỏng).",
    )
    # CPC = Spend / Clicks
    cpc = combine(
        spend,
        clicks,
        operation="divide",
        unit="currency_per_click",
        currency=simulation.currency,
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Chi tiêu & Lượt nhấp",
        methodology="CPC = Spend / Clicks (chế độ mô phỏng).",
    )
    # Cost Per Conversation = Spend / Conversations
    cost_per_conversation = combine(
        spend,
        conversations,
        operation="divide",
        unit="currency_per_conversation",
        currency=simulation.currency,
        calculation_mode="SIMULATED",
        classification="SIMULATED_BUDGET",
        is_benchmark=False,
        confidence="low",
        source_label="Mô phỏng từ Chi tiêu & Hội thoại",
        methodology="Cost Per Conversation = Spend / Conversations (chế độ mô phỏng).",
    )

    sim_inputs: dict[str, JsonValue] = {
        "budget_input_type": simulation.budget_input_type,
        "daily_budget": str(simulation.daily_budget) if simulation.daily_budget is not None else None,
        "total_budget": str(simulation.total_budget) if simulation.total_budget is not None else None,
        "currency": simulation.currency,
        "running_days": simulation.running_days,
        "budget_allocation": simulation.budget_allocation,
        "observed_ads_in_group": group_size,
        "parameters": {
            "cpm": cpm_meta,
            "frequency": freq_meta,
            "ctr": ctr_meta,
            "conversation_rate": cvr_meta,
        },
    }
    limitations = (
        "Kết quả ở chế độ Mô phỏng (SIMULATED) dựa trên ngân sách và giả định đầu vào — không phải dữ liệu thực tế của nhà quảng cáo.",
        allocation_note + "; không mặc định mỗi creative là một ngân sách độc lập.",
    )
    result = AdAnalytics(
        comparison_context=context,
        estimated_metrics=EstimatedMetrics(
            estimated_total_spend=spend,
            estimated_daily_spend=daily_spend,
            estimated_impressions=impressions,
            estimated_reach=reach,
            estimated_frequency=frequency,
        ),
        cost_metrics=CostMetrics(
            estimated_cpm=cpm,
            estimated_cost_per_reach=cost_per_reach,
            estimated_cost_per_1000_reach=cost_per_1000_reach,
            estimated_cpc=cpc,
            estimated_cost_per_conversation=cost_per_conversation,
        ),
        performance_metrics=PerformanceMetrics(
            estimated_ctr=ctr,
            estimated_clicks=clicks,
            estimated_conversations=conversations,
            estimated_conversation_rate=cvr,
        ),
        budget_projection=BudgetProjection(projected_budget=spend),
        calculation_mode="SIMULATED",
        confidence="low",
        budget_allocation_assumption=simulation.budget_allocation,
        observed_ads_in_group=group_size,
        running_days_used=simulation.running_days,
        simulation_inputs=sim_inputs,
        updated_at=now,
        benchmark_fingerprint=benchmarks.fingerprint,
        limitations=limitations,
    )
    values = result.metric_values()
    available_values = [item for item in values if item.status == "AVAILABLE"]
    expiries = [item.expires_at for item in available_values if item.expires_at is not None]
    return result.model_copy(
        update={
            "data_quality": (
                "AVAILABLE"
                if len(available_values) == len(values)
                else "PARTIAL" if available_values else "INSUFFICIENT_DATA"
            ),
            "evidence": tuple(
                sorted({ref for item in available_values for ref in item.evidence_references})
            ),
            "calculation_methodology": tuple(
                sorted({item.methodology for item in available_values if item.methodology})
            ),
            "expires_at": min(expiries) if expiries else None,
            "benchmark_configuration": tuple(
                item.model_dump(mode="json")
                for item in benchmarks.benchmarks
                if item.verified
                and any(item.source_reference in metric.evidence_references for metric in available_values)
            ),
        }
    )
