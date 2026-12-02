"""Explainable, versioned estimation and benchmark configuration contracts."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from backend.app.schemas.metrics import (
    Currency,
    GeographicScope,
    MetricAmount,
    MetricClassification,
    MetricComparisonContext,
    MetricScope,
    ProviderName,
    SourceMetric,
)

ESTIMATION_LIMITATIONS = (
    "Modelled ranges are not exact spend or unique people reached; no calibrated accuracy probability.",
    "No inference from running days, creatives, duplicates, Burst Index or Scaling Score.",
    "No cross-provider addition, currency conversion, geography conversion or period extrapolation.",
    "Observed inventory and a query country do not establish coverage of all ads in that country.",
)


class MetricBenchmark(BaseModel):
    """Caller-supplied, evidenced configuration; no built-in production benchmarks."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    kind: Literal["cpm", "frequency", "ctr", "conversation_rate", "cpc", "cost_per_conversation"]
    geographic_scope: GeographicScope
    platform: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    media_type: Literal["image", "video", "mixed"] | None = None
    currency: Currency | None = None
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    ad_objective: str | None = Field(default=None, min_length=1, max_length=120)
    rate_unit: Literal["fraction", "percent"] = "fraction"
    lower_bound: MetricAmount
    upper_bound: MetricAmount
    base_value: MetricAmount | None = None
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    source_reference: str = Field(min_length=1, max_length=500)
    methodology: str = Field(min_length=1, max_length=2000)
    benchmark_version: str = Field(min_length=1, max_length=64)
    configuration_version: str = Field(min_length=1, max_length=64)
    verified: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_benchmark(self) -> MetricBenchmark:
        if self.upper_bound < self.lower_bound or self.valid_until <= self.valid_from:
            raise ValueError("Benchmark range or validity period is reversed.")
        if self.kind == "frequency" and (self.lower_bound < 1 or self.currency is not None):
            raise ValueError("Frequency must be >= 1 and has no currency.")
        if self.kind in {"cpm", "cpc", "cost_per_conversation"} and self.currency is None:
            raise ValueError("CPM requires a currency.")
        if self.base_value is not None and not self.lower_bound <= self.base_value <= self.upper_bound:
            raise ValueError("Base scenario must be within benchmark bounds.")
        if self.kind in {"ctr", "conversation_rate"}:
            if self.currency is not None or self.upper_bound > (100 if self.rate_unit == "percent" else 1):
                raise ValueError("Rate benchmarks require an explicit valid fraction/percent unit and no currency.")
        elif self.rate_unit != "fraction":
            raise ValueError("Percent units apply only to rate benchmarks.")
        if self.geographic_scope == "unknown":
            raise ValueError("Benchmark geography must be explicit.")
        return self

    @property
    def scenario_base(self) -> Decimal:
        """An unprovided base is a disclosed midpoint assumption, never market data."""
        return self.base_value if self.base_value is not None else (self.lower_bound + self.upper_bound) / Decimal(2)


class MetricEstimationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_name: Literal["spend", "reach"]
    lower_bound: MetricAmount | None = None
    upper_bound: MetricAmount | None = None
    currency: Currency | None = None
    unit: Literal["currency", "people"]
    metric_scope: MetricScope
    metric_classification: MetricClassification
    source_provider: ProviderName
    evidence_references: tuple[str, ...] = ()
    formula_version: str
    benchmark_version: str | None = None
    configuration_version: str | None = None
    benchmark: MetricBenchmark | None = None
    calculated_at: AwareDatetime
    expires_at: AwareDatetime | None = None
    data_quality: Literal["verified_input_modelled_output", "insufficient_data"]
    assumptions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ESTIMATION_LIMITATIONS
    estimation_status: Literal["COMPUTED", "INSUFFICIENT_DATA"]
    reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_result(self) -> MetricEstimationResult:
        if self.estimation_status != "COMPUTED":
            if self.lower_bound is not None or self.upper_bound is not None:
                raise ValueError("Insufficient data cannot carry numeric estimates.")
            if self.metric_classification != "INSUFFICIENT_DATA":
                raise ValueError("Missing estimates require INSUFFICIENT_DATA classification.")
            return self
        if self.lower_bound is None or self.upper_bound is None or self.upper_bound < self.lower_bound:
            raise ValueError("Computed estimates require an ordered complete range.")
        if self.metric_classification != "TOOLNET_ESTIMATED" or self.benchmark is None:
            raise ValueError("Computed estimates require a benchmark and ToolNet classification.")
        if not self.benchmark.verified or (self.metric_name == "spend" and self.currency is None):
            raise ValueError("Computed estimates require verified benchmarks and explicit money units.")
        return self


class AdvertisementEstimationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    advertisement_id: UUID
    comparison_context: MetricComparisonContext
    source_metrics: tuple[SourceMetric, ...] = ()
    estimates: tuple[MetricEstimationResult, ...] = ()


class BatchEstimationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    results: tuple[AdvertisementEstimationResult, ...] = ()
    evaluated_count: int = 0
    computed_count: int = 0
    persisted_count: int = 0
    comparison_basis: Literal["lower_bound"] = "lower_bound"
