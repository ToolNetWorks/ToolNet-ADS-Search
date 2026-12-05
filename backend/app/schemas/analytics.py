"""Shared, nullable ADS intelligence response. No database or calculation dependency."""

from decimal import Decimal
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

from backend.app.schemas.metrics import (
    Currency,
    MetricAmount,
    MetricComparisonContext,
    SourceMetric,
)

ANALYTICS_VERSION = "ads-intelligence-v3.0"

MetricCalculationMode = Literal["SOURCE", "ESTIMATED", "SIMULATED"]
AnalyticsCalculationMode = Literal["SOURCE", "ESTIMATED", "SIMULATED", "INSUFFICIENT_DATA"]
AnalyticsConfidence = Literal["high", "medium", "low", "unavailable"]
BudgetAllocationAssumption = Literal["shared_budget", "independent_budget"]
AnalyticsMetricClassification = Literal[
    "SOURCE_REPORTED",
    "SOURCE_ESTIMATED",
    "TOOLNET_ESTIMATED",
    "BENCHMARK",
    "SIMULATED_BUDGET",
]


class ScenarioValues(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    low: MetricAmount
    base: MetricAmount
    high: MetricAmount

    @model_validator(mode="after")
    def ordered_values(self) -> "ScenarioValues":
        if not self.low <= self.base <= self.high:
            raise ValueError("Low, Base and High must be ordered.")
        return self


class AnalyticsMetric(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    value: MetricAmount | None = None
    lower_bound: MetricAmount | None = None
    upper_bound: MetricAmount | None = None
    scenarios: ScenarioValues | None = None
    status: Literal["AVAILABLE", "INSUFFICIENT_DATA", "STALE_DATA"] = "INSUFFICIENT_DATA"
    classification: AnalyticsMetricClassification | None = None
    calculation_mode: MetricCalculationMode | None = None
    conversion_basis: Literal["clicks", "reach"] | None = None
    is_benchmark: bool = False
    confidence: AnalyticsConfidence | None = None
    source_label: str | None = None
    reason_codes: tuple[str, ...] = ("analytics_missing_expired_or_incompatible",)
    unit: str = "unknown"
    currency: Currency | None = None
    evidence_references: tuple[str, ...] = ()
    methodology: str | None = None
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def valid_state(self) -> "AnalyticsMetric":
        values = (self.value, self.lower_bound, self.upper_bound)
        if self.status != "AVAILABLE":
            if any(value is not None for value in values) or self.scenarios is not None or not self.reason_codes:
                raise ValueError("Unavailable metrics require null values and a reason code.")
            return self
        if any(value is None for value in values) or self.scenarios is None or self.classification is None:
            raise ValueError("Available metrics require complete ranges, scenarios and classification.")
        if self.reason_codes or not self.evidence_references or not self.methodology:
            raise ValueError("Available metrics require evidence and methodology with no missing-data reason.")
        if self.unit.startswith("currency") != (self.currency is not None):
            raise ValueError("Available monetary metrics require currency; other units cannot carry currency.")
        if (self.lower_bound, self.value, self.upper_bound) != (self.scenarios.low, self.scenarios.base, self.scenarios.high):
            raise ValueError("Metric bounds and scenario values must agree.")
        return self


class EstimatedMetrics(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    estimated_total_spend: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency"))
    estimated_daily_spend: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_day"))
    estimated_impressions: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="impressions"))
    estimated_reach: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="people"))
    estimated_frequency: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="ratio"))


class CostMetrics(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    estimated_cpm: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_1000_impressions"))
    estimated_cost_per_reach: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_person"))
    estimated_cost_per_1000_reach: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_1000_people"))
    estimated_cpc: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_click"))
    estimated_cost_per_conversation: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency_per_conversation"))


class PerformanceMetrics(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    estimated_ctr: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="fraction"))
    estimated_clicks: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="clicks"))
    estimated_conversations: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="conversations"))
    estimated_conversation_rate: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="fraction"))


class BudgetTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric: Literal["reach", "clicks", "conversations"]
    amount: MetricAmount = Field(gt=0)

    @model_validator(mode="after")
    def whole_count(self) -> "BudgetTarget":
        if self.amount != self.amount.to_integral_value():
            raise ValueError("Reach, click and conversation targets must be whole counts.")
        return self


class BudgetProjection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    projected_budget: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="currency", reason_codes=("missing_budget_target",)))
    target: BudgetTarget | None = None
    disclaimer: str = "Simulated budget for a caller-supplied target; never a competitor's configured budget."


class DuplicateStatistics(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    duplicate_count: int | None = Field(default=None, ge=0)
    similar_creative_count: int | None = Field(default=None, ge=0)
    classification: str | None = None
    status: Literal["AVAILABLE", "INSUFFICIENT_DATA"] = "INSUFFICIENT_DATA"
    reason_codes: tuple[str, ...] = ("missing_duplicate_evidence",)
    scope_note: str = "Observed authorized local creative counts; not Ad Sets or campaign counts."


class SourceMetricState(SourceMetric):
    status: Literal["AVAILABLE", "UNVERIFIED", "INSUFFICIENT_DATA"]
    reason_codes: tuple[str, ...] = ()


class DeliveryAssumptions(BaseModel):
    """A complete, user-editable delivery plan in one currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    daily_impressions: ScenarioValues
    cpm: ScenarioValues
    frequency: ScenarioValues
    currency: Currency

    @model_validator(mode="after")
    def validate_rates(self) -> "DeliveryAssumptions":
        if self.cpm.low <= 0 or self.frequency.low < 1:
            raise ValueError("CPM must be positive and frequency at least one.")
        return self


class PredictivePerformance(BaseModel):
    """Isolated scenario output. Never persisted as source evidence or a search estimate."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: Literal["SCENARIO", "INSUFFICIENT_DATA"]
    estimation_method: Literal["delivery_scenario_v1"] = "delivery_scenario_v1"
    confidence_level: Literal["low", "unavailable"] = "low"
    running_days: int | None = Field(default=None, ge=0)
    observed_group_size: int | None = Field(default=None, ge=1)
    parameters: DeliveryAssumptions | None = None
    currency: Currency | None = None
    estimated_spend_min: MetricAmount | None = None
    estimated_spend_base: MetricAmount | None = None
    estimated_spend_max: MetricAmount | None = None
    estimated_reach_min: int | None = Field(default=None, ge=0)
    estimated_reach_base: int | None = Field(default=None, ge=0)
    estimated_reach_max: int | None = Field(default=None, ge=0)
    burst_index: float | None = None
    scaling_score: float | None = None
    benchmark_source: dict[str, str] = Field(default_factory=dict)
    assumptions: tuple[str, ...]
    calculated_at: AwareDatetime


class AdAnalytics(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    contract_version: str = ANALYTICS_VERSION
    comparison_context: MetricComparisonContext | None = None
    source_metrics: tuple[SourceMetricState, ...] = ()
    estimated_metrics: EstimatedMetrics = Field(default_factory=EstimatedMetrics)
    cost_metrics: CostMetrics = Field(default_factory=CostMetrics)
    performance_metrics: PerformanceMetrics = Field(default_factory=PerformanceMetrics)
    budget_projection: BudgetProjection = Field(default_factory=BudgetProjection)
    burst_index: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="score_0_100", reason_codes=("missing_valid_burst_history",)))
    scaling_score: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="score_0_100", reason_codes=("missing_valid_scaling_history",)))
    winning_product_score: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="score_0_100"))
    data_quality_score: AnalyticsMetric = Field(default_factory=lambda: AnalyticsMetric(unit="score_0_100"))
    duplicate_statistics: DuplicateStatistics = Field(default_factory=DuplicateStatistics)
    data_quality: Literal["AVAILABLE", "PARTIAL", "INSUFFICIENT_DATA"] = "INSUFFICIENT_DATA"
    calculation_mode: AnalyticsCalculationMode = "INSUFFICIENT_DATA"
    confidence: AnalyticsConfidence = "unavailable"
    budget_allocation_assumption: BudgetAllocationAssumption | None = None
    observed_ads_in_group: int | None = Field(default=None, ge=1)
    running_days_used: int | None = Field(default=None, ge=1)
    simulation_inputs: dict[str, JsonValue] | None = None
    evidence: tuple[str, ...] = ()
    calculation_methodology: tuple[str, ...] = ()
    updated_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    benchmark_fingerprint: str | None = None
    benchmark_configuration: tuple[dict[str, str | int | bool | None], ...] = ()
    limitations: tuple[str, ...] = (
        "Low/Base/High are model scenarios, not calibrated confidence intervals.",
        "Source midpoint and benchmark midpoint are explicit modelling assumptions when Base is not supplied.",
        "No geography/currency conversion, cross-provider sums, revenue or profitability inference.",
    )

    @model_validator(mode="before")
    @classmethod
    def read_legacy_budget_scenario(cls, value: object) -> object:
        """Older snapshots included a separate campaign simulation beside the ad metrics."""
        if not isinstance(value, dict) or "budget_scenario" not in value:
            return value
        return {key: item for key, item in value.items() if key != "budget_scenario"}

    def metric_values(self) -> tuple[AnalyticsMetric, ...]:
        return tuple(value for group in (self.estimated_metrics, self.cost_metrics, self.performance_metrics)
                     for value in (getattr(group, name) for name in type(group).model_fields))


def exact_metric(value: Decimal, *, unit: str, reference: str, methodology: str) -> AnalyticsMetric:
    """Contract constructor for an already validated observed score, not a calculator."""
    return AnalyticsMetric(value=value, lower_bound=value, upper_bound=value,
        scenarios=ScenarioValues(low=value, base=value, high=value), status="AVAILABLE",
        classification="TOOLNET_ESTIMATED", reason_codes=(), unit=unit,
        evidence_references=(reference,), methodology=methodology)
