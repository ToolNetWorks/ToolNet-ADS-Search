"""Campaign Builder, Budget Planner, Template & Draft schemas (TASK 13)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.schemas.analytics import (
    ANALYTICS_VERSION,
    AdAnalytics,
    AnalyticsMetric,
    ScenarioValues,
)
from backend.app.schemas.campaign import (
    CampaignDraftSourceRef,
    CampaignDraftStatus,
    CampaignSourceOrigin,
)
from backend.app.schemas.metrics import (
    Currency,
    GeographicScope,
    MetricAmount,
    MetricComparisonContext,
)
from backend.app.services.matching.schemas import ProductProfile
from backend.app.utils.url_safety import public_url_for_storage

CAMPAIGN_PLAN_FORMULA_VERSION = "campaign-planner-v2.0"
CAMPAIGN_TEMPLATE_VERSION = "campaign-template-v1.0"
CAMPAIGN_DRAFT_CONTRACT_VERSION = "campaign-draft-v2.0"

FormulaVersion = Literal["campaign-planner-v1.0", "campaign-planner-v2.0"]
BenchmarkIntelligenceClassification = Literal[
    "OBSERVED",
    "USER_PROVIDED",
    "ADMIN_CONFIGURED",
    "ESTIMATED",
    "UNAVAILABLE",
]
ConfidenceLevel = Literal["high", "medium", "low", "unavailable"]
BudgetInputType = Literal["total", "daily"]
ScenarioName = Literal["conservative", "base", "optimistic"]
BudgetPlanStatus = Literal["AVAILABLE", "PARTIAL", "INSUFFICIENT_DATA"]
CampaignObjective = Literal["reach", "traffic", "messages"]
BudgetPlanMode = Literal["results_to_budget", "budget_to_results"]
BudgetPlanGoalMetric = Literal["reach", "impressions", "clicks", "conversations"]
CreativeFormat = Literal["image", "video", "carousel", "mixed"]
AssumptionSourceKind = Literal[
    "VERIFIED_EVIDENCE",
    "VERIFIED_BENCHMARK",
    "USER_ASSUMPTION",
    "UNAVAILABLE",
]
AssumptionStrategy = Literal["fallback", "override"]

PositiveCount = Annotated[int, Field(gt=0, le=999_999_999_999_999_999, strict=True)]


def _to_scenario_values(raw: Any, *, field_name: str) -> ScenarioValues | None:
    if raw is None:
        return None
    if isinstance(raw, ScenarioValues):
        return raw
    if isinstance(raw, bool):
        raise TypeError(f"{field_name} cannot be a boolean.")
    if isinstance(raw, (Decimal, int, str)):
        value = Decimal(raw) if not isinstance(raw, Decimal) else raw
        if not value.is_finite():
            raise ValueError(f"{field_name} must be finite.")
        return ScenarioValues(low=value, base=value, high=value)
    if isinstance(raw, dict):
        return ScenarioValues.model_validate(raw)
    raise ValueError(f"{field_name} must be a positive Decimal or ScenarioValues.")


class TargetAudienceSelection(BaseModel):
    """Customer-selected audience parameters; never copied competitor targeting."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    countries: tuple[str, ...] = ()
    regions_or_cities: tuple[str, ...] = ()
    age_min: int = Field(default=18, ge=13, le=65)
    age_max: int = Field(default=65, ge=13, le=65)
    genders: tuple[Literal["all", "female", "male"], ...] = ("all",)
    languages: tuple[str, ...] = ()
    interests_or_keywords: tuple[str, ...] = ()
    behaviors_or_segments: tuple[str, ...] = ()
    excluded_segments: tuple[str, ...] = ()
    custom_audience_notes: str | None = Field(default=None, max_length=1000)
    selection_origin: Literal["customer_selected"] = "customer_selected"
    competitor_targeting_claimed: Literal[False] = False

    @field_validator("countries")
    @classmethod
    def normalize_countries(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = []
        for item in values:
            code = item.strip().upper()
            if len(code) != 2 or not code.isalpha():
                raise ValueError("Target audience countries must use 2-letter ISO codes.")
            normalized.append(code)
        return tuple(dict.fromkeys(normalized))

    @model_validator(mode="after")
    def validate_age_and_genders(self) -> TargetAudienceSelection:
        if self.age_min > self.age_max:
            raise ValueError("age_min must not exceed age_max.")
        if not self.genders:
            raise ValueError("At least one gender selection ('all', 'female', 'male') is required.")
        return self


class CustomerProductInput(BaseModel):
    """Customer-supplied product information for building an original campaign plan."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    product_name: str = Field(min_length=1, max_length=250)
    brand: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    subcategory: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    value_proposition: str | None = Field(default=None, max_length=500)
    price_point: MetricAmount | None = Field(default=None, gt=0)
    currency: Currency | None = None
    landing_url: str | None = Field(default=None, max_length=2048)
    key_benefits: tuple[str, ...] = Field(default=(), max_length=15)
    creative_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("landing_url")
    @classmethod
    def sanitize_landing_url(cls, value: str | None) -> str | None:
        return public_url_for_storage(value)

    @model_validator(mode="after")
    def require_currency_for_price(self) -> CustomerProductInput:
        if self.price_point is not None and self.currency is None:
            raise ValueError("Product price_point requires an explicit currency.")
        return self


class CustomerEditableCopy(BaseModel):
    """Customer-owned editable ad copy slots; never pre-filled with private claims."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    headline: str | None = Field(default=None, max_length=255)
    primary_text: str | None = Field(default=None, max_length=5000)
    description: str | None = Field(default=None, max_length=1000)
    cta_text: str | None = Field(default=None, max_length=120)
    landing_url: str | None = Field(default=None, max_length=2048)

    @field_validator("landing_url")
    @classmethod
    def sanitize_landing_url(cls, value: str | None) -> str | None:
        return public_url_for_storage(value)


class ManualSimulationAssumptions(BaseModel):
    """Explicit customer-entered simulation inputs; never persisted as verified benchmarks."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    currency: Currency | None = None
    cpm: ScenarioValues | None = None
    frequency: ScenarioValues | None = None
    ctr: ScenarioValues | None = None
    ctr_rate_unit: Literal["fraction", "percent"] = "fraction"
    conversation_rate: ScenarioValues | None = None
    conversation_rate_unit: Literal["fraction", "percent"] = "fraction"
    cost_per_reach: ScenarioValues | None = None
    cpc: ScenarioValues | None = None
    cost_per_conversation: ScenarioValues | None = None
    note: str | None = Field(default=None, max_length=500)
    persisted_as_verified_benchmark: Literal[False] = False

    @model_validator(mode="before")
    @classmethod
    def normalize_cvr_alias(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        copied = dict(data)
        if "cvr" in copied and "conversation_rate" not in copied:
            copied["conversation_rate"] = copied.pop("cvr")
        if "cvr_rate_unit" in copied and "conversation_rate_unit" not in copied:
            copied["conversation_rate_unit"] = copied.pop("cvr_rate_unit")
        return copied

    @field_validator(
        "cpm",
        "frequency",
        "ctr",
        "conversation_rate",
        "cost_per_reach",
        "cpc",
        "cost_per_conversation",
        mode="before",
    )
    @classmethod
    def coerce_scenario(cls, value: Any, info: Any) -> ScenarioValues | None:
        return _to_scenario_values(value, field_name=str(info.field_name))

    @model_validator(mode="after")
    def validate_assumptions(self) -> ManualSimulationAssumptions:
        monetary = (self.cpm, self.cost_per_reach, self.cpc, self.cost_per_conversation)
        if any(item is not None for item in monetary) and self.currency is None:
            raise ValueError("Monetary manual simulation assumptions require a currency.")
        for name in ("cpm", "cost_per_reach", "cpc", "cost_per_conversation"):
            item = getattr(self, name)
            if item is not None and item.low <= 0:
                raise ValueError(f"Manual {name} assumption must be strictly positive.")
        if self.frequency is not None and self.frequency.low < 1:
            raise ValueError("Manual frequency assumption must be at least 1.")
        for rate_name, unit_name in (
            ("ctr", "ctr_rate_unit"),
            ("conversation_rate", "conversation_rate_unit"),
        ):
            rate = getattr(self, rate_name)
            if rate is None:
                continue
            unit = getattr(self, unit_name)
            max_val = Decimal(100) if unit == "percent" else Decimal(1)
            if rate.low <= 0 or rate.high > max_val:
                raise ValueError(
                    f"Manual {rate_name} must be > 0 and <= {max_val} for unit '{unit}'."
                )
        return self

    def normalized_rate(
        self, kind: Literal["ctr", "conversation_rate"]
    ) -> ScenarioValues | None:
        rate = getattr(self, kind)
        if rate is None:
            return None
        unit = getattr(
            self, "ctr_rate_unit" if kind == "ctr" else "conversation_rate_unit"
        )
        if unit != "percent":
            return rate
        return ScenarioValues(
            low=rate.low / Decimal(100),
            base=rate.base / Decimal(100),
            high=rate.high / Decimal(100),
        )


class AdGroupAllocationOverride(BaseModel):
    """Caller-supplied ad group allocation override validated against total budget."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    group_key: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    allocation_percent: MetricAmount | None = Field(default=None, gt=0, le=100)
    allocated_budget_override: MetricAmount | None = Field(default=None, gt=0)


class ScenarioPlanMetrics(BaseModel):
    """Single scenario output (Conservative, Base, or Optimistic) rounded only at output."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario: ScenarioName
    status: BudgetPlanStatus
    missing_fields: tuple[str, ...] = ()
    cpm: MetricAmount | None = None
    frequency: MetricAmount | None = None
    ctr: MetricAmount | None = None
    cvr: MetricAmount | None = None
    total_budget: MetricAmount | None = None
    daily_budget: MetricAmount | None = None
    impressions: int | None = None
    reach: int | None = None
    clicks: int | None = None
    conversations: int | None = None
    cpc: MetricAmount | None = None
    cost_per_conversation: MetricAmount | None = None
    cost_per_reach: MetricAmount | None = None
    cost_per_1000_reach: MetricAmount | None = None


class CampaignScenarioBreakdown(BaseModel):
    """Explicit three-scenario comparison following directional efficiency assumptions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    conservative: ScenarioPlanMetrics
    base: ScenarioPlanMetrics
    optimistic: ScenarioPlanMetrics
    disclaimer: str = (
        "Conservative (high CPM/Frequency, low CTR/CVR), Base, and Optimistic (low CPM/Frequency, "
        "high CTR/CVR) are deterministic scenarios; never guaranteed actual results."
    )


class BenchmarkSnapshotParameter(BaseModel):
    """Complete immutable benchmark/assumption snapshot saved inside a plan for reproducibility."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    conversion_basis: Literal["clicks", "reach"] | None = None
    parameter_name: Literal[
        "daily_budget",
        "cpm",
        "frequency",
        "ctr",
        "conversation_rate",
        "cost_per_reach",
        "cpc",
        "cost_per_conversation",
    ]
    classification: BenchmarkIntelligenceClassification
    unit: str
    currency: Currency | None = None
    conservative_value: MetricAmount | None = None
    base_value: MetricAmount | None = None
    optimistic_value: MetricAmount | None = None
    country: str | None = None
    industry: str | None = None
    publisher_platform: str | None = None
    campaign_objective: str | None = None
    sample_size: int | None = None
    data_source: str | None = None
    confidence_level: ConfidenceLevel = "unavailable"
    observation_period_start: date | None = None
    observation_period_end: date | None = None
    last_updated: AwareDatetime | None = None
    version: str | None = None
    configuration_version: str | None = None
    note: str | None = None


class BudgetPlanRequest(BaseModel):
    """Validated input contract for Budget Planner (Modes A & B)."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    mode: BudgetPlanMode
    objective: CampaignObjective
    target_metric: BudgetPlanGoalMetric
    target_results: PositiveCount | None = None
    total_budget: MetricAmount | None = Field(default=None, gt=0)
    daily_budget: MetricAmount | None = Field(default=None, gt=0)
    budget_input_type: BudgetInputType | None = None
    currency: Currency
    measurement_context: MetricComparisonContext
    publisher_platform: str | None = Field(default=None, min_length=1, max_length=64)
    campaign_start_date: date | None = None
    campaign_end_date: date | None = None
    campaign_duration_days: int | None = Field(default=None, ge=1, le=3650)
    manual_assumptions: ManualSimulationAssumptions | None = None
    assumption_strategy: AssumptionStrategy = "fallback"
    formula_version: FormulaVersion = "campaign-planner-v2.0"
    benchmark_snapshot: tuple[BenchmarkSnapshotParameter, ...] | None = None

    @model_validator(mode="after")
    def validate_request(self) -> BudgetPlanRequest:
        if self.mode == "results_to_budget":
            if self.target_results is None or self.target_results <= 0:
                raise ValueError("results_to_budget mode requires positive target_results.")
            if self.total_budget is not None or self.daily_budget is not None:
                raise ValueError("results_to_budget mode must not pass total_budget or daily_budget.")
        else:
            has_total = self.total_budget is not None
            has_daily = self.daily_budget is not None
            if not has_total and not has_daily:
                raise ValueError("budget_to_results mode requires positive total_budget or daily_budget.")
            if has_total and has_daily:
                raise ValueError("Provide either total_budget or daily_budget, not both.")
            if self.target_results is not None:
                raise ValueError("budget_to_results mode must not pass target_results.")

        if self.measurement_context.currency != self.currency:
            raise ValueError(
                "Plan currency must match measurement_context.currency."
            )
        if (
            self.manual_assumptions is not None
            and self.manual_assumptions.currency is not None
            and self.manual_assumptions.currency != self.currency
        ):
            raise ValueError("Manual simulation currency must match plan currency.")

        if (self.campaign_start_date is None) != (self.campaign_end_date is None):
            raise ValueError("Provide both campaign_start_date and campaign_end_date, or neither.")
        if (
            self.campaign_start_date is not None
            and self.campaign_end_date is not None
        ):
            if self.campaign_end_date < self.campaign_start_date:
                raise ValueError("campaign_end_date cannot precede campaign_start_date.")
            inclusive_days = (self.campaign_end_date - self.campaign_start_date).days + 1
            if (
                self.campaign_duration_days is not None
                and self.campaign_duration_days != inclusive_days
            ):
                raise ValueError(
                    "campaign_duration_days must match inclusive campaign_start_date..campaign_end_date."
                )
        return self

    @property
    def resolved_duration_days(self) -> int:
        if self.campaign_start_date is not None and self.campaign_end_date is not None:
            return (self.campaign_end_date - self.campaign_start_date).days + 1
        if self.campaign_duration_days is not None:
            return self.campaign_duration_days
        scope = self.measurement_context.metric_scope
        assert scope.period_start is not None and scope.period_end is not None
        return (scope.period_end - scope.period_start).days + 1

    @property
    def resolved_budget_input_type(self) -> BudgetInputType:
        if self.budget_input_type is not None:
            return self.budget_input_type
        return "daily" if self.daily_budget is not None else "total"

    @property
    def resolved_total_budget_input(self) -> Decimal | None:
        if self.total_budget is not None:
            return self.total_budget
        if self.daily_budget is not None:
            return self.daily_budget * Decimal(self.resolved_duration_days)
        return None


class ParameterProvenance(BaseModel):
    """Tracks whether each rate/cost parameter came from evidence, benchmark, or user input."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    conversion_basis: Literal["clicks", "reach"] | None = None
    parameter_name: Literal[
        "daily_budget",
        "cpm",
        "frequency",
        "ctr",
        "conversation_rate",
        "cost_per_reach",
        "cpc",
        "cost_per_conversation",
    ]
    source_kind: AssumptionSourceKind
    metric: AnalyticsMetric
    is_user_assumption: bool
    reference: str | None = None
    benchmark_version: str | None = None
    configuration_version: str | None = None
    note: str | None = None


class BudgetPlanResult(BaseModel):
    """Low/Base/High budget and expected-results projection reusing TASK 11.1."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: BudgetPlanMode
    objective: CampaignObjective
    target_metric: BudgetPlanGoalMetric
    currency: Currency
    campaign_duration_days: int = Field(ge=1)
    measurement_context: MetricComparisonContext
    estimated_total_budget: AnalyticsMetric
    estimated_daily_budget: AnalyticsMetric
    expected_results: AnalyticsMetric
    analytics: AdAnalytics
    parameter_provenance: tuple[ParameterProvenance, ...]
    has_user_assumptions: bool = False
    has_verified_benchmarks: bool = False
    has_verified_evidence: bool = False
    formula_version: str = CAMPAIGN_PLAN_FORMULA_VERSION
    analytics_version: str = ANALYTICS_VERSION
    plan_status: BudgetPlanStatus = "INSUFFICIENT_DATA"
    missing_fields: tuple[str, ...] = ()
    budget_input_type: BudgetInputType = "total"
    input_daily_budget: MetricAmount | None = None
    scenario_breakdown: CampaignScenarioBreakdown | None = None
    benchmark_snapshot: tuple[BenchmarkSnapshotParameter, ...] = ()
    cvr_definition: str = (
        "CVR = Conversations / Reach (defined on Reached People, NOT on Clicks)."
    )
    confidence_level: ConfidenceLevel = "unavailable"
    benchmark_fingerprint: str
    benchmark_versions: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    data_limitations: tuple[str, ...] = ()
    daily_budget_disclaimer: str = (
        "Average daily budget = planned total budget / campaign days; Meta daily spend "
        "pacing varies and is never guaranteed to spend this exact amount per day."
    )


class AdGroupTemplate(BaseModel):
    """Suggested ad group / ad set template with bounded budget allocation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    group_key: str
    name: str
    role: str
    objective: CampaignObjective
    optimization_goal: str
    allocation_percent: MetricAmount = Field(gt=0, le=100)
    allocated_total_budget: AnalyticsMetric
    allocated_daily_budget: AnalyticsMetric
    recommended_placements: tuple[str, ...]
    audience_slot: TargetAudienceSelection
    creative_slots_count: int = Field(ge=1, le=20)
    notes: tuple[str, ...] = ()
    is_competitor_config: Literal[False] = False


class CreativeRequirement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    creative_format: CreativeFormat
    recommended_aspect_ratios: tuple[str, ...]
    required_elements: tuple[str, ...]
    recommended_variations: int = Field(ge=1, le=20)
    compliance_notes: tuple[str, ...]


class TestingPlanStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    phase: str
    duration_days_hint: int = Field(ge=1, le=90)
    hypothesis: str
    variables_to_test: tuple[str, ...]
    evaluation_metrics: tuple[str, ...]
    decision_guideline: str


class ScalingPlanRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    trigger_condition: str
    recommended_action: str
    guardrail: str


class CampaignStructureSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    objective: CampaignObjective
    buying_type: Literal["auction"] = "auction"
    budget_level: Literal["ad_group_planned", "campaign_planned"] = "campaign_planned"
    bidding_guidance: str
    pacing_note: str


class CampaignTemplatePlan(BaseModel):
    """Suggested campaign blueprint; never real competitor settings or auto-launched."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    template_id: str
    template_version: str = CAMPAIGN_TEMPLATE_VERSION
    objective: CampaignObjective
    campaign_structure: CampaignStructureSpec
    ad_group_templates: tuple[AdGroupTemplate, ...]
    total_allocation_percent: MetricAmount = Field(gt=0, le=100)
    unallocated_budget_reserve: ScenarioValues | None = None
    creative_requirements: CreativeRequirement
    testing_plan: tuple[TestingPlanStep, ...]
    scaling_plan: tuple[ScalingPlanRule, ...]
    is_suggested_plan: Literal[True] = True
    auto_launch_supported: Literal[False] = False
    disclaimer: str = (
        "Suggested ToolNet planning template only; never represents a competitor's real "
        "Campaign, Ad Set, targeting, or private budget and never launches ads automatically."
    )


class CreativeReference(BaseModel):
    """Policy-checked public creative metadata referenced from authorized local ads."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    library_id: str | None = None
    creative_id: UUID | None = None
    media_type: Literal["image", "video", "unknown"] = "unknown"
    media_url: str | None = None
    thumbnail_url: str | None = None
    sha256: str | None = None
    perceptual_hash: str | None = None
    creative_group_id: UUID | None = None
    permission_reference: str | None = None
    redacted: bool = False
    url_withheld_reason: str | None = None


class ReferenceAdCopy(BaseModel):
    """Authorized public reference copy; redacted if source is revoked or expired."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    library_id: str
    page_id: str | None = None
    page_name: str | None = None
    title: str | None = None
    body: str | None = None
    description: str | None = None
    cta_text: str | None = None
    landing_url: str | None = None
    observed_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    permission_status: str = "verified"
    redacted: bool = False
    redacted_reason: str | None = None


class EvidenceReferenceRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reference_type: Literal[
        "advertisement",
        "creative_group",
        "winning_product",
        "fanpage",
        "domain",
        "metric_evidence",
        "benchmark",
        "user_input",
    ]
    reference_id: str
    provider: str | None = None
    expires_at: AwareDatetime | None = None
    detail: str | None = None


class CampaignPlanInput(BaseModel):
    """Input configuration submitted to build or recalculate a CampaignPlan."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    plan_name: str | None = Field(default=None, min_length=1, max_length=200)
    objective: CampaignObjective = "traffic"
    country_code: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|EU)$")
    geographic_scope: GeographicScope | None = None
    platform: str = Field(default="meta", pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    publisher_platforms: tuple[str, ...] = ("facebook", "instagram")
    currency: Currency = "USD"
    target_audience: TargetAudienceSelection = Field(
        default_factory=TargetAudienceSelection
    )
    creative_format: CreativeFormat = "image"
    start_date: date | None = None
    end_date: date | None = None
    campaign_duration_days: int | None = Field(default=None, ge=1, le=3650)
    measurement_period_start: date | None = None
    measurement_period_end: date | None = None
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    ad_objective_label: str | None = Field(default=None, min_length=1, max_length=120)
    budget_mode: BudgetPlanMode = "results_to_budget"
    target_metric: BudgetPlanGoalMetric | None = None
    target_results: PositiveCount | None = None
    total_budget: MetricAmount | None = Field(default=None, gt=0)
    daily_budget: MetricAmount | None = Field(default=None, gt=0)
    budget_input_type: BudgetInputType | None = None
    formula_version: FormulaVersion = "campaign-planner-v2.0"
    source_provider: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    manual_assumptions: ManualSimulationAssumptions | None = None
    assumption_strategy: AssumptionStrategy = "fallback"
    ad_group_allocations: tuple[AdGroupAllocationOverride, ...] = ()
    product_input: CustomerProductInput | None = None
    editable_copy: CustomerEditableCopy = Field(default_factory=CustomerEditableCopy)

    @field_validator("publisher_platforms")
    @classmethod
    def normalize_publishers(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(
            dict.fromkeys(item.strip().casefold() for item in values if item.strip())
        )
        return cleaned or ("facebook",)

    @model_validator(mode="after")
    def validate_plan_input(self) -> CampaignPlanInput:
        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("Provide both start_date and end_date, or neither.")
        if self.start_date is not None and self.end_date is not None:
            if self.end_date < self.start_date:
                raise ValueError("end_date cannot precede start_date.")
            inclusive_days = (self.end_date - self.start_date).days + 1
            if (
                self.campaign_duration_days is not None
                and self.campaign_duration_days != inclusive_days
            ):
                raise ValueError(
                    "campaign_duration_days must match inclusive start_date..end_date."
                )
        if (self.measurement_period_start is None) != (self.measurement_period_end is None):
            raise ValueError(
                "Provide both measurement_period_start and measurement_period_end, or neither."
            )
        if (
            self.measurement_period_start is not None
            and self.measurement_period_end is not None
            and self.measurement_period_end < self.measurement_period_start
        ):
            raise ValueError("measurement_period_end cannot precede measurement_period_start.")
        if self.budget_mode == "results_to_budget" and (self.total_budget is not None or self.daily_budget is not None):
            raise ValueError("results_to_budget mode must not pass total_budget or daily_budget.")
        if self.budget_mode == "budget_to_results":
            if self.total_budget is not None and self.daily_budget is not None:
                raise ValueError("Provide either total_budget or daily_budget, not both.")
            if self.target_results is not None:
                raise ValueError("budget_to_results mode must not pass target_results.")
        if (
            self.manual_assumptions is not None
            and self.manual_assumptions.currency is not None
            and self.manual_assumptions.currency != self.currency
        ):
            raise ValueError("Manual simulation currency must match plan currency.")
        if self.country_code is not None and self.geographic_scope is not None:
            expected_scope = (
                "region:EU"
                if self.country_code == "EU"
                else f"country:{self.country_code}"
            )
            if self.geographic_scope != expected_scope:
                raise ValueError(
                    "country_code and geographic_scope must agree."
                )
        return self


class CampaignPlan(BaseModel):
    """Complete, policy-enforced Campaign Builder plan ready for drafts and export."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    contract_version: str = CAMPAIGN_DRAFT_CONTRACT_VERSION
    plan_name: str
    objective: CampaignObjective
    country_code: str | None = None
    geographic_scope: GeographicScope
    platform: str
    publisher_platforms: tuple[str, ...]
    currency: Currency
    target_audience: TargetAudienceSelection
    creative_format: CreativeFormat
    start_date: date | None = None
    end_date: date | None = None
    campaign_duration_days: int = Field(ge=1)
    budget_mode: BudgetPlanMode
    target_metric: BudgetPlanGoalMetric
    target_results: PositiveCount | None = None
    total_budget_input: MetricAmount | None = None
    daily_budget_input: MetricAmount | None = None
    budget_input_type: BudgetInputType = "total"
    total_budget: AnalyticsMetric
    daily_budget: AnalyticsMetric
    plan_status: BudgetPlanStatus = "INSUFFICIENT_DATA"
    missing_fields: tuple[str, ...] = ()
    scenario_breakdown: CampaignScenarioBreakdown | None = None
    benchmark_snapshot: tuple[BenchmarkSnapshotParameter, ...] = ()
    cvr_definition: str = (
        "CVR = Conversations / Reach (defined on Reached People, NOT on Clicks)."
    )
    budget_plan: BudgetPlanResult
    campaign_template: CampaignTemplatePlan
    ad_group_templates: tuple[AdGroupTemplate, ...]
    source_origin: CampaignSourceOrigin
    source_refs: CampaignDraftSourceRef
    product_input: CustomerProductInput | None = None
    product_profile: ProductProfile | None = None
    creative_references: tuple[CreativeReference, ...] = ()
    reference_ad_copy: tuple[ReferenceAdCopy, ...] = ()
    editable_copy: CustomerEditableCopy = Field(default_factory=CustomerEditableCopy)
    evidence_references: tuple[EvidenceReferenceRecord, ...] = ()
    formula_version: str = CAMPAIGN_PLAN_FORMULA_VERSION
    template_version: str = CAMPAIGN_TEMPLATE_VERSION
    benchmark_version: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    data_limitations: tuple[str, ...] = ()
    source_redaction_applied: bool = False
    source_redaction_reasons: tuple[str, ...] = ()
    competitor_private_data_claimed: Literal[False] = False
    auto_launch_enabled: Literal[False] = False
    created_from_plan_input: dict[str, Any] = Field(default_factory=dict)
    disclaimer: str = (
        "ToolNet Campaign Builder output uses authorized public metadata, evidenced metrics/benchmarks, "
        "and/or explicit user assumptions. Never claims competitor private Campaign, Ad Set, targeting, "
        "or budget settings, and never launches advertisements automatically."
    )


class CampaignDraft(BaseModel):
    """Saved tenant-owned campaign draft wrapping a validated CampaignPlan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    draft_id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    version: int = Field(ge=1)
    status: CampaignDraftStatus = "draft"
    plan: CampaignPlan
    copied_from_draft_id: UUID | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class CampaignDraftUpdate(BaseModel):
    """Mutable fields allowed when editing an owner's campaign draft."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    plan_name: str | None = Field(default=None, min_length=1, max_length=200)
    objective: CampaignObjective | None = None
    country_code: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|EU)$")
    geographic_scope: GeographicScope | None = None
    platform: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    publisher_platforms: tuple[str, ...] | None = None
    currency: Currency | None = None
    target_audience: TargetAudienceSelection | None = None
    creative_format: CreativeFormat | None = None
    start_date: date | None = None
    end_date: date | None = None
    campaign_duration_days: int | None = Field(default=None, ge=1, le=3650)
    budget_mode: BudgetPlanMode | None = None
    target_metric: BudgetPlanGoalMetric | None = None
    target_results: PositiveCount | None = None
    total_budget: MetricAmount | None = Field(default=None, gt=0)
    daily_budget: MetricAmount | None = Field(default=None, gt=0)
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    ad_objective_label: str | None = Field(default=None, min_length=1, max_length=120)
    manual_assumptions: ManualSimulationAssumptions | None = None
    clear_manual_assumptions: bool = False
    assumption_strategy: AssumptionStrategy | None = None
    ad_group_allocations: tuple[AdGroupAllocationOverride, ...] | None = None
    product_input: CustomerProductInput | None = None
    editable_copy: CustomerEditableCopy | None = None
    status: CampaignDraftStatus | None = None


class CampaignExportResult(BaseModel):
    """Exported JSON/CSV payload carrying full provenance, scenarios, and disclaimers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    export_format: Literal["json", "csv"]
    filename: str
    content_type: str
    content: str
    payload: dict[str, Any] | None = None
    source_redaction_applied: bool = False
    source_redaction_reasons: tuple[str, ...] = ()
